"""Drivrutin för FoxESS via molnet (OpenAPI). Samma anrop som den beprövade AppDaemon-versionen använder.

Molnet kan inte styra effekten och är långsamt, så det här är en grövre styrning än Modbus:
- Nätladdning: ett tidsfönster ("force charge time") från nuvarande kvart, 45 minuter framåt. Förnyas medan planen
  vill ladda. Dör AXOS slutar fönstret av sig självt: det är den inbyggda säkerheten.
- Hålla nivån: MinSocOnGrid sätts till nuvarande nivå.
- Normalläge: fönstren stängs och MinSocOnGrid går tillbaka till kundens lägsta nivå.
- Gränser: 1 440 anrop per dygn. Drivrutinen stannar vid ett eget tak och läser bara om och om igen vid behov.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from .base import Driver
from .guard import WriteGuard

_LOGGER = logging.getLogger(__name__)

BASE_URL = "https://www.foxesscloud.com"
ZERO = {"hour": 0, "minute": 0}
WINDOW_MINUTES = 45
VERIFY_EVERY_S = 30 * 60


class CloudError(Exception):
    """Molnet svarade inte, nekade, eller dagens anropstak är nått."""


def sign(path: str, api_key: str, timestamp_ms: str) -> str:
    raw = f"{path}\\r\\n{api_key}\\r\\n{timestamp_ms}"      # bokstavliga \r\n, så som FoxESS räknar
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


class CloudClient:
    """Själva HTTP-anropen (async). Delas upp så att drivrutinen kan testas med en låtsasklient."""

    def __init__(self, session: Any, api_key: str, serial: str, max_calls: int = 1300) -> None:
        self._session, self._key, self.sn = session, api_key, serial
        self.max_calls = max_calls
        self.calls, self._day = 0, ""

    async def call(self, method: str, path: str, body: dict | None = None, params: dict | None = None) -> Any:
        today = datetime.now().date().isoformat()
        if today != self._day:
            self._day, self.calls = today, 0
        if self.calls >= self.max_calls:
            raise CloudError(f"dygnstaket för molnanrop är nått ({self.max_calls})")
        self.calls += 1
        ts = str(int(time.time() * 1000))
        headers = {"token": self._key, "timestamp": ts, "signature": sign(path, self._key, ts),
                   "lang": "en", "Content-Type": "application/json"}
        try:
            async with self._session.request(method, BASE_URL + path, headers=headers, params=params,
                                             data=json.dumps(body or {}) if method == "POST" else None,
                                             timeout=20) as resp:
                payload = await resp.json(content_type=None)
        except Exception as err:   # noqa: BLE001 - nät, tidsgräns, trasigt svar
            raise CloudError(f"molnet svarade inte: {err}") from err
        if not isinstance(payload, dict) or payload.get("errno") != 0:
            errno = payload.get("errno") if isinstance(payload, dict) else "?"
            msg = payload.get("msg") if isinstance(payload, dict) else payload
            raise CloudError(f"molnet nekade (errno {errno}): {msg}")
        return payload.get("result")


def _norm(state: dict) -> dict:
    """Bara det som betyder något: ett avstängt fönster räknas som nollat."""
    out: dict[str, Any] = {}
    for i in (1, 2):
        on = bool(state.get(f"enable{i}"))
        out[f"enable{i}"] = on
        for key in (f"startTime{i}", f"endTime{i}"):
            raw = state.get(key) or ZERO
            out[key] = {k: int(raw.get(k, 0)) for k in ("hour", "minute")} if on else dict(ZERO)
    return out


def window_from(now: datetime) -> dict:
    """Fönster från nuvarande kvart, 45 minuter, klippt vid 23:59 (klockslag gäller varje dygn)."""
    start = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    end = start + timedelta(minutes=WINDOW_MINUTES)
    if end.date() != start.date():
        end = start.replace(hour=23, minute=59)
    return {"enable1": True, "startTime1": {"hour": start.hour, "minute": start.minute},
            "endTime1": {"hour": end.hour, "minute": end.minute},
            "enable2": False, "startTime2": dict(ZERO), "endTime2": dict(ZERO)}


OFF = _norm({})


class FoxessCloudDriver(Driver):
    capabilities = frozenset()

    power_control = False            # molnets laddfönster har ingen effekt: hela effekten eller ingen

    def __init__(self, client: CloudClient, *, min_soc_pct: float, max_soc_pct: float, max_power_kw: float,
                 guard: WriteGuard | None = None) -> None:
        self.client = client
        self.min_soc_pct, self.max_soc_pct, self.max_power_kw = min_soc_pct, max_soc_pct, max_power_kw
        self.guard = guard or WriteGuard(min_interval_s=120)
        self._windows: dict | None = None        # det vi tror står i växelriktaren
        self._min_soc: float | None = None
        self._checked = 0.0

    async def _read_windows(self) -> dict:
        res = await self.client.call("GET", "/op/v0/device/battery/forceChargeTime/get",
                                     params={"sn": self.client.sn})
        return _norm(res or {})

    async def _write_windows(self, wanted: dict, key: str = "windows", force: bool = False) -> None:
        now = datetime.now().astimezone()
        if self._windows is None or time.time() - self._checked > VERIFY_EVERY_S:
            self._windows, self._checked = await self._read_windows(), time.time()   # ingen blind skrivning
        ok, why = self.guard.decide(key, json.dumps(self._windows, sort_keys=True),
                                    json.dumps(wanted, sort_keys=True), now, force=force)
        if not ok:
            _LOGGER.debug("Skriver inte tidsfönster: %s", why)
            return
        await self.client.call("POST", "/op/v0/device/battery/forceChargeTime/set",
                               body={"sn": self.client.sn, **wanted})
        self.guard.record(key, now, json.dumps(wanted, sort_keys=True))
        # Läs tillbaka (ett anrop): molnet kan svara ok utan att ändra något. Då ska AXOS inte tro att det gick.
        actual = await self._read_windows()
        self._windows, self._checked = actual, time.time()
        if json.dumps(actual, sort_keys=True) != json.dumps(_norm(wanted), sort_keys=True):
            raise CloudError("molnet tog emot laddfönstret men växelriktaren ändrades inte")
        _LOGGER.info("Skrev laddfönster: %s", wanted)

    async def _set_min_soc(self, level: float, tolerance: float, force: bool = False) -> None:
        level = int(round(min(max(level, 0.0), 100.0)))
        if self._min_soc is None:
            res = await self.client.call("POST", "/op/v0/device/setting/get",
                                         body={"sn": self.client.sn, "key": "MinSocOnGrid"})
            raw = res.get("value") if isinstance(res, dict) else res
            try:
                self._min_soc = float(raw)
            except (TypeError, ValueError):
                self._min_soc = None
        now = datetime.now().astimezone()
        current = self._min_soc if self._min_soc is not None else -1
        ok, why = self.guard.decide("min_soc", current, level, now, tolerance, force)
        if not ok:
            _LOGGER.debug("Skriver inte MinSocOnGrid: %s", why)
            return
        await self.client.call("POST", "/op/v0/device/setting/set",
                               body={"sn": self.client.sn, "key": "MinSocOnGrid", "value": str(level)})
        self.guard.record("min_soc", now)
        # Läs tillbaka: molnet kan svara ja utan att ändra något. Det som står där är det som gäller.
        try:
            res = await self.client.call("POST", "/op/v0/device/setting/get",
                                         body={"sn": self.client.sn, "key": "MinSocOnGrid"})
            raw = res.get("value") if isinstance(res, dict) else res
            self._min_soc = float(raw)
        except (TypeError, ValueError, Exception):   # noqa: BLE001 - utan svar vet vi inte: läs igen nästa gång
            self._min_soc = None

    async def grid_charge(self, power_kw: float) -> None:
        await self._set_min_soc(self.min_soc_pct, 0.5)           # inget hold ska stå kvar och blockera
        await self._write_windows(window_from(datetime.now().astimezone()))

    async def hold(self, soc_pct: int) -> None:
        level = min(max(float(soc_pct), self.min_soc_pct), 100.0)   # aldrig under nuvarande nivå, även över maxnivån
        await self._write_windows(OFF, force=True)               # säkerhet går före skrivintervallet
        await self._set_min_soc(level, 3.0, force=True)          # molnet är långsamt: stor tolerans mot omskrivning
        floor = self._min_soc
        self.hold_shortfall = None if floor is not None and floor >= level - 3 else (
            f"molnet visar lägsta nivå {floor:.0f} %, inte {level:.0f} %: batteriet hålls inte säkert" if floor is not None
            else "molnet bekräftade inte lägsta nivån: batteriet hålls inte säkert")

    async def normal(self) -> None:
        await self._write_windows(OFF, force=True)
        await self._set_min_soc(self.min_soc_pct, 0.5, force=True)
