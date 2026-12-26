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


class EntityDriver(FoxessModbusDriver):
    """Gemensam grund: hittar entiteter på slutet av id:t och skriver dem med skrivskydd och kontroll."""

    brand = ""
    integration = ""                       # Home Assistant-integrationen som skapar entiteterna
    capabilities: frozenset[str] = frozenset()
    power_control = True                   # kan laddeffekten styras?
    can_hold = True
    # roll -> (domän, slut på entitets-id). Krävs för att styrningen ska få slås på.
    REQUIRED: dict[str, tuple[str, tuple[str, ...]]] = {}
    OPTIONAL: dict[str, tuple[str, tuple[str, ...]]] = {}

    def __init__(self, hass: HomeAssistant, entry_id: str, *, min_soc_pct: float, max_soc_pct: float,
                 max_power_kw: float, guard: WriteGuard | None = None) -> None:
        super().__init__(hass, entry_id, min_soc_pct=min_soc_pct, max_soc_pct=max_soc_pct,
                         max_power_kw=max_power_kw, guard=guard)
        self._ids: dict[str, str] = {}
        self._in_charge = False             # senaste lyckade kommandot var laddning från nätet

    # --- hitta entiteter ---------------------------------------------------------------------------------------
    def _find(self, role: str) -> str | None:
        if role in self._ids and self.hass.states.get(self._ids[role]) is not None:
            return self._ids[role]
        spec = self.REQUIRED.get(role) or self.OPTIONAL.get(role)
        if not spec:
            return None
        domain, endings = spec
        ids = sorted(s.entity_id for s in self.hass.states.async_all(domain))
        for ending in endings:
            for entity_id in ids:
                obj = entity_id.split(".", 1)[1]
                if obj == ending or obj.endswith("_" + ending):
                    self._ids[role] = entity_id
                    return entity_id
        return None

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
        for role, (domain, endings) in self.REQUIRED.items():
            entity_id = self._find(role)
            st = self.hass.states.get(entity_id) if entity_id else None
            bad = ("unavailable",) if domain == "button" else ("unknown", "unavailable")   # en knapp är "unknown" tills den tryckts
            if st is None or st.state in bad:
                out.append(entity_id or f"{domain}.…_{endings[0]}")
        return out

    # --- skriva ------------------------------------------------------------------------------------------------
    async def _sel(self, role: str, option: str, force: bool = False) -> bool:
        entity_id = self.ent(role)
        st = self._state(entity_id)
        options = st.attributes.get("options") or []
        if options and option not in options:
            raise DriverError(f"{entity_id}: läget '{option}' finns inte (har: {options})")
        return await self._write(role, "select", "select_option", {"entity_id": entity_id, "option": option},
                                 st.state, option, force=force)

    async def _num(self, role: str, value: float, tolerance: float = 0.0, force: bool = False) -> bool:
        return await self._set_number(role, self.ent(role), value, tolerance=tolerance, force=force)

    async def _sw(self, role: str, on: bool, force: bool = False) -> bool:
        entity_id = self.ent(role)
        st = self._state(entity_id)
        return await self._write(role, "switch", "turn_on" if on else "turn_off", {"entity_id": entity_id},
                                 st.state, "on" if on else "off", force=force)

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
            if abs(last_w - watts) < 100 and (now - since).total_seconds() < self.RENEW_S:
                return                          # pågår redan med samma effekt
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
    """Sungrow SH-serien via integrationen sungrow_modbus (mkaiser). EMS-läge "forced" med kommandot charge och
    en effekt i W för laddning, "forced" + stop för att hålla, "self_consumption" för normalläge."""
    brand, integration = "Sungrow", "sungrow_modbus"
    REQUIRED = {"ems": ("select", ("ems_mode",)),
                "cmd": ("select", ("battery_forced_charge_discharge",)),
                "power": ("number", ("battery_forced_charge_discharge_power",))}

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 10) * 100      # nedåt till hela 100 W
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
    AUTOREPEAT_S = 1800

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
        if not any(self.has(f"soc{n}") for n in range(1, self.PROGRAMS + 1)):
            out.append("number.…_program_1_soc")
        return out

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

    async def grid_charge(self, power_kw: float) -> None:
        watts = math.floor(min(max(power_kw, 0.0), self.max_power_kw) * 1000)
        await self._program(100, "Grid", watts, force=False)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        await self._program(self._floor(soc_pct), "Disabled", None, force=self._in_charge)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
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

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._orig: float | None = None

    def _remember(self) -> None:
        if self._orig is None:
            current = self._number_state("discharge")
            if current is not None and current > 0:
                self._orig = current

    async def grid_charge(self, power_kw: float) -> None:
        self._remember()
        await self._sel("mode", "KEEP_CHARGED")
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        self._remember()
        await self._sel("mode", "SELF_CONSUMPTION", force=self._in_charge)
        await self._num("discharge", 0, tolerance=50, force=True)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        self._remember()
        await self._sel("mode", "SELF_CONSUMPTION", force=force)
        if self._orig is not None:
            await self._num("discharge", self._orig, tolerance=50, force=force)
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

    async def grid_charge(self, power_kw: float) -> None:
        await self._sw("grid", True)
        await self._num("reserve", 100, tolerance=1)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        force = self._in_charge
        await self._num("reserve", self._floor(soc_pct), tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._num("reserve", self.min_soc_pct, tolerance=1, force=force)
        await self._sw("grid", False, force=force)
        self._in_charge = False


# ------------------------------------------------------------------------------------------------------------------
class TeslaPowerwallDriver(EntityDriver):
    """Tesla Powerwall via Home Assistants inbyggda integration teslemetry (molnet). Laddning: "Allow charging from
    grid" på och reserven 100 %. Håll: reserven = nuvarande nivå. Normalläge: reserven = lägsta nivån och läget
    self_consumption. Effekten styrs inte, och kommandon går via Teslas moln."""
    brand, integration = "Tesla Powerwall", "teslemetry"
    power_control = False
    REQUIRED = {"reserve": ("number", ("backup_reserve",)),
                "grid": ("switch", ("allow_charging_from_grid",)),
                "mode": ("select", ("operation_mode",))}

    async def grid_charge(self, power_kw: float) -> None:
        await self._sw("grid", True)
        await self._sel("mode", "self_consumption")
        await self._num("reserve", 100, tolerance=1)
        self._in_charge = True

    async def hold(self, soc_pct: int) -> None:
        force = self._in_charge
        await self._num("reserve", self._floor(soc_pct), tolerance=1, force=force)
        await self._sel("mode", "self_consumption", force=force)
        self._in_charge = False

    async def _normal(self, force: bool) -> None:
        await self._num("reserve", self.min_soc_pct, tolerance=1, force=force)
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
        except DriverError:
            return ["sonnenbatterie (ingen enhet)"]

    def _device_id(self) -> str:
        for device in dr.async_get(self.hass).devices.values():
            if any(domain == "sonnenbatterie" for domain, _ in device.identifiers):
                return device.id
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
