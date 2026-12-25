"""Låser README:s påståenden om vad AXOS lär sig i skuggläge och vad som kräver att AXOS styr.

Skuggläge = Styr batteriet är av (ingen controller). Då lär AXOS sig batteriets kapacitet, din förbrukning, solens
avvikelse från prognosen och bilens laddprofil, men INTE batteriets maxeffekt: den lärs bara av en nätladdning som
AXOS själv begär och sedan mäter."""
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from tests.test_integration import DATA, price_rows

TOTAL = {"unit_of_measurement": "kWh", "state_class": "total_increasing", "device_class": "energy"}


def _states(hass, soc="50", charged="100", discharged="90", ev=None):
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", soc, {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.foxess_modbus_battery_charge_total", charged,
                          {**TOTAL, "friendly_name": "Battery Charge Total"})
    hass.states.async_set("sensor.foxess_modbus_battery_discharge_total", discharged,
                          {**TOTAL, "friendly_name": "Battery Discharge Total"})
    hass.states.async_set("sensor.battery_power", "0", {"unit_of_measurement": "kW", "friendly_name": "Battery power"})
    if ev is not None:
        hass.states.async_set("sensor.wallbox_power", ev, {"unit_of_measurement": "W"})


async def _setup(hass, **extra):
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "max_battery_power_kw": 7.5, "power_calibrate": True, **extra})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data[DOMAIN][entry.entry_id]


async def test_shadow_mode_learns_battery_capacity(hass: HomeAssistant):
    _states(hass, soc="50", charged="100", discharged="90")
    entry, c = await _setup(hass)
    assert c.controller is None                                   # skuggläge: AXOS styr ingenting
    assert c.model.capacity._estimates == []
    _states(hass, soc="80", charged="104.8", discharged="90")     # 4,8 kWh in, 30 enhetspoäng: ca 15 kWh
    await c.async_refresh()
    await hass.async_block_till_done()
    assert c.controller is None
    assert len(c.model.capacity._estimates) == 1
    assert hass.states.get("sensor.axos_batteriplan").attributes["capacity_measurements"] == 1


async def test_shadow_mode_never_learns_max_power_even_if_battery_looks_weak(hass: HomeAssistant):
    _states(hass)
    entry, c = await _setup(hass)
    assert c.controller is None and c.model.power is not None
    start = c.model.power.limit_kw
    assert start == 7.5 and c.model.power.settled is False
    hass.states.async_set("sensor.battery_power", "2.0", {"unit_of_measurement": "kW", "friendly_name": "Battery power"})
    for _ in range(12):
        await c.async_control_tick()
        c._learn_power(datetime.now().astimezone(), 50.0, {"axos_power_kw": 7.5})
    assert c.model.power.limit_kw == start
    assert c.model.power.settled is False
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert attrs["max_power_kw_learned"] == 7.5 and attrs["max_power_settled"] is False


async def test_shadow_mode_learns_the_cars_charge_profile_from_what_the_wallbox_reports(hass: HomeAssistant, freezer):
    _states(hass, ev="0")
    entry, c = await _setup(hass, ev_power_entity="sensor.wallbox_power")
    assert c.controller is None and c.model.ev.profiles == []
    hass.states.async_set("sensor.wallbox_power", "7000", {"unit_of_measurement": "W"})
    await c.async_control_tick()
    freezer.tick(timedelta(minutes=12))
    await c.async_control_tick()
    hass.states.async_set("sensor.wallbox_power", "0", {"unit_of_measurement": "W"})
    freezer.tick(timedelta(minutes=1))
    await c.async_control_tick()
    assert c.controller is None
    assert c.model.ev.profiles == [7.0]
    assert hass.states.get("sensor.axos_batteriplan").attributes["ev_profiles_kw"] == [7.0]


async def test_shadow_mode_reads_the_consumption_history_from_home_assistant(hass: HomeAssistant):
    _states(hass)
    entry, c = await _setup(hass)
    assert c.controller is None
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert "load_history_samples" in attrs and "history_source" in attrs      # historiken läses oavsett styrning


async def test_efficiency_is_a_fixed_setting_not_learned(hass: HomeAssistant):
    """README får inte påstå att verkningsgraden lärs: planeraren använder bara de inställda värdena."""
    _states(hass)
    entry, c = await _setup(hass, charge_efficiency=0.90, discharge_efficiency=0.92)
    cfg = c._planner_cfg()
    assert cfg["charge_efficiency"] == 0.90 and cfg["discharge_efficiency"] == 0.92
    _states(hass, soc="80", charged="130", discharged="90")
    await c.async_refresh()
    cfg = c._planner_cfg()
    assert cfg["charge_efficiency"] == 0.90 and cfg["discharge_efficiency"] == 0.92


async def test_shadow_mode_records_solar_forecast_against_actual_production(hass: HomeAssistant, monkeypatch):
    from datetime import datetime, timedelta
    import json
    now = datetime.now().astimezone().replace(second=0, microsecond=0)

    async def fake_watts(hass_, conf=None, source=None):
        return {(now + timedelta(minutes=15 * i - 60)).isoformat(): 2000.0 for i in range(0, 20)}

    monkeypatch.setattr("custom_components.axos_energy.coordinator.async_solar_watts", fake_watts)
    _states(hass)
    hass.states.async_set("sensor.pv_power", "1500", {"unit_of_measurement": "W"})
    entry, c = await _setup(hass)
    try:
        assert c.controller is None
        await c.async_refresh()
        assert c._solar_state.exists()
        saved = json.loads(c._solar_state.read_text())
        items = saved if isinstance(saved, list) else saved.get("observations", saved)
        assert items and any(abs(i["actual_kw"] - 1.5) < 0.01 for i in items)
    finally:
        c._solar_state.unlink(missing_ok=True)       # testkatalogen delas av alla tester: lämna den som den var
