"""Låtsasenheter för varje märke: entiteterna heter och beter sig som i respektive Home Assistant-integration.

Varje låtsasenhet registrerar riktiga tjänster i Home Assistant (select, number, switch, button och märkets egna)
som ändrar tillståndet som integrationen skulle göra. ignore = tar emot men ändrar inget (tyst fel), fail = kastar.
mode() svarar på vad växelriktaren faktiskt gör: "charge", "hold", "normal" eller "feedin", och power() med vilken
effekt (W) den laddar, eller None om effekten inte går att styra.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

MIN_SOC = 10


@dataclass
class Fake:
    hass: HomeAssistant
    key: str
    ignore: bool = False
    fail: bool = False
    calls: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def st(self, entity_id: str) -> str:
        return self.hass.states.get(entity_id).state

    def num(self, entity_id: str) -> float:
        try:
            return float(self.st(entity_id))
        except ValueError:
            return float("nan")                # otillgänglig just nu

    def set(self, entity_id: str, value: Any) -> None:
        old = self.hass.states.get(entity_id)
        self.hass.states.async_set(entity_id, str(value), dict(old.attributes) if old else {})

    def writes(self) -> int:
        return len(self.calls)

    # --- vad växelriktaren gör ---
    def mode(self) -> str:
        return MODES[self.key](self)

    def power(self) -> float | None:
        fn = POWERS.get(self.key)
        return fn(self) if fn else None


def _register(fake: Fake) -> None:
    hass = fake.hass

    def guard(call: ServiceCall) -> bool:
        fake.calls.append((call.domain, call.service, dict(call.data)))
        if fake.fail:
            raise OSError("växelriktaren svarar inte")
        return not fake.ignore

    async def select_option(call: ServiceCall) -> None:
        if guard(call):
            entity_id, option = call.data["entity_id"], call.data["option"]
            if fake.key == "givenergy" and entity_id.endswith("force_charge"):
                option = "Normal" if option == "Cancel" else ("Running" if option.isdigit() else option)
            fake.set(entity_id, option)

    async def set_value(call: ServiceCall) -> None:
        if guard(call):
            fake.set(call.data["entity_id"], float(call.data["value"]))

    async def turn_on(call: ServiceCall) -> None:
        if guard(call):
            fake.set(call.data["entity_id"], "on")

    async def turn_off(call: ServiceCall) -> None:
        if guard(call):
            fake.set(call.data["entity_id"], "off")

    async def press(call: ServiceCall) -> None:
        if guard(call) and fake.key == "solax":
            fake.extra["applied"] = (fake.st("select.solax_remotecontrol_power_control"),
                                     fake.num("number.solax_remotecontrol_active_power"))

    for domain, service, fn in (("select", "select_option", select_option), ("number", "set_value", set_value),
                                ("switch", "turn_on", turn_on), ("switch", "turn_off", turn_off),
                                ("button", "press", press)):
        hass.services.async_register(domain, service, fn)

    if fake.key == "huawei_solar":
        async def forcible(call: ServiceCall) -> None:
            if guard(call):
                fake.extra["force"] = (int(call.data["power"]), int(call.data["duration"]))

        async def stop(call: ServiceCall) -> None:
            if guard(call):
                fake.extra["force"] = None
        hass.services.async_register("huawei_solar", "forcible_charge", forcible)
        hass.services.async_register("huawei_solar", "stop_forcible_charge", stop)
    if fake.key == "sonnen":
        async def opmode(call: ServiceCall) -> None:
            if guard(call):
                fake.extra["mode"] = call.data["mode"]

        async def charge(call: ServiceCall) -> None:
            if guard(call):
                fake.extra["power"] = int(call.data["power"])
        hass.services.async_register("sonnenbatterie", "set_operating_mode", opmode)
        hass.services.async_register("sonnenbatterie", "charge_battery", charge)


def _device(hass: HomeAssistant, domain: str) -> str:
    entry = MockConfigEntry(domain=domain)
    entry.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(domain, "x")}).id


def setup(hass: HomeAssistant, key: str) -> Fake:
    s = hass.states.async_set
    fake = Fake(hass, key)
    if key == "huawei_solar":
        device = _device(hass, "huawei_solar")
        er.async_get(hass).async_get_or_create("number", "huawei_solar", "dp", device_id=device,
                                               suggested_object_id="batteries_maximum_discharging_power")
        s("number.batteries_maximum_discharging_power", "5000", {"min": 0, "max": 5000, "unit_of_measurement": "W"})
        fake.extra["force"] = None
    elif key == "sungrow":
        s("select.sungrow_ems_mode", "self_consumption", {"options": ["self_consumption", "forced", "external_ems", "vpp"]})
        s("select.sungrow_battery_forced_charge_discharge", "stop", {"options": ["stop", "charge", "discharge"]})
        s("number.sungrow_battery_forced_charge_discharge_power", "0", {"min": 0, "max": 10000, "step": 100})
    elif key == "solaredge":
        s("select.solaredge_i1_storage_control_mode", "Maximize Self Consumption",
          {"options": ["Disabled", "Maximize Self Consumption", "Time of Use", "Backup Only", "Remote Control"]})
        modes = ["Solar Power Only (Off)", "Charge from Clipped Solar Power", "Charge from Solar Power",
                 "Charge from Solar Power and Grid", "Discharge to Maximize Export", "Discharge to Minimize Import",
                 "Maximize Self Consumption"]
        s("select.solaredge_i1_storage_command_mode", "Maximize Self Consumption", {"options": modes})
        s("select.solaredge_i1_storage_default_mode", "Solar Power Only (Off)", {"options": modes})
        s("select.solaredge_i1_ac_charge_policy", "Disabled",
          {"options": ["Disabled", "Always Allowed", "Fixed Energy Limit", "Percent of Production"]})
        s("number.solaredge_i1_storage_charge_limit", "5000", {"min": 0, "max": 5000})
        s("number.solaredge_i1_storage_command_timeout", "3600", {"min": 0, "max": 86400})
    elif key == "goodwe":
        s("select.goodwe_inverter_operation_mode", "general",
          {"options": ["general", "off_grid", "backup", "eco", "peak_shaving", "eco_charge", "eco_discharge"]})
        s("number.goodwe_depth_of_discharge_on_grid", "90", {"min": 0, "max": 99})
    elif key == "solax":
        s("select.solax_remotecontrol_power_control", "Disabled",
          {"options": ["Disabled", "Enabled Power Control", "Enabled Grid Control", "Enabled Battery Control",
                       "Enabled Self Use", "Enabled Feedin Priority", "Enabled No Discharge"]})
        s("number.solax_remotecontrol_active_power", "0", {"min": -30000, "max": 30000})
        s("number.solax_remotecontrol_autorepeat_duration", "0", {"min": 0, "max": 172800})
        s("button.solax_remotecontrol_trigger", "unknown")
        fake.extra["applied"] = ("Disabled", 0.0)
    elif key == "deye_solarman":
        s("select.deye_time_of_use", "Week", {"options": ["Disabled", "Weekdays", "Weekend", "Week"]})
        for n, t in enumerate(("00:00:00", "04:00:00", "08:00:00", "12:00:00", "16:00:00", "20:00:00"), 1):
            s(f"time.deye_program_{n}_time", t)
            s(f"number.deye_program_{n}_soc", "10", {"min": 0, "max": 100})
            s(f"number.deye_program_{n}_power", "5000", {"min": 0, "max": 12000})
            s(f"select.deye_program_{n}_charging", "Disabled", {"options": ["Disabled", "Grid", "Generator", "Both"]})
    elif key == "victron":
        s("select.victron_settings_ess_mode", "SELF_CONSUMPTION",
          {"options": ["SELF_CONSUMPTION_WITH_BATTERY_LIFE", "SELF_CONSUMPTION", "KEEP_CHARGED", "EXTERNAL_CONTROL"]})
        s("number.victron_settings_ess_maxdischargepower", "5000", {"min": 0, "max": 10000})
    elif key == "enphase":
        s("number.enpower_123_reserve_battery_level", "10", {"min": 0, "max": 100})
        s("switch.enpower_123_charge_from_grid", "off")
    elif key == "tesla_powerwall":
        s("number.my_home_backup_reserve", "10", {"min": 0, "max": 100})
        s("switch.my_home_allow_charging_from_grid", "off")
        s("select.my_home_operation_mode", "self_consumption", {"options": ["autonomous", "backup", "self_consumption"]})
    elif key == "sonnen":
        _device(hass, "sonnenbatterie")
        fake.extra.update(mode="automatic", power=0)
    elif key == "givenergy":
        s("select.givtcp_sa123_force_charge", "Normal", {"options": ["Normal", "Running", "Cancel", "15", "30", "60"]})
        s("select.givtcp_sa123_battery_pause_mode", "Disabled",
          {"options": ["Disabled", "PauseCharge", "PauseDischarge", "PauseBoth"]})
        s("number.givtcp_sa123_battery_charge_rate", "2600", {"min": 0, "max": 5000})
    _register(fake)
    return fake


def _deye_active(f: Fake) -> int:
    now = dt_util.as_local(dt_util.utcnow())
    m = now.hour * 60 + now.minute
    starts = sorted((int(f.st(f"time.deye_program_{n}_time")[:2]) * 60 + int(f.st(f"time.deye_program_{n}_time")[3:5]), n)
                    for n in range(1, 7))
    cur = starts[-1][1]
    for start, n in starts:
        if start <= m:
            cur = n
    return cur


def _deye(f: Fake) -> str:
    n = _deye_active(f)
    if f.st(f"select.deye_program_{n}_charging") == "Grid" and f.num(f"number.deye_program_{n}_soc") >= 99:
        return "charge"
    return "hold" if f.num(f"number.deye_program_{n}_soc") > MIN_SOC + 1 else "normal"


MODES = {
    "huawei_solar": lambda f: "charge" if f.extra["force"] else (
        "hold" if f.num("number.batteries_maximum_discharging_power") == 0 else "normal"),
    "sungrow": lambda f: "normal" if f.st("select.sungrow_ems_mode") == "self_consumption" else (
        "charge" if f.st("select.sungrow_battery_forced_charge_discharge") == "charge" else "hold"),
    "solaredge": lambda f: "normal" if f.st("select.solaredge_i1_storage_control_mode") != "Remote Control" else {
        "Charge from Solar Power and Grid": "charge", "Charge from Solar Power": "hold",
        "Solar Power Only (Off)": "feedin"}.get(f.st("select.solaredge_i1_storage_command_mode"), "other"),
    "goodwe": lambda f: "charge" if f.st("select.goodwe_inverter_operation_mode") == "eco_charge" else (
        "hold" if f.num("number.goodwe_depth_of_discharge_on_grid") < 100 - MIN_SOC - 1 else "normal"),
    "solax": lambda f: {"Enabled Battery Control": "charge", "Enabled No Discharge": "hold",
                        "Enabled Feedin Priority": "feedin", "Disabled": "normal"}[f.extra["applied"][0]],
    "deye_solarman": _deye,
    "victron": lambda f: "charge" if f.st("select.victron_settings_ess_mode") == "KEEP_CHARGED" else (
        "hold" if f.num("number.victron_settings_ess_maxdischargepower") == 0 else "normal"),
    "enphase": lambda f: "charge" if f.st("switch.enpower_123_charge_from_grid") == "on" and f.num(
        "number.enpower_123_reserve_battery_level") >= 99 else (
        "hold" if f.num("number.enpower_123_reserve_battery_level") > MIN_SOC + 1 else "normal"),
    "tesla_powerwall": lambda f: "charge" if f.st("switch.my_home_allow_charging_from_grid") == "on" and f.num(
        "number.my_home_backup_reserve") >= 99 else (
        "hold" if f.num("number.my_home_backup_reserve") > MIN_SOC + 1 else "normal"),
    "sonnen": lambda f: "normal" if f.extra["mode"] == "automatic" else ("charge" if f.extra["power"] > 0 else "hold"),
    "givenergy": lambda f: "charge" if f.st("select.givtcp_sa123_force_charge") == "Running" else (
        "hold" if f.st("select.givtcp_sa123_battery_pause_mode") == "PauseDischarge" else "normal"),
}

POWERS = {
    "huawei_solar": lambda f: f.extra["force"][0] if f.extra["force"] else 0,
    "sungrow": lambda f: f.num("number.sungrow_battery_forced_charge_discharge_power"),
    "solaredge": lambda f: f.num("number.solaredge_i1_storage_charge_limit"),
    "solax": lambda f: f.extra["applied"][1],
    "deye_solarman": lambda f: f.num(f"number.deye_program_{_deye_active(f)}_power"),
    "sonnen": lambda f: f.extra["power"],
    "givenergy": lambda f: f.num("number.givtcp_sa123_battery_charge_rate"),
}

# Det som går att göra unavailable för att låtsas att integrationen tappat kontakten
MAIN_ENTITY = {
    "huawei_solar": "number.batteries_maximum_discharging_power", "sungrow": "select.sungrow_ems_mode",
    "solaredge": "select.solaredge_i1_storage_control_mode", "goodwe": "select.goodwe_inverter_operation_mode",
    "solax": "select.solax_remotecontrol_power_control", "deye_solarman": "select.deye_time_of_use",
    "victron": "select.victron_settings_ess_mode", "enphase": "number.enpower_123_reserve_battery_level",
    "tesla_powerwall": "number.my_home_backup_reserve", "sonnen": None,
    "givenergy": "select.givtcp_sa123_battery_pause_mode",
}


def now() -> datetime:
    return dt_util.now()
