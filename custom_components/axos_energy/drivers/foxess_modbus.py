"""Drivrutin för FoxESS via Home Assistants foxess_modbus-integration.

Styr bara fyra entiteter: arbetsläge, laddeffekt, lägsta nivå vid nätdrift och
max urladdningsström. Läser alltid först och skriver bara vid ändring (WriteGuard).
Originalvärdet för max urladdningsström sparas och återställs exakt.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .base import Driver
from .guard import WriteGuard

_LOGGER = logging.getLogger(__name__)

SELF_USE = "Self Use"
FORCE_CHARGE = "Force Charge"
FEED_IN = "Feed-in First"


@dataclass
class FoxessModbusEntities:
    work_mode: str = "select.foxess_modbus_work_mode"
    force_charge_power: str = "number.foxess_modbus_force_charge_power"
    min_soc_on_grid: str = "number.foxess_modbus_min_soc_on_grid"
    max_discharge_current: str = "number.foxess_modbus_max_discharge_current"


CONFIRM_S = 45          # så länge efter en skrivning som växelriktarens verkliga värde ska synas


def _same_value(a: object, b: object) -> bool:
    try:
        x, y = float(a), float(b)                         # type: ignore[arg-type]
        # Relativ tolerans: en procentnivå får avrundas en halv enhet, en effekt i kW bara ett par procent.
        return abs(x - y) <= max(0.051, abs(y) * 0.01) if abs(y) < 20 else abs(x - y) <= max(0.51, abs(y) * 0.01)
    except (TypeError, ValueError):
        return str(a) == str(b)


class DriverError(Exception):
    """Något i växelriktaren gick inte att läsa eller skriva."""


class FoxessModbusDriver(Driver):
    capabilities = frozenset({"limit_discharge"})

    def __init__(self, hass: HomeAssistant, entry_id: str, *,
                 min_soc_pct: float, max_soc_pct: float, max_power_kw: float,
                 entities: FoxessModbusEntities | None = None,
                 guard: WriteGuard | None = None) -> None:
        """Alla gränser kommer från kundens inställningar (eller auto-inlärning), aldrig från koden."""
        self.hass = hass
        self.e = entities or FoxessModbusEntities()
        self.min_soc_pct = min_soc_pct
        self.max_soc_pct = max_soc_pct
        self.max_power_kw = max_power_kw   # kan uppdateras av PowerLimitLearner
        self.guard = guard or WriteGuard(min_interval_s=60)
        self._store = Store(hass, 1, f"axos_energy_driver_{entry_id}")
        self._original_current: float | None = None
        self._loaded = False
        # Det AXOS skrivit men inte sett i växelriktaren än: entitet -> (värde, första skrivningen)
        self._expect: dict[str, tuple[object, datetime]] = {}

    # --- hjälpare -------------------------------------------------------
    def _state(self, entity_id: str) -> Any:
        st = self.hass.states.get(entity_id)
        if st is None or st.state in ("unknown", "unavailable"):
            raise DriverError(f"{entity_id} är inte tillgänglig")
        return st

    def _number(self, entity_id: str) -> float:
        try:
            return float(self._state(entity_id).state)
        except ValueError as err:
            raise DriverError(f"{entity_id} har inget talvärde") from err

    async def _write(self, key: str, domain: str, service: str, data: dict[str, Any],
                     current: object, wanted: object, tolerance: float = 0.0,
                     force: bool = False) -> bool:
        now = dt_util.utcnow()
        ok, reason = self.guard.decide(key, current, wanted, now, tolerance, force)
        if not ok:
            _LOGGER.debug("Skriver inte %s: %s", key, reason)
            entity = data.get("entity_id")
            prev = self._expect.get(entity) if entity else None
            if prev is not None and not _same_value(prev[0], wanted) and _close(current, wanted, tolerance):
                # Växelriktaren står redan på det som önskas nu, och det är inte ett eko av den äldre skrivningen
                # (den gällde ett annat värde, till exempel ett golv från ett hålläge före ett släpp): den äldre
                # skrivningen väntar inte längre på bekräftelse.
                self._expect.pop(entity, None)
            return False
        await self.hass.services.async_call(domain, service, data, blocking=True)
        self.guard.record(key, now, wanted)
        entity = data.get("entity_id")
        if entity:
            prev = self._expect.get(entity)
            # Samma värde igen: behåll tiden för första försöket, så att ett kommando som aldrig fastnar syns.
            self._expect[entity] = (wanted, prev[1] if prev and _same_value(prev[0], wanted) else now)
        _LOGGER.info("Skrev %s = %s", key, wanted)
        return True

    def awaiting_confirmation(self) -> bool:
        """Finns det skrivningar som växelriktaren inte har bekräftat än?"""
        return bool(self._expect)

    def unconfirmed(self) -> str | None:
        """Har växelriktaren genomfört det AXOS skrev? foxess_modbus visar det skrivna värdet i 5 sekunder och
        läser sedan det verkliga, så efter CONFIRM_S syns det om skrivningen fastnade. Returnerar en beskrivning
        av det som inte genomförts, annars None. Läser bara Home Assistants tillstånd: skriver ingenting."""
        now = dt_util.utcnow()
        problems = []
        for entity, (wanted, since) in list(self._expect.items()):
            if (now - since).total_seconds() < CONFIRM_S:
                continue
            st = self.hass.states.get(entity)
            if st is None or st.state in ("unknown", "unavailable"):
                continue                       # syns inte just nu: det hanteras som ett vanligt avbrott
            if _same_value(st.state, wanted):
                del self._expect[entity]       # genomfört
            else:
                problems.append(f"{entity} står på {st.state}, AXOS skrev {wanted}")
        return "växelriktaren genomförde inte kommandot: " + "; ".join(problems) if problems else None

    async def _set_mode(self, option: str, force: bool = False) -> bool:
        st = self._state(self.e.work_mode)
        options = st.attributes.get("options") or []
        if options and option not in options:
            raise DriverError(f"Arbetsläget '{option}' finns inte (har: {options})")
        # Att lämna Force Charge är alltid säkert och får aldrig fastna i skrivskyddet (belastningsskyddet,
        # effektavgiften eller ett stopp kan behöva det inom samma minut som laddningen startade).
        leaving_charge = st.state == FORCE_CHARGE and option != FORCE_CHARGE
        return await self._write("work_mode", "select", "select_option",
                                 {"entity_id": self.e.work_mode, "option": option},
                                 st.state, option, force=force or leaving_charge)

    async def _set_number(self, key: str, entity_id: str, value: float,
                          tolerance: float = 0.0, force: bool = False) -> bool:
        st = self._state(entity_id)
        lo = float(st.attributes.get("min", value))
        hi = float(st.attributes.get("max", value))
        value = round(min(max(value, lo), hi), 3)
        return await self._write(key, "number", "set_value",
                                 {"entity_id": entity_id, "value": value},
                                 st.state, value, tolerance, force)

    # --- Driver-gränssnittet -------------------------------------------
    def _register_min_kw(self, entity_id: str, factor: float = 1.0) -> float:
        """Registrets lägsta värde (kW). AXOS avrundar aldrig upp till det: ryms det inte laddar AXOS inte."""
        try:
            lo = float(self._state(entity_id).attributes.get("min", 0) or 0) / factor
        except (DriverError, TypeError, ValueError):
            return 0.0
        return lo if lo == lo and lo > 0 else 0.0

    @property
    def min_power_kw(self) -> float:
        try:
            return self._register_min_kw(self.e.force_charge_power)
        except AttributeError:
            return 0.0

    async def grid_charge(self, power_kw: float) -> None:
        power = min(max(power_kw, 0.0), self.max_power_kw)
        if power < self._register_min_kw(self.e.force_charge_power) - 1e-6:
            # Registret tar inte så låg effekt: att skriva skulle avrundas upp förbi taket. Ladda inte alls.
            await self.normal()
            raise DriverError(f"laddeffekten {power:.2f} kW är lägre än vad växelriktaren tar emot "
                              f"({self._register_min_kw(self.e.force_charge_power):.2f} kW): laddar inte")
        # Registrets största värde och steg: avrunda alltid NEDÅT, aldrig förbi taket.
        try:
            attrs = self._state(self.e.force_charge_power).attributes
            hi = float(attrs.get("max", power) or power)
            step = float(attrs.get("step", 0) or 0)
        except (DriverError, TypeError, ValueError):
            hi, step = power, 0.0
        if hi == hi and hi > 0:
            power = min(power, hi)
        if step == step and step > 0:
            power = math.floor(power / step + 1e-9) * step
        try:
            current = self._number(self.e.force_charge_power)
            lower = power < current - 1e-3
        except DriverError:
            lower = False
        # En sänkning är en säkerhetsåtgärd (huvudsäkringen, effektavgiften) och går före skrivskyddets intervall,
        # och skrivs alltid, hur liten den än är. Bara höjningar får vänta tills de är minst 0,1 kW.
        await self._set_number("force_charge_power", self.e.force_charge_power, power,
                               tolerance=0.0 if lower else 0.1, force=lower)
        self.last_charge_kw = power
        await self._set_mode(FORCE_CHARGE)

    def _floor_shortfall(self, entity_id: str, level: float) -> str | None:
        """Kan växelriktaren ställa golvet så högt? Annars kan batteriet inte hållas på nivån (och det sägs)."""
        try:
            hi = float(self._state(entity_id).attributes.get("max", 100) or 100)
        except (DriverError, TypeError, ValueError):
            return None
        if hi == hi and hi < level - 1:
            return f"växelriktarens lägsta nivå går bara att ställa till {hi:.0f} %, så batteriet kan inte hållas på {level:.0f} %"
        return None

    async def hold(self, soc_pct: int) -> None:
        level = min(max(float(soc_pct), self.min_soc_pct), 100.0)   # aldrig under nuvarande nivå, även över maxnivån
        self.hold_shortfall = self._floor_shortfall(self.e.min_soc_on_grid, level)
        await self._set_mode(SELF_USE)
        await self._set_number("min_soc_on_grid", self.e.min_soc_on_grid, level, tolerance=1.0,
                               force=self._raises_floor(level))

    async def feed_in(self, soc_pct: int) -> None:
        """Feed-in First, med lägsta nivå på nuvarande nivå så att batteriet inte töms ut på nätet."""
        st = self._state(self.e.work_mode)
        options = st.attributes.get("options") or []
        if options and FEED_IN not in options:
            await self.hold(soc_pct)           # läget finns inte på den här anläggningen
            return
        level = min(max(float(soc_pct), self.min_soc_pct), 100.0)   # aldrig under nuvarande nivå, även över maxnivån
        # Vid försäljning skrivs varje höjning av golvet (även under en procentenhet): annars kunde batteriet säljas ut
        # en bit under nuvarande nivå. En sänkning inom en procentenhet skrivs inte (färre skrivningar).
        try:
            raising = level > self._number(self.e.min_soc_on_grid) + 1e-6
        except DriverError:
            raising = False
        await self._set_number("min_soc_on_grid", self.e.min_soc_on_grid, level, tolerance=0.0 if raising else 1.0,
                               force=self._raises_floor(level))
        if self.e.min_soc_on_grid in self._expect:
            # Golvet är nyss skrivet och inte bekräftat än: sälj inte förrän växelriktaren visat att det fastnat,
            # annars kan batteriet tömmas på nätet. Till dess Self Use med samma golv.
            await self._set_mode(SELF_USE)
            return
        await self._set_mode(FEED_IN)

    def _raises_floor(self, level: float) -> bool:
        """Att höja lägsta nivån skyddar batteriet (inget oplanerat urladdande) och får gå före intervallet."""
        try:
            return level > self._number(self.e.min_soc_on_grid) + 1.0
        except DriverError:
            return False

    async def normal(self) -> None:
        await self._set_mode(SELF_USE)
        await self._set_number("min_soc_on_grid", self.e.min_soc_on_grid, self.min_soc_pct, tolerance=0.5)
        await self.limit_discharge(None)

    async def release(self) -> None:
        """Som normal, men skrivs även om AXOS nyss skrev något: ett släpp får aldrig fastna i skrivskyddet."""
        # Laddeffekten spelar ingen roll i Self Use: en tidigare skrivning av den som växelriktaren inte visat får inte
        # göra att släppet räknas som misslyckat (det skulle försökas om för alltid och stoppa en omladdning).
        self._expect.pop(self.e.force_charge_power, None)
        await self._set_mode(SELF_USE, force=True)
        await self._set_number("min_soc_on_grid", self.e.min_soc_on_grid, self.min_soc_pct, tolerance=0.5, force=True)
        await self.limit_discharge(None)

    async def limit_discharge(self, amps: float | None) -> None:
        if not self._loaded:
            saved = await self._store.async_load() or {}
            self._original_current = saved.get("original_current")
            self._loaded = True
        if amps is None:
            if self._original_current is None:
                return
            # Originalet glöms först när växelriktaren visar det igen. Struntar den i återställningen ligger
            # originalet kvar (även över en omstart) och skrivs igen nästa gång.
            try:
                # Bara ett bekräftat värde räknas: ett nyss skrivet (som väntar på växelriktarens svar) kan vara ett
                # eko från integrationen, inte växelriktaren.
                if (self.e.max_discharge_current not in self._expect
                        and _close(self._number(self.e.max_discharge_current), self._original_current, 0.5)):
                    self._original_current = None
                    await self._store.async_save({"original_current": None})
                    return
            except DriverError:
                pass
            await self._set_number("max_discharge_current", self.e.max_discharge_current,
                                   self._original_current, tolerance=0.0, force=True)
            return
        if self._original_current is None:
            self._original_current = self._number(self.e.max_discharge_current)
            await self._store.async_save({"original_current": self._original_current})
        await self._set_number("max_discharge_current", self.e.max_discharge_current,
                               amps, tolerance=0.5)


def _close(current: object, wanted: object, tolerance: float) -> bool:
    try:
        return abs(float(current) - float(wanted)) <= max(tolerance, 1e-9)
    except (TypeError, ValueError):
        return str(current) == str(wanted)
