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
    """Hur många ampere bilen får ladda med just nu. fuse_room_kw och peak_room_kw är hur mycket mer huset får
    ta (kan vara negativt), solar_surplus_kw är solens överskott utöver huset utan bilen (None = ingen solgräns)."""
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
    if not math.isfinite(allowed):
        allowed = min_a
    return int(max(min_a, min(max_a, math.floor(allowed + 1e-6))))


class EvCurrentControl:
    def __init__(self, hass: HomeAssistant, *, switch_entity: str | None, current_entity: str | None,
                 max_a: float, min_a: float = 6.0, phases: int = 3) -> None:
        self.hass = hass
        self.switch_entity, self.current_entity = switch_entity, current_entity
        self.max_a, self.min_a, self.phases = float(max_a), float(min_a), int(phases)
        self.sent: int | None = None
        self.sent_at: datetime | None = None
        self.reason = ""

    def mode(self) -> str | None:
        if self.current_entity:
            return "entity"
        if self.switch_entity:
            entry = er.async_get(self.hass).async_get(self.switch_entity)
            if entry and entry.platform == "easee" and entry.device_id:
                return "easee"
        return None

    async def _write(self, amps: int) -> None:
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
        else:
            return
        self.sent, self.sent_at = amps, dt_util.utcnow()
        _LOGGER.info("Laddström %s A (%s)", amps, self.reason)

    async def update(self, amps: int, reason: str) -> None:
        self.reason = reason
        now = dt_util.utcnow()
        age = (now - self.sent_at).total_seconds() if self.sent_at else 1e9
        if self.sent is None or amps < self.sent:
            await self._write(amps)                       # sänkning: direkt
        elif amps >= self.sent + 1 and age >= 60:
            await self._write(amps)                       # höjning: högst en gång i minuten
        elif self.mode() == "easee" and age >= RENEW_S:
            await self._write(self.sent)                  # förnya gränsen innan den löper ut

    async def release(self) -> None:
        """Ge laddboxen full ström igen (eller låt Easees gräns löpa ut)."""
        if self.sent is not None and self.sent < self.max_a:
            self.reason = "styrningen av laddströmmen är av"
            try:
                await self._write(int(self.max_a))
            except Exception as err:   # noqa: BLE001
                _LOGGER.warning("Kunde inte ge laddboxen full ström igen: %s", err)
        self.sent, self.sent_at = None, None

    def status(self) -> dict[str, Any]:
        return {"laddström_a": self.sent, "varför": self.reason, "sätt": self.mode()}
