"""Laddström till laddboxen: AXOS ställer in hur många ampere bilen får ladda med, varje minut.

- Huvudsäkringen: aldrig mer än det som ryms på den mest belastade fasen (eller i husets totala effekt).
- Effektavgiften: aldrig så mycket att timmens topp går över gränsen.
- Bara solöverskott (om det är valt): strömmen följer överskottet.
- Annars: laddboxens största ström.

Två sätt att styra:
- Easee (integrationen easee): tjänsten easee.set_charger_dynamic_limit på laddboxens enhet. Gränsen har en
  livslängd (15 minuter) och förnyas, så försvinner AXOS går laddboxen tillbaka av sig själv.
- Annan laddbox: ett tal (number eller input_number) i ampere, till exempel laddboxens max-ström.

Strömmen sänks direkt men höjs högst en gång i minuten, och skrivs bara när den ändras minst 1 A.
När styrningen stängs av sätts den största strömmen tillbaka.
"""
from __future__ import annotations

import asyncio
import logging
import math
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
VOLT = 230.0
EASEE_TTL_MIN = 15
RENEW_S = 10 * 60


def target_amps(*, max_a: float, min_a: float, phases: int, ev_kw: float, fuse_room_kw: float | None,
                fuse_phases: int, peak_room_kw: float | None, solar_surplus_kw: float | None) -> int:
    """Hur många ampere bilen får ladda med just nu (0 = pausa: inte ens minsta ström ryms). fuse_room_kw och peak_room_kw är hur mycket mer huset får
    ta (kan vara negativt), solar_surplus_kw är solens överskott utöver huset utan bilen (None = ingen solgräns)."""
    # Trasiga värden (NaN, noll eller orimligt antal faser): ingen ström hellre än en gissning.
    nums = (max_a, min_a, ev_kw) + tuple(v for v in (fuse_room_kw, peak_room_kw, solar_surplus_kw) if v is not None)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in nums):
        return 0
    if phases not in (1, 2, 3) or fuse_phases not in (1, 2, 3):
        return 0
    per_a_kw = phases * VOLT / 1000
    now_a = max(0.0, ev_kw) / per_a_kw if per_a_kw else 0.0
    allowed = max_a
    if fuse_room_kw is not None:
        # Huvudsäkringens marginal per fas (bilen antas ligga på den mest belastade fasen: försiktigt).
        room_phase_a = fuse_room_kw * 1000 / (max(1, fuse_phases) * VOLT)
        allowed = min(allowed, now_a + room_phase_a)
    if peak_room_kw is not None:
        allowed = min(allowed, (max(0.0, ev_kw) + peak_room_kw) / per_a_kw)
    if solar_surplus_kw is not None:
        allowed = min(allowed, max(0.0, solar_surplus_kw) / per_a_kw)
    min_a = min(min_a, max_a)                    # felaktig inställning (minsta över största): största gäller
    if not math.isfinite(allowed):
        allowed = min_a
    amps = math.floor(min(max_a, allowed) + 1e-6)
    if amps < min_a:
        return 0                                 # inte ens minsta ström ryms: pausa, avrunda aldrig uppåt
    return int(amps)


