"""Drivrutiner för fler märken, byggda från koden i respektive Home Assistant-integration.

Ingen av dem är provad på en riktig anläggning än. De är skrivna efter hur integrationerna själva namnger och
skriver sina entiteter och tjänster (källkoden är öppen), och testade mot låtsasenheter som beter sig likadant.
Varje drivrutin hittar sina entiteter själv på slutet av entitets-id:t (t.ex. "..._storage_control_mode"), så att
enhetens namn inte spelar någon roll.

Gemensamt för alla:
- Skriver bara när något ska ändras, och aldrig oftare än skrivskyddet tillåter (växelriktarens minne).
- Att lämna laddning, och att sänka laddeffekten, går alltid före skrivskyddets intervall.
- Kontrollen av kommandon (unconfirmed) gäller alla väljare, tal och brytare som skrivs.
- Kan växelriktaren inte styra laddeffekten (power_control = False) laddar AXOS bara när hela effekten ryms under
  huvudsäkringen och effektavgiften. Annars laddar den inte alls, i stället för att ladda för mycket.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .base import Driver
from .foxess_modbus import DriverError, FoxessModbusDriver
from .guard import WriteGuard

_LOGGER = logging.getLogger(__name__)


def _ends(entity_id: str, ending: str) -> bool:
    obj = entity_id.split(".", 1)[1]
    return obj == ending or obj.endswith("_" + ending)


class EntityDriver(FoxessModbusDriver):
    """Gemensam grund: hittar entiteter från rätt integration och enhet, och skriver dem med skrivskydd och kontroll."""

    brand = ""
    integration = ""                       # Home Assistant-integrationen som skapar entiteterna
    PLATFORMS: tuple[str, ...] = ()         # integrationens namn i entitetsregistret (om annat än integration)
    REQUIRED_OPTIONS: dict[str, tuple[str, ...]] = {}   # lägen som måste finnas för att AXOS ska kunna styra
    POWER_ROLE: str | None = None           # talet med laddeffekten (för lägsta tillåtna effekt)
    capabilities: frozenset[str] = frozenset()
    power_control = True                   # kan laddeffekten styras?
    can_hold = True
    # roll -> (domän, slut på entitets-id). Krävs för att styrningen ska få slås på.
    REQUIRED: dict[str, tuple[str, tuple[str, ...]]] = {}
    OPTIONAL: dict[str, tuple[str, tuple[str, ...]]] = {}

    def __init__(self, hass: HomeAssistant, entry_id: str, *, min_soc_pct: float, max_soc_pct: float,
                 max_power_kw: float, guard: WriteGuard | None = None, device_id: str | None = None) -> None:
        super().__init__(hass, entry_id, min_soc_pct=min_soc_pct, max_soc_pct=max_soc_pct,
                         max_power_kw=max_power_kw, guard=guard)
        self._ids: dict[str, str] = {}
        self._wanted_device = device_id or None     # vald av kunden i Konfigurera → Växelriktaren
        self._device: str | None = None
        self._ambiguous: list[str] = []             # flera kompletta växelriktare och ingen vald: AXOS gissar inte
        self._changed_any = False
        # Senaste kommandot var laddning från nätet. Okänt vid start räknas som ja: växelriktaren kan stå kvar i en
        # laddning sedan före omstarten, och första släppet ska då gå fram.
        self._in_charge = True

    # --- det AXOS ändrat och ska ställa tillbaka, sparat över omstarter ---
    async def _bload(self) -> dict:
        if getattr(self, "_bdata", None) is None:
            self._bdata = dict(await self._store.async_load() or {})
        return self._bdata

    async def _remember(self, key: str, value: Any) -> None:
        data = await self._bload()
        if key not in data and value is not None:
            data[key] = value
            await self._store.async_save(data)

    async def _recall(self, key: str) -> Any:
        return (await self._bload()).get(key)

    async def _forget(self, key: str) -> None:
        data = await self._bload()
        if key in data:
            del data[key]
            await self._store.async_save(data)

    @property
    def platforms(self) -> tuple[str, ...]:
        return self.PLATFORMS or (self.integration,)

    @property
    def min_power_kw(self) -> float:
        """Lägsta laddeffekt växelriktaren tar emot. En lägre gräns från säkringsskyddet betyder ingen laddning."""
        role = self.POWER_ROLE
        if not role or not self.power_control:
            return 0.0
        try:
            st = self._state(self.ent(role))
            return max(0.0, float(st.attributes.get("min", 0) or 0)) / 1000
        except (DriverError, TypeError, ValueError):
            return 0.0

    # --- hitta entiteter ---------------------------------------------------------------------------------------
    def _find(self, role: str) -> str | None:
        """Hitta entiteten för en roll: bara bland den valda integrationens entiteter (Home Assistants register),
        och alla roller från samma enhet. Så kan AXOS aldrig skriva till en annan växelriktare eller integration."""
        if role in self._ids and self.hass.states.get(self._ids[role]) is not None:
            return self._ids[role]
        spec = self.REQUIRED.get(role) or self.OPTIONAL.get(role)
        if not spec:
            return None
        domain, endings = spec
        reg = er.async_get(self.hass)
        entries = [e for e in list(getattr(reg, "entities", {}).values())
                   if e.entity_id.split(".", 1)[0] == domain and getattr(e, "platform", None) in self.platforms
                   and not getattr(e, "disabled_by", None)]
        entries = [e for e in entries if self.hass.states.get(e.entity_id) is not None]   # måste också synas
        if entries and self._device is None:
            self._device = self._complete_device(reg)
            if self._ambiguous or (self._wanted_device and self._device is None):
                return None                      # flera möjliga växelriktare, eller den valda finns inte: gissa inte
        if entries:
            for ending in endings:
                hits = [e for e in entries if _ends(e.entity_id, ending)]
                if self._device is not None:
                    hits = [e for e in hits if getattr(e, "device_id", None) in (self._device, None)]
                if hits:
                    hit = sorted(hits, key=lambda e: e.entity_id)[0]
                    if self._device is None and getattr(hit, "device_id", None):
                        self._device = hit.device_id
                    self._ids[role] = hit.entity_id
                    return hit.entity_id
            return None
        if self._platform_registered(reg) or self._wanted_device:
            # integrationen finns i registret men har inte den här entiteten, eller kunden valde en viss
            # växelriktare som inte syns: aldrig någon annan entitet i stället
            return None
        # Inget i registret (t.ex. entiteter från YAML): bara om det finns exakt en som passar, och aldrig en entitet
        # som en annan integration har registrerat (den tillhör en annan växelriktare eller något helt annat).
        registered = {e.entity_id for e in list(getattr(reg, "entities", {}).values())}
        for ending in endings:
            hits = [st.entity_id for st in self.hass.states.async_all(domain)
                    if _ends(st.entity_id, ending) and st.entity_id not in registered]
            if len(hits) == 1:
                self._ids[role] = hits[0]
                return hits[0]
            if len(hits) > 1:
                return None                      # flera möjliga: gissa inte
        return None

    def _complete_device(self, reg: Any) -> str | None:
        """Den enhet som har alla entiteter som krävs (så att två växelriktare aldrig blandas)."""
        all_entries = [e for e in list(getattr(reg, "entities", {}).values())
                       if getattr(e, "platform", None) in self.platforms and not getattr(e, "disabled_by", None)
                       and self.hass.states.get(e.entity_id) is not None]
        devices = sorted({getattr(e, "device_id", None) for e in all_entries} - {None})
        complete = []
        for device in devices:
            mine = [e for e in all_entries if getattr(e, "device_id", None) == device]
            if all(any(e.entity_id.split(".", 1)[0] == dom and any(_ends(e.entity_id, x) for x in ends) for e in mine)
                   for dom, ends in self.REQUIRED.values()):
                complete.append(device)
        self._ambiguous = []
        if self._wanted_device:
            return self._wanted_device if self._wanted_device in devices else None
        if len(complete) > 1:
            self._ambiguous = complete
            return None
        return complete[0] if complete else None

    def _platform_registered(self, reg: Any) -> bool:
        return any(getattr(e, "platform", None) in self.platforms for e in list(getattr(reg, "entities", {}).values()))

    def ent(self, role: str) -> str:
        entity_id = self._find(role)
        if entity_id is None:
            raise DriverError(f"{self.brand}: hittar ingen entitet för {role} ({self.REQUIRED.get(role, ('', ('?',)))[1][0]})")
        return entity_id

    def has(self, role: str) -> bool:
        return self._find(role) is not None

    def missing(self) -> list[str]:
        """Det som saknas för att styra (för spärren innan styrningen slås på). Tom lista = allt finns."""
        out = []
        for role in self.REQUIRED:
            self._find(role)
            break
        if self._ambiguous:
            return [f"{len(self._ambiguous)} växelriktare från {self.brand} hittades. Välj vilken AXOS ska styra under "
                    "Konfigurera → Växelriktaren"]
        if self._wanted_device and self._device is None:
            return ["den valda växelriktaren finns inte längre. Välj den igen under Konfigurera → Växelriktaren"]
        for role, (domain, endings) in self.REQUIRED.items():
            entity_id = self._find(role)
            st = self.hass.states.get(entity_id) if entity_id else None
            bad = ("unavailable",) if domain == "button" else ("unknown", "unavailable")   # en knapp är "unknown" tills den tryckts
            if st is None or st.state in bad:
                out.append(entity_id or f"{domain}.…_{endings[0]}")
                continue
            need = self.REQUIRED_OPTIONS.get(role)
            options = st.attributes.get("options") or []
            if need and options and not set(need) <= set(options):
                out.append(f"{entity_id} saknar läget {', '.join(sorted(set(need) - set(options)))}")
        return out

    # --- skriva ------------------------------------------------------------------------------------------------
    async def _sel(self, role: str, option: str, force: bool = False) -> bool:
        entity_id = self.ent(role)
        st = self._state(entity_id)
        options = st.attributes.get("options") or []
        if options and option not in options:
            raise DriverError(f"{entity_id}: läget '{option}' finns inte (har: {options})")
        done = await self._write(role, "select", "select_option", {"entity_id": entity_id, "option": option},
                                 st.state, option, force=force)
        self._changed_any |= bool(done)
        return done

    async def _num(self, role: str, value: float, tolerance: float = 0.0, force: bool = False) -> bool:
        done = await self._set_number(role, self.ent(role), value, tolerance=tolerance, force=force)
        self._changed_any |= bool(done)
        return done

    async def _sw(self, role: str, on: bool, force: bool = False) -> bool:
        entity_id = self.ent(role)
        st = self._state(entity_id)
        done = await self._write(role, "switch", "turn_on" if on else "turn_off", {"entity_id": entity_id},
                                 st.state, "on" if on else "off", force=force)
        self._changed_any |= bool(done)
        return done

    async def _call(self, key: str, domain: str, service: str, data: dict[str, Any]) -> None:
        """Ett kommando utan tillstånd att jämföra med (tjänst eller knapp). Räknas i dagsbudgeten."""
        now = dt_util.utcnow()
        ok, why = self.guard.decide(key, None, object(), now, force=True)   # budgeten gäller, intervallet inte
        if not ok:
            raise DriverError(f"{self.brand}: {why}")
        await self.hass.services.async_call(domain, service, data, blocking=True)
        self.guard.record(key, now)
        _LOGGER.info("%s: %s.%s %s", self.brand, domain, service, {k: v for k, v in data.items() if k != "device_id"})

    def _number_state(self, role: str) -> float | None:
        try:
            return float(self._state(self.ent(role)).state)
        except (DriverError, ValueError):
            return None

    async def _power(self, role: str, watts: float, step: float = 100) -> None:
        """Laddeffekt: en höjning skrivs bara om den är större än step (sparar skrivningar), men en sänkning skrivs
        alltid och direkt, så att effekten aldrig ligger över säkringsskyddets eller effektavgiftens gräns."""
        current = self._number_state(role)
        if current is not None and current > watts:
            await self._num(role, watts, tolerance=0.0, force=True)
        else:
            await self._num(role, watts, tolerance=step)

    async def _checked_watts(self, role: str, watts: float) -> float:
        """Laddeffekten i W för registret, kontrollerad mot registrets enhet och lägsta värde. Går den inte att
        skriva utan att hamna över taket laddar AXOS inte alls (aldrig en avrundning uppåt)."""
        try:
            attrs = self._state(self.ent(role)).attributes
        except DriverError:
            return watts
        unit = str(attrs.get("unit_of_measurement") or "").strip().lower()
        if unit not in ("", "w", "kw"):
            await self._normal(True)
            raise DriverError(f"{self.brand}: effektregistret anges i {unit}, inte i W: AXOS laddar inte "
                              "(det går inte att veta vilken effekt det blir)")
        try:
            lo = float(attrs.get("min", 0) or 0)
        except (TypeError, ValueError):
            lo = 0.0
        if unit == "kw":
            lo *= 1000
        if lo == lo and lo > 0 and watts < lo - 1e-6:
            await self._normal(True)
            raise DriverError(f"{self.brand}: laddeffekten {watts:.0f} W är lägre än registrets minsta "
                              f"({lo:.0f} W): laddar inte")
        return watts

    def _lower(self, role: str, value: float, step: float) -> bool:
        current = self._number_state(role)
        return current is not None and value < current - step

    def _floor(self, soc_pct: int) -> float:
        return min(max(float(soc_pct), self.min_soc_pct), 100.0)

    # --- gemensamt gränssnitt ----------------------------------------------------------------------------------
    async def limit_discharge(self, amps: float | None) -> None:
        await Driver.limit_discharge(self, amps)

    async def feed_in(self, soc_pct: int) -> None:
        await self.hold(soc_pct)              # märken utan eget säljläge: batteriet hålls, solöverskottet säljs ändå

    async def grid_charge(self, power_kw: float) -> None:
        raise NotImplementedError

    async def hold(self, soc_pct: int) -> None:
        raise NotImplementedError

    async def release(self) -> None:
        await self._normal(force=True)

    async def normal(self) -> None:
        await self._normal(force=self._in_charge)

    async def _normal(self, force: bool) -> None:
        raise NotImplementedError


# ------------------------------------------------------------------------------------------------------------------
class HuaweiSolarDriver(EntityDriver):
    """Huawei SUN2000 + LUNA2000 via integrationen huawei_solar (wlcrs). Laddning från nätet med tjänsten
    forcible_charge (effekt i W och en varaktighet: slutar av sig själv om AXOS försvinner), håll med
    "Maximum discharging power" = 0 W, normalläge med det ursprungliga värdet tillbaka."""
    brand, integration = "Huawei", "huawei_solar"
    REQUIRED = {"discharge_power": ("number", ("maximum_discharging_power",))}

    def missing(self) -> list[str]:
        out = super().missing()
        if not out:
            try:
                self._device_id()
            except DriverError as err:
                out.append(str(err))
        return out
    DURATION_MIN = 30                       # en laddning i taget gäller så här länge
    RENEW_S = 20 * 60                       # förnyas när den gått så här länge

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._forcing: tuple[int, datetime] | None = None   # (W, när kommandot gavs)
        self._orig_discharge: float | None = None

    def _device_id(self) -> str:
        entry = er.async_get(self.hass).async_get(self.ent("discharge_power"))
        if not entry or not entry.device_id:
            raise DriverError("Huawei: hittar inte batteriets enhet i Home Assistant")
        return entry.device_id

    async def _remember_discharge(self) -> None:
        if self._orig_discharge is None:
            await self._load_original()
            current = self._number_state("discharge_power")
            if self._original_current is not None:
                self._orig_discharge = self._original_current
            elif current is not None and current > 0:
                self._orig_discharge = current
                self._original_current = current
                await self._store.async_save({"original_discharge_current": current})

    async def _load_original(self) -> None:
        if not self._loaded:
            data = await self._store.async_load() or {}
            self._original_current = data.get("original_discharge_current")
            self._loaded = True

    async def grid_charge(self, power_kw: float) -> None:
        watts = int(math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000))
        await self._remember_discharge()
        now = dt_util.utcnow()
        if self._forcing is not None:
            last_w, since = self._forcing
            if 0 <= watts - last_w < 100 and (now - since).total_seconds() < self.RENEW_S:
                return                          # pågår redan; en sänkning skickas alltid
        await self._call("forcible_charge", "huawei_solar", "forcible_charge",
                         {"device_id": self._device_id(), "duration": self.DURATION_MIN, "power": watts})
        self._forcing, self._in_charge = (watts, now), True

    async def _stop_forcing(self) -> None:
        if self._forcing is not None or self._in_charge:
            await self._call("stop_forcible_charge", "huawei_solar", "stop_forcible_charge",
                             {"device_id": self._device_id()})
        self._forcing, self._in_charge = None, False

    async def hold(self, soc_pct: int) -> None:
        await self._remember_discharge()
        await self._stop_forcing()
        await self._num("discharge_power", 0, tolerance=50, force=True)

    async def _normal(self, force: bool) -> None:
        await self._stop_forcing()
        await self._remember_discharge()
        if self._orig_discharge is not None:
            await self._num("discharge_power", self._orig_discharge, tolerance=50, force=force)
        else:
            st = self._state(self.ent("discharge_power"))
            await self._num("discharge_power", float(st.attributes.get("max", 5000)), tolerance=50, force=force)

    async def release(self) -> None:
        self._in_charge = True                  # stoppa alltid en eventuell laddning vid släpp
        await self._normal(force=True)


# ------------------------------------------------------------------------------------------------------------------
class SungrowDriver(EntityDriver):
    """Sungrow SH-serien via integrationen sungrow_modbus (både mkaiser och MHultman använder samma domän och samma
    entitetsnamn). OBS: Sungrows dokumentation anger procent i stället för W för effektregistret på RT-modellerna;
    MHultmans integration har sett W på de modeller den provats på. Det måste bekräftas på första RT-anläggningen. EMS-läge "forced" med kommandot charge och
    en effekt i W för laddning, "forced" + stop för att hålla, "self_consumption" för normalläge."""
    brand, integration = "Sungrow", "sungrow_modbus"
    REQUIRED = {"ems": ("select", ("ems_mode",)),
                "cmd": ("select", ("battery_forced_charge_discharge", "forced_charge_discharge")),
                "power": ("number", ("battery_forced_charge_discharge_power", "forced_charge_discharge_power"))}
    REQUIRED_OPTIONS = {"ems": ("self_consumption", "forced"), "cmd": ("stop", "charge")}
    POWER_ROLE = "power"

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 10) * 100      # nedåt till hela 100 W
        watts = await self._checked_watts("power", watts)
        await self._power("power", watts)
        await self._sel("cmd", "charge")
        await self._sel("ems", "forced")
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        force = self._in_charge
        await self._sel("cmd", "stop", force=force)
        await self._sel("ems", "forced", force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._sel("cmd", "stop", force=force)
        await self._sel("ems", "self_consumption", force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class SolarEdgeDriver(EntityDriver):
    """SolarEdge med batteri via solaredge_modbus_multi. Storage Control Mode "Remote Control" med Storage Command
    Mode. Kommandot har en tidsgräns (2 timmar) som förnyas varje timme: försvinner AXOS går växelriktaren
    tillbaka till sitt standardläge, som sätts till Maximize Self Consumption."""
    brand, integration = "SolarEdge", "solaredge_modbus_multi"
    REQUIRED = {"control": ("select", ("storage_control_mode",)),
                "command": ("select", ("storage_command_mode",)),
                "default": ("select", ("storage_default_mode",)),
                "ac_policy": ("select", ("ac_charge_policy",)),
                "charge_limit": ("number", ("storage_charge_limit",)),
                "timeout": ("number", ("storage_command_timeout",))}
    REQUIRED_OPTIONS = {"control": ("Remote Control", "Maximize Self Consumption"),
                        "command": ("Charge from Solar Power and Grid", "Charge from Solar Power", "Solar Power Only (Off)"),
                        "default": ("Maximize Self Consumption",), "ac_policy": ("Always Allowed",)}
    POWER_ROLE = "charge_limit"
    TIMEOUT_S = 7200
    RENEW_S = 3600

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._renewed: datetime | None = None

    async def _remote(self, command: str, force: bool) -> None:
        await self._sel("default", "Maximize Self Consumption")       # dit den går om tidsgränsen löper ut
        await self._num("timeout", self.TIMEOUT_S, tolerance=60)
        await self._sel("control", "Remote Control", force=force)
        await self._sel("command", command, force=force)
        now = dt_util.utcnow()
        if self._renewed is None:
            self._renewed = now
        elif (now - self._renewed).total_seconds() >= self.RENEW_S:
            # Samma värden igen startar om tidsgränsen. En skrivning i timmen.
            await self._call("timeout_renew", "number", "set_value",
                             {"entity_id": self.ent("timeout"), "value": self.TIMEOUT_S})
            self._renewed = now

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000)
        await self._sel("ac_policy", "Always Allowed")
        await self._power("charge_limit", watts)
        await self._remote("Charge from Solar Power and Grid", force=False)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._remote("Charge from Solar Power", force=self._in_charge)        # laddar av sol, urladdar inte
        self._in_charge = False

    async def feed_in(self, soc_pct: int) -> None:
        await self._remote("Solar Power Only (Off)", force=self._in_charge)        # batteriet står still, solen säljs
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._sel("control", "Maximize Self Consumption", force=force)
        self._in_charge, self._renewed = False, None


# ------------------------------------------------------------------------------------------------------------------
class GoodWeDriver(EntityDriver):
    """GoodWe via Home Assistants inbyggda integration goodwe. Laddning med läget eco_charge (hela effekten:
    integrationen kan inte sätta laddeffekten), håll med urladdningsdjupet (DoD = 100 - nivå), normalläge general."""
    brand, integration = "GoodWe", "goodwe"
    power_control = False
    REQUIRED = {"mode": ("select", ("inverter_operation_mode", "operation_mode"))}
    REQUIRED_OPTIONS = {"mode": ("general", "eco_charge")}
    OPTIONAL = {"dod": ("number", ("depth_of_discharge_on_grid", "battery_discharge_depth"))}

    @property
    def can_hold(self) -> bool:                # type: ignore[override]
        return self.has("dod")

    async def grid_charge(self, power_kw: float) -> None:
        await self._sel("mode", "eco_charge")
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        force = self._in_charge
        await self._sel("mode", "general", force=force)
        if self.has("dod"):
            await self._num("dod", 100 - self._floor(soc_pct), tolerance=1.0, force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._sel("mode", "general", force=force)
        if self.has("dod"):
            await self._num("dod", 100 - self.min_soc_pct, tolerance=0.5, force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class SolaxRemoteDriver(EntityDriver):
    """SolaX Gen4/Gen5/Gen6 via solax_modbus (wills106), fjärrstyrningen (VPP, läge 1). Värdena sätts lokalt och
    skickas till växelriktaren med knappen "Remotecontrol Trigger", med en varaktighet: slutar den att förnyas går
    växelriktaren tillbaka av sig själv. Fjärrstyrningens register är gjorda för att skrivas ofta."""
    brand, integration = "SolaX", "solax_modbus"
    REQUIRED = {"control": ("select", ("remotecontrol_power_control",)),
                "power": ("number", ("remotecontrol_active_power",)),
                "autorepeat": ("number", ("remotecontrol_autorepeat_duration",)),
                "trigger": ("button", ("remotecontrol_trigger",))}
    REQUIRED_OPTIONS = {"control": ("Disabled", "Enabled Battery Control", "Enabled No Discharge", "Enabled Feedin Priority")}
    AUTOREPEAT_S = 1800
    POWER_ROLE = "power"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._sent: tuple[str, float] | None = None

    async def _send(self, option: str, watts: float, force: bool) -> None:
        await self._sel("control", option, force=True)                 # lokala värden: når inte växelriktaren
        await self._num("power", watts, tolerance=0, force=True)
        await self._num("autorepeat", self.AUTOREPEAT_S, tolerance=1, force=True)
        if (self._sent is not None and self._sent[0] == option and 0 <= watts - self._sent[1] < 100
                and not force):
            return                                                     # integrationen upprepar själv; en sänkning skickas alltid
        await self._call("trigger", "button", "press", {"entity_id": self.ent("trigger")})
        self._sent = (option, watts)

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000)
        watts = await self._checked_watts("power", watts)
        await self._send("Enabled Battery Control", watts, force=False)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._send("Enabled No Discharge", 0, force=self._in_charge)
        self._in_charge = False

    async def feed_in(self, soc_pct: int) -> None:
        await self._send("Enabled Feedin Priority", 0, force=self._in_charge)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._send("Disabled", 0, force=force or self._sent is None or self._sent[0] != "Disabled")
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class DeyeSolarmanDriver(EntityDriver):
    """Deye och Sunsynk (hybrid) via ha-solarman (davidrapan). Styr med Time of Use: AXOS ändrar bara det
    program som gäller just nu (programmens tider sätter du själv i appen eller Home Assistant). Laddning: programmets
    nivå 100 %, Charging = Grid och effekten i W. Håll: programmets nivå = nuvarande nivå, utan nätladdning (batteriet
    laddas inte ur under programmets nivå). Normalläge: lägsta nivån, utan nätladdning. Två skrivningar per ändring,
    och när ett nytt program börjar skrivs det en gång."""
    brand, integration = "Deye/Sunsynk", "solarman"
    REQUIRED = {"tou": ("select", ("time_of_use",))}
    PROGRAMS = 6

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for n in range(1, self.PROGRAMS + 1):
            self.OPTIONAL = {**self.OPTIONAL,
                             f"time{n}": ("time", (f"program_{n}_time",)),
                             f"soc{n}": ("number", (f"program_{n}_soc",)),
                             f"power{n}": ("number", (f"program_{n}_power",)),
                             f"charging{n}": ("select", (f"program_{n}_charging",))}

    def missing(self) -> list[str]:
        out = super().missing()
        for n in range(1, self.PROGRAMS + 1):
            lacking = [r for r in ("time", "soc", "power", "charging") if not self.has(f"{r}{n}")]
            if lacking:
                out.append(f"program {n} saknar {', '.join(lacking)}")
        return out

    @property
    def min_power_kw(self) -> float:
        try:
            st = self._state(self.ent(f"power{self._active()}"))
            return max(0.0, float(st.attributes.get("min", 0) or 0)) / 1000
        except (DriverError, TypeError, ValueError):
            return 0.0

    def _active(self) -> int:
        """Det program som gäller nu: det senaste vars starttid passerats (det sista gäller över midnatt)."""
        now = dt_util.as_local(dt_util.utcnow())
        minutes_now = now.hour * 60 + now.minute
        starts = []
        for n in range(1, self.PROGRAMS + 1):
            if not self.has(f"time{n}"):
                continue
            raw = str(self._state(self.ent(f"time{n}")).state)
            try:
                hh, mm = raw.split(":")[:2]
                starts.append((int(hh) * 60 + int(mm), n))
            except ValueError:
                continue
        if not starts:
            raise DriverError("Deye: programmens tider syns inte")
        starts.sort()
        current = starts[-1][1]
        for start, n in starts:
            if start <= minutes_now:
                current = n
        return current

    async def _program(self, soc: float, charging: str, watts: float | None, force: bool) -> None:
        if self._state(self.ent("tou")).state == "Disabled":
            raise DriverError("Deye: Time of Use är avstängt. Slå på det (t.ex. Week) så att AXOS kan styra.")
        n = self._active()
        if watts is not None and self.has(f"power{n}"):
            await self._power(f"power{n}", watts)
        await self._sel(f"charging{n}", charging, force=force)
        await self._num(f"soc{n}", soc, tolerance=1.0, force=force)

    async def _touched(self) -> list[int]:
        return list(await self._recall("deye_touched") or [])

    async def _mark(self, n: int) -> None:
        data = await self._bload()
        touched = set(data.get("deye_touched") or [])
        if n not in touched:
            data["deye_touched"] = sorted(touched | {n})
            # Programmets egna värden innan AXOS rör det, så att de kan ställas tillbaka vid släppet.
            orig = dict(data.get("deye_orig") or {})
            try:
                soc = float(self._state(self.ent(f"soc{n}")).state)
                charging = str(self._state(self.ent(f"charging{n}")).state)
                if soc == soc and 0 <= soc <= 100 and charging not in ("unknown", "unavailable", "Grid"):
                    orig[str(n)] = {"soc": soc, "charging": charging}
            except (DriverError, TypeError, ValueError):
                pass
            data["deye_orig"] = orig
            await self._store.async_save(data)

    async def _reset_others(self, keep: int | None, force: bool) -> None:
        """Program som AXOS ändrat tidigare (ett annat program gällde då) ställs tillbaka. Annars skulle en
        nätladdning till 100 % ligga kvar i ett program som upprepas varje dag."""
        data = await self._bload()
        touched = set(data.get("deye_touched") or [])
        orig = dict(data.get("deye_orig") or {})
        for n in sorted(touched):
            if n == keep:
                continue
            await self._restore_program(n, orig.get(str(n)))
            # Glöms först när programmet syns tillbakaställt (en skrivning som ignorerades försöks igen).
            if self._state(self.ent(f"charging{n}")).state != "Grid":
                touched.discard(n)
                orig.pop(str(n), None)
        data["deye_touched"] = sorted(touched)
        data["deye_orig"] = orig
        await self._store.async_save(data)

    async def _restore_program(self, n: int, orig: dict | None) -> None:
        charging = (orig or {}).get("charging") or "Disabled"
        soc = (orig or {}).get("soc")
        await self._sel(f"charging{n}", charging, force=True)
        await self._num(f"soc{n}", soc if soc is not None else self.min_soc_pct, tolerance=1.0, force=True)

    async def release(self) -> None:
        """Släpp: alla program AXOS rört ställs tillbaka till sina egna värden (även det som gäller nu)."""
        await self._reset_others(None, force=True)
        self._in_charge = False

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000)
        n = self._active()
        await self._mark(n)
        await self._reset_others(n, force=False)
        await self._program(100, "Grid", watts, force=False)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        n = self._active()
        await self._mark(n)
        await self._reset_others(n, force=True)
        await self._program(self._floor(soc_pct), "Disabled", None, force=self._in_charge)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._reset_others(None, force=True)
        await self._program(self.min_soc_pct, "Disabled", None, force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class VictronEssDriver(EntityDriver):
    """Victron ESS via hass-victron (sfstar, Modbus mot GX-enheten). Laddning: ESS-läget KEEP_CHARGED (laddar med
    den effekt systemet tillåter; laddeffekten styrs inte). Håll: SELF_CONSUMPTION och största urladdningseffekt 0 W.
    Normalläge: SELF_CONSUMPTION och den ursprungliga urladdningseffekten."""
    brand, integration = "Victron", "victron"
    power_control = False
    REQUIRED = {"mode": ("select", ("settings_ess_mode",)),
                "discharge": ("number", ("settings_ess_maxdischargepower",))}
    REQUIRED_OPTIONS = {"mode": ("SELF_CONSUMPTION", "KEEP_CHARGED")}

    async def _keep_original(self) -> None:
        """Spara kundens egen urladdningsgräns en gång, innan AXOS ändrar något: även 0 W (kunden kan själv ha
        stängt av urladdningen) och -1 (obegränsat). Har AXOS redan skrivit 0 utan att originalet syntes sparas
        inget, så att AXOS aldrig tar sitt eget 0 för kundens."""
        if await self._recall("victron_done"):
            return
        current = self._number_state("discharge")
        if current is not None and current == current:
            await self._remember("victron_discharge", current)
            await self._remember("victron_done", True)
        elif self._changed_any:
            await self._remember("victron_done", True)

    async def _original(self) -> float:
        value = await self._recall("victron_discharge")
        if value is None:
            st = self._state(self.ent("discharge"))
            value = float(st.attributes.get("max", 10000))
        return float(value)

    async def grid_charge(self, power_kw: float) -> None:
        await self._keep_original()
        await self._sel("mode", "KEEP_CHARGED")
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._keep_original()
        await self._sel("mode", "SELF_CONSUMPTION", force=self._in_charge)
        await self._num("discharge", 0, tolerance=0, force=True)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._keep_original()
        await self._sel("mode", "SELF_CONSUMPTION", force=force)
        await self._num("discharge", await self._original(), tolerance=0, force=force)
        self._in_charge = False



# ------------------------------------------------------------------------------------------------------------------
class EnphaseDriver(EntityDriver):
    """Enphase IQ Battery via Home Assistants inbyggda integration enphase_envoy (kräver IQ System Controller).
    Laddning: "Charge from grid" på och reservnivån 100 % (batteriet laddas från nätet upp mot reserven; effekten
    styrs inte). Håll: reservnivån = nuvarande nivå. Normalläge: reservnivån = lägsta nivån, utan nätladdning.
    Observera: Enlightens moln kan skriva över lokala ändringar på viss firmware."""
    brand, integration = "Enphase", "enphase_envoy"
    power_control = False
    REQUIRED = {"reserve": ("number", ("reserve_battery_level",)),
                "grid": ("switch", ("charge_from_grid",))}

    async def _remember_grid(self) -> None:
        """Spara brukarens egna inställningar en gång, innan AXOS ändrar dem. Syns de inte just då, och AXOS redan
        hunnit ändra något, sparas inget: hellre lägsta nivån och nätladdning av än ett värde AXOS själv satt."""
        if await self._recall("orig_done"):
            return
        grid = self.hass.states.get(self.ent("grid"))
        reserve = self._number_state("reserve")
        if grid is not None and grid.state in ("on", "off") and reserve is not None and reserve == reserve:
            await self._remember("grid_orig", grid.state)
            await self._remember("reserve_orig", reserve)
            await self._remember("orig_done", True)
        elif self._changed_any:
            await self._remember("orig_done", True)

    async def release(self) -> None:
        await self._remember_grid()
        grid = await self._recall("grid_orig") or "off"
        reserve = await self._recall("reserve_orig")
        await self._num("reserve", reserve if reserve is not None else self.min_soc_pct, tolerance=1, force=True)
        await self._sw("grid", grid == "on", force=True)
        if hasattr(self, "_sel") and "mode" in self.REQUIRED:
            await self._sel("mode", "self_consumption", force=True)
        self._in_charge = False             # originalen sparas kvar: de är brukarens egna inställningar

    async def grid_charge(self, power_kw: float) -> None:
        await self._remember_grid()
        await self._sw("grid", True)
        await self._num("reserve", 100, tolerance=1)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._remember_grid()                    # originalet sparas innan AXOS ändrar något
        force = self._in_charge
        await self._num("reserve", self._floor(soc_pct), tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._remember_grid()
        await self._num("reserve", self.min_soc_pct, tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class TeslaPowerwallDriver(EnphaseDriver):
    """Tesla Powerwall via Home Assistants inbyggda integration teslemetry (molnet). Laddning: "Allow charging from
    grid" på och reserven 100 %. Håll: reserven = nuvarande nivå. Normalläge: reserven = lägsta nivån och läget
    self_consumption. Effekten styrs inte, och kommandon går via Teslas moln."""
    brand, integration = "Tesla Powerwall", "teslemetry"
    power_control = False
    REQUIRED = {"reserve": ("number", ("backup_reserve",)),
                "grid": ("switch", ("allow_charging_from_grid",)),
                "mode": ("select", ("operation_mode",))}
    REQUIRED_OPTIONS = {"mode": ("self_consumption",)}

    async def grid_charge(self, power_kw: float) -> None:
        await self._remember_grid()
        await self._sw("grid", True)
        await self._sel("mode", "self_consumption")
        await self._num("reserve", 100, tolerance=1)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._remember_grid()                    # originalet sparas innan AXOS ändrar något
        force = self._in_charge
        await self._num("reserve", self._floor(soc_pct), tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        await self._sel("mode", "self_consumption", force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._remember_grid()
        await self._num("reserve", self.min_soc_pct, tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        await self._sel("mode", "self_consumption", force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class SonnenDriver(EntityDriver):
    """sonnenBatterie via ha_sonnenbatterie (weltmeyer). Laddning: läget manual och tjänsten charge_battery med
    effekten i W. Håll: manual och 0 W (batteriet står still). Normalläge: automatic. Börvärdena i manuellt läge
    ligger i batteriets minne för stunden, inte i det beständiga."""
    brand, integration = "sonnen", "sonnenbatterie"

    RESEND_S = 600                          # tjänsterna går inte att läsa tillbaka: skicka laddningen igen var 10:e minut

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._last: tuple[str, int] | None = None
        self._sent_at: datetime | None = None

    def missing(self) -> list[str]:
        try:
            self._device_id()
            return []
        except DriverError as err:
            return [str(err)]

    def _device_id(self) -> str:
        found = sorted(device.id for device in dr.async_get(self.hass).devices.values()
                       if any(domain == "sonnenbatterie" for domain, _ in device.identifiers))
        if self._wanted_device:
            if self._wanted_device in found:
                return self._wanted_device
            raise DriverError("sonnen: den valda sonnenBatterie finns inte längre. Välj den igen under Konfigurera → "
                              "Växelriktaren")
        if len(found) > 1:
            raise DriverError(f"sonnen: {len(found)} sonnenBatterie hittades. Välj vilken AXOS ska styra under "
                              "Konfigurera → Växelriktaren")
        if found:
            return found[0]
        raise DriverError("sonnen: hittar ingen sonnenBatterie i Home Assistant")

    async def _set(self, mode: str, watts: int, force: bool) -> None:
        now = dt_util.utcnow()
        stale = self._sent_at is None or (now - self._sent_at).total_seconds() >= self.RESEND_S
        if self._last is not None and self._last == (mode, watts) and not force and not (watts > 0 and stale):
            return
        dev = self._device_id()
        if self._last is None or self._last[0] != mode or force:
            await self._call("mode", "sonnenbatterie", "set_operating_mode", {"device_id": dev, "mode": mode})
        if mode == "manual":
            await self._call("charge", "sonnenbatterie", "charge_battery", {"device_id": dev, "power": str(watts)})
        self._last, self._sent_at = (mode, watts), now

    async def grid_charge(self, power_kw: float) -> None:
        watts = int(math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 10) * 100)    # nedåt till hela 100 W
        await self._set("manual", watts, force=False)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._set("manual", 0, force=self._in_charge)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._set("automatic", 0, force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class GivEnergyDriver(EntityDriver):
    """GivEnergy via GivTCP (britkat1980, MQTT). Laddning: Force Charge i 60 minuter åt gången (förnyas när den
    slutat) med laddeffekten i W. Håll: Battery pause mode = PauseDischarge. Normalläge: pausen av och en pågående
    Force Charge avbruten."""
    brand, integration = "GivEnergy", "givtcp"
    PLATFORMS = ("mqtt",)                   # GivTCP skapar entiteterna via MQTT
    REQUIRED_OPTIONS = {"force": ("60", "Cancel"), "pause": ("Disabled", "PauseDischarge")}
    POWER_ROLE = "rate"
    REQUIRED = {"force": ("select", ("force_charge",)),
                "pause": ("select", ("battery_pause_mode",)),
                "rate": ("number", ("battery_charge_rate",))}

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000)
        await self._power("rate", watts)
        await self._sel("pause", "Disabled")
        if self._state(self.ent("force")).state not in ("Running",):
            await self._call("force", "select", "select_option", {"entity_id": self.ent("force"), "option": "60"})
        self._in_charge = True

    async def _cancel(self) -> None:
        if self._state(self.ent("force")).state == "Running" or self._in_charge:
            await self._call("force_cancel", "select", "select_option",
                             {"entity_id": self.ent("force"), "option": "Cancel"})

    async def hold(self, soc_pct: int) -> None:
        await self._cancel()
        await self._sel("pause", "PauseDischarge", force=True)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._cancel()
        await self._sel("pause", "Disabled", force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
# Märke -> drivrutin. Nyckeln sparas i inställningarna.
BRANDS: dict[str, type[EntityDriver]] = {
    "huawei_solar": HuaweiSolarDriver,
    "sungrow": SungrowDriver,
    "solaredge": SolarEdgeDriver,
    "goodwe": GoodWeDriver,
    "solax": SolaxRemoteDriver,
    "deye_solarman": DeyeSolarmanDriver,
    "victron": VictronEssDriver,
    "enphase": EnphaseDriver,
    "tesla_powerwall": TeslaPowerwallDriver,
    "sonnen": SonnenDriver,
    "givenergy": GivEnergyDriver,
}


def make_brand_driver(key: str, hass: HomeAssistant, entry_id: str, **kwargs: Any) -> EntityDriver:
    return BRANDS[key](hass, entry_id, **kwargs)