class EvCurrentControl:
    def __init__(self, hass: HomeAssistant, *, switch_entity: str | None, current_entity: str | None,
                 max_a: float, min_a: float = 6.0, phases: int = 3) -> None:
        self.hass = hass
        self.switch_entity, self.current_entity = switch_entity, current_entity
        self.max_a, self.min_a, self.phases = float(max_a), float(min_a), int(phases)
        self.sent: int | None = None
        self.sent_at: datetime | None = None
        self.reason = ""
        self.release_pending = False       # full ström kunde inte sättas tillbaka: försök igen
        self._gen = 0                      # räknas upp vid varje släpp (en skrivning som pågår vet då att den är sen)
        self.unconfirmed = 0               # skrivningar laddboxen inte visat (försöks igen)
        self.paused_switch = False         # AXOS slog av laddboxen själv för att säkringen inte räckte
        self.lowered_from: float | None = None   # strömmen före senaste sänkningen (reserveras en stund)
        self.lowered_at: datetime | None = None

    def mode(self) -> str | None:
        if self.current_entity:
            return "entity"
        if self.switch_entity:
            entry = er.async_get(self.hass).async_get(self.switch_entity)
            if entry and entry.platform == "easee" and entry.device_id:
                return "easee"
        return None

    LOWER_HOLD_S = 120     # så länge den tidigare, högre strömmen reserveras efter en sänkning

    async def _write(self, amps: int) -> None:
        actual = self.actual()
        if actual is None and self.sent is None:
            before = float(self.max_a)       # inget skrivet och inget att läsa (t.ex. Easee): kan ladda med allt
        else:
            before = max(x for x in (actual, self.sent, 0.0) if x is not None)
        now = dt_util.utcnow()
        held = self.lowered_from if self.lowered_at is not None and self.lowered_from is not None and \
            (now - self.lowered_at).total_seconds() < self.LOWER_HOLD_S else None
        if amps < before:
            # Varje sänkning reserverar strömmen före den i två minuter, så att en andra sänkning strax innan den
            # första löper ut ändå räknar med mellanströmmen (laddboxen kan fortfarande ligga på den).
            holds = [h for h in (getattr(self, "_holds", None) or []) if (now - h[0]).total_seconds() < self.LOWER_HOLD_S]
            holds.append((now, before))
            self._holds = holds
        if held is not None and held >= before:
            pass        # flera sänkningar i rad: den första, högre strömmen reserveras tills dess tid gått ut
        elif amps < before:
            # En sänkning syns i Home Assistant innan laddboxen och bilen hunnit följa (ofta 10–30 s). Den
            # tidigare strömmen reserveras i budgeten tills husets mätning hunnit visa den nya.
            self.lowered_from, self.lowered_at = before, now
        await self._write_now(amps)

    async def _send(self, amps: int) -> None:
        mode = self.mode()
        if mode == "easee":
            device = er.async_get(self.hass).async_get(self.switch_entity).device_id
            await self.hass.services.async_call("easee", "set_charger_dynamic_limit",
                                                {"device_id": device, "current": amps, "time_to_live": EASEE_TTL_MIN},
                                                blocking=True)
        elif mode == "entity":
            domain = self.current_entity.split(".")[0]
            await self.hass.services.async_call(domain, "set_value", {"entity_id": self.current_entity, "value": amps},
                                                blocking=True)

    async def _write_now(self, amps: int) -> None:
        if self.mode() not in ("easee", "entity"):
            return
        # Avsikten antecknas före skrivningen: avbryts anropet (eller stängs styrningen av medan det pågår) vet AXOS
        # ändå att strömmen kan vara ändrad och ställer tillbaka den vid släppet.
        gen = self._gen
        before = (self.sent, self.sent_at)
        self.sent, self.sent_at = amps, dt_util.utcnow()
        try:
            await self._send(amps)
        except Exception:
            # Anropet kastade fel, men skrivningen kan ha gått fram ändå. Räkna med den lägre av de två strömmarna,
            # så att ett släpp alltid försöker ställa tillbaka (budgeten räknar ändå med det laddboxen visar).
            low = amps if before[0] is None else min(before[0], amps)
            self.sent, self.sent_at = low, dt_util.utcnow()
            if low < self.max_a:
                self.release_pending = self.release_pending or self._gen != gen
            raise
        _LOGGER.info("Laddström %s A (%s)", amps, self.reason)
        if self._gen != gen and amps < self.max_a:
            # Styrningen släpptes medan skrivningen pågick: den sena sänkningen får inte bli kvar.
            self.release_pending = True
            await self._send(int(self.max_a))
            self.sent, self.sent_at = int(self.max_a), dt_util.utcnow()
            actual = self.actual()
            if self.mode() != "entity" or (actual is not None and abs(actual - self.max_a) < 1):
                self.release_pending = False
            # Annars ligger släppet kvar och försöks igen (laddboxen tog inte emot full ström).

    def actual(self) -> float | None:
        """Laddboxens ström som den själv visar den (bara när strömmen styrs via ett tal)."""
        if self.mode() != "entity":
            return None
        st = self.hass.states.get(self.current_entity)
        try:
            value = float(st.state) if st is not None else None
        except (TypeError, ValueError):
            return None
        return value if value is not None and math.isfinite(value) and value >= 0 else None   # NaN/oändligt = okänt

    def assumed_a(self) -> float:
        """Den ström budgeten ska räkna med: det laddboxen bevisat visar, aldrig bara det AXOS skickat. Visar den mer
        än AXOS skrev gäller det den visar. Går den inte att läsa räknas laddboxens största ström (försiktigt)."""
        actual = self.actual()
        if self.mode() == "entity":
            base = max(self.max_a, float(self.sent or 0)) if actual is None else max(actual, float(self.sent or 0))
        else:
            base = float(self.sent) if self.sent is not None else self.max_a
        now = dt_util.utcnow()
        if self.lowered_at is not None and self.lowered_from is not None:
            if (now - self.lowered_at).total_seconds() < self.LOWER_HOLD_S:
                base = max(base, self.lowered_from)
            else:
                self.lowered_from = self.lowered_at = None
        holds = [h for h in (getattr(self, "_holds", None) or []) if (now - h[0]).total_seconds() < self.LOWER_HOLD_S]
        self._holds = holds
        for _, amps in holds:
            base = max(base, amps)
        return base

    async def update(self, amps: int, reason: str) -> None:
        self.reason = reason
        now = dt_util.utcnow()
        age = (now - self.sent_at).total_seconds() if self.sent_at else 1e9
        self.release_pending = False
        actual = self.actual()
        if self.sent is not None and amps >= self.sent and actual is not None and abs(actual - self.sent) >= 1 \
                and age >= 30:
            # Laddboxen visar inte det AXOS skrev: skriv igen (en sänkning skrivs alltid direkt nedan ändå).
            self.unconfirmed += 1
            _LOGGER.warning("Laddboxen visar %s A fast AXOS skrev %s A: skriver igen", actual, self.sent)
            await self._write(min(amps, self.sent))
            return
        if actual is not None and self.sent is not None and abs(actual - self.sent) < 1:
            self.unconfirmed = 0
        if self.sent is None or amps < self.sent:
            await self._write(amps)                       # sänkning: direkt
        elif amps >= self.sent + 1 and age >= 60:
            await self._write(amps)                       # höjning: högst en gång i minuten
        elif self.mode() == "easee" and age >= RENEW_S:
            await self._write(self.sent)                  # förnya gränsen innan den löper ut

    async def release(self) -> None:
        """Ge laddboxen full ström igen. Går det inte kommer AXOS ihåg det och försöker igen vid nästa anrop."""
        self._gen += 1
        if self.release_pending or (self.sent is not None and self.sent < self.max_a):
            self.reason = "styrningen av laddströmmen är av"
            try:
                await self._write(int(self.max_a))
            except Exception as err:   # noqa: BLE001
                self.release_pending = True
                _LOGGER.warning("Kunde inte ge laddboxen full ström igen, försöker igen: %s", err)
                return
            if self.mode() == "entity":
                actual = self.actual()
                if actual is None or abs(actual - self.max_a) >= 1:
                    self.release_pending = True    # laddboxen tog inte emot det, eller syns inte: försök igen
                    return
        self.release_pending = False
        self.sent, self.sent_at = None, None

    async def pause_switch(self) -> None:
        """Slå av laddboxen när inte ens minsta ström ryms (bara när AXOS inte styr brytaren på annat sätt)."""
        if self.switch_entity:
            st = self.hass.states.get(self.switch_entity)
            if st is not None and st.state == "on":
                # Ägarskapet antecknas före anropet: avbryts det efter att laddboxen slagits av vet AXOS ändå.
                self.paused_switch = True
                try:
                    await self.hass.services.async_call(self.switch_entity.split(".")[0], "turn_off",
                                                        {"entity_id": self.switch_entity}, blocking=True)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    after = self.hass.states.get(self.switch_entity)
                    if after is not None and after.state == "on":
                        self.paused_switch = False     # gick inte fram: AXOS äger ingen paus
                    raise

    async def resume_switch(self) -> None:
        if self.paused_switch and self.switch_entity:
            await self.hass.services.async_call(self.switch_entity.split(".")[0], "turn_on",
                                                {"entity_id": self.switch_entity}, blocking=True)
            st = self.hass.states.get(self.switch_entity)
            if st is None or st.state == "on":
                self.paused_switch = False

    def status(self) -> dict[str, Any]:
        return {"laddström_a": self.sent, "varför": self.reason, "sätt": self.mode(),
                "obekräftade": self.unconfirmed, "pausad_av_säkringen": self.paused_switch}
