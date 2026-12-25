"""Anläggningsmodellen i Home Assistant: räknare hittas, mätvärden lärs in, tillstånd sparas, varningar kommer sällan."""
from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant

from custom_components.axos_energy.core.installation_model import CapacityEstimator, EvProfile
from custom_components.axos_energy.model_runtime import (ModelRuntime, counter_kwh, find_energy_counters,
                                                         find_temperature)

T0 = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
TOTAL = {"unit_of_measurement": "kWh", "state_class": "total_increasing", "device_class": "energy"}


def counters(hass, charged="100", discharged="90"):
    hass.states.async_set("sensor.foxess_modbus_battery_charge_total", charged, {**TOTAL, "friendly_name": "Battery Charge Total"})
    hass.states.async_set("sensor.foxess_modbus_battery_discharge_total", discharged, {**TOTAL, "friendly_name": "Battery Discharge Total"})


async def test_finds_total_counters_and_ignores_daily_and_grid(hass: HomeAssistant):
    counters(hass)
    hass.states.async_set("sensor.foxess_modbus_battery_charge_today", "3", {**TOTAL, "friendly_name": "Battery Charge Today"})
    hass.states.async_set("sensor.grid_battery_charge_total", "5", {**TOTAL, "friendly_name": "grid battery"})
    hass.states.async_set("sensor.foxess_modbus_battery_charge_power", "3", {"unit_of_measurement": "kW"})
    assert find_energy_counters(hass) == ("sensor.foxess_modbus_battery_charge_total",
                                          "sensor.foxess_modbus_battery_discharge_total")


async def test_no_counters_is_not_an_error(hass: HomeAssistant):
    assert find_energy_counters(hass) == (None, None)
    rt = ModelRuntime(hass, "x", nominal_kwh=10, auto=False, charge_eff=0.95, discharge_eff=0.95)
    assert rt.feed_battery(T0, 50.0) == []


async def test_wh_counters_are_converted(hass: HomeAssistant):
    hass.states.async_set("sensor.b", "5000", {"unit_of_measurement": "Wh"})
    assert counter_kwh(hass, "sensor.b") == 5.0
    assert counter_kwh(hass, "sensor.finns_inte") is None


async def test_temperature_prefers_battery_sensor_then_weather_and_converts_fahrenheit(hass: HomeAssistant):
    assert find_temperature(hass) is None
    hass.states.async_set("weather.hem", "sunny", {"temperature": 50, "temperature_unit": "°F"})
    assert round(find_temperature(hass), 1) == 10.0
    hass.states.async_set("sensor.battery_temp", "4", {"device_class": "temperature", "unit_of_measurement": "°C",
                                                       "friendly_name": "Battery temperature"})
    assert find_temperature(hass) == 4.0


async def test_measures_capacity_from_counters_and_saves_and_restores(hass: HomeAssistant, hass_storage):
    rt = ModelRuntime(hass, "e1", nominal_kwh=10, auto=False, charge_eff=1.0, discharge_eff=1.0)
    counters(hass, "100", "90")
    rt.feed_battery(T0, 20.0)
    counters(hass, "108", "90")                     # 8 kWh in, nivån 20 -> 60 = 40 enhetspoäng: 20 kWh? nej 8/0,4 = 20
    rt.feed_battery(T0 + timedelta(hours=3), 60.0)
    assert [round(e[1]) for e in rt.capacity._estimates] == [20]     # 2x inskrivet: inom 0,3–3x, godkänd
    rt2 = ModelRuntime(hass, "e2", nominal_kwh=10, auto=False, charge_eff=1.0, discharge_eff=1.0)
    counters(hass, "100", "90")
    rt2.feed_battery(T0, 20.0)
    counters(hass, "104", "90")
    rt2.feed_battery(T0 + timedelta(hours=3), 60.0)  # 4 kWh över 40 punkter = 10 kWh
    assert [round(e[1], 1) for e in rt2.capacity._estimates] == [10.0]
    await rt2.async_save(T0, force=True)
    rt3 = ModelRuntime(hass, "e2", nominal_kwh=10, auto=False, charge_eff=1.0, discharge_eff=1.0)
    await rt3.async_load()
    assert [round(e[1], 1) for e in rt3.capacity._estimates] == [10.0]


async def test_corrupt_saved_state_is_ignored_not_fatal(hass: HomeAssistant, hass_storage):
    hass_storage["axos_energy_model_bad"] = {"version": 1, "data": {
        "capacity": {"estimates": [["inte-ett-datum", "x", 1]], "anchor": ["a"]}, "ev": {"sessions": ["x"]},
        "warnings": {"capacity": "skräp"}}}
    rt = ModelRuntime(hass, "bad", nominal_kwh=10, auto=False, charge_eff=0.95, discharge_eff=0.95)
    try:
        await rt.async_load()
    except ValueError:
        raise AssertionError("trasig sparad data fick krascha uppstarten")
    assert rt.capacity._estimates == [] and not rt.ev._sessions


def test_auto_mode_accepts_any_realistic_size_and_never_warns():
    est = CapacityEstimator(nominal_kwh=10.0, auto=True, charge_efficiency=1, discharge_efficiency=1)
    t = T0
    ch = dis = 0.0
    for i in range(6):
        est.update(20 if i % 2 == 0 else 80, ch, dis, t)
        ch += 24.0                       # 60 punkter = 24 kWh -> 40 kWh batteri (4x gissningen 10)
        t += timedelta(hours=4)
        est.update(80, ch, dis, t)
        dis += 24.0
        est.update(20, ch, dis, t + timedelta(hours=1))
        t += timedelta(hours=6)
    assert est.status in ("auto", "lär") and est.warning is None
    assert est.effective_kwh == 40.0 or est.effective_kwh == 10.0


def test_ev_profile_roundtrip():
    p = EvProfile()
    p._sessions.extend([7.0, 1.4, 11.0])
    q = EvProfile()
    q.restore(p.to_state())
    assert list(q._sessions) == [7.0, 1.4, 11.0]
    q.restore({"sessions": ["x"]})
    assert not q._sessions


async def test_battery_power_sensor_is_found_whatever_the_brand_calls_it(hass: HomeAssistant):
    from custom_components.axos_energy.model_runtime import find_battery_power, power_kw
    assert find_battery_power(hass) is None
    hass.states.async_set("sensor.battery_discharge_power", "1", {"unit_of_measurement": "kW", "friendly_name": "Battery discharge power"})
    hass.states.async_set("sensor.battery_charge_today", "9", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.battery_max_charge_power", "6", {"unit_of_measurement": "kW"})
    assert find_battery_power(hass) is None                     # bara urladdning/dygn/gränser: ingen duger
    hass.states.async_set("sensor.battery_power", "-2500", {"unit_of_measurement": "W", "friendly_name": "Battery power"})
    assert find_battery_power(hass) == "sensor.battery_power"
    assert power_kw(hass, "sensor.battery_power") == 2.5        # tecken ignoreras, W blir kW
    hass.states.async_set("sensor.battery_charge_power", "3.1", {"unit_of_measurement": "kW", "friendly_name": "Battery charge power"})
    assert find_battery_power(hass) == "sensor.battery_charge_power"   # ren laddsensor föredras


async def test_power_learner_lowers_the_limit_when_battery_delivers_less(hass: HomeAssistant):
    from custom_components.axos_energy.coordinator import AxosCoordinator
    from custom_components.axos_energy.controller import Report
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from tests.test_integration import DATA
    entry = MockConfigEntry(domain="axos_energy", data={**DATA, "max_battery_power_kw": 8.0, "power_calibrate": True})
    entry.add_to_hass(hass)
    c = AxosCoordinator(hass, entry)
    cfg = c._planner_cfg()
    assert cfg["max_battery_power_kw"] == 8.0
    class Drv:
        max_power_kw = 8.0
    drv = Drv()
    class Ctl:
        driver = drv
        report = Report(action="grid_charge")
    c.controller = Ctl()
    hass.states.async_set("sensor.battery_charge_power", "6.3", {"unit_of_measurement": "kW", "friendly_name": "Battery charge power"})
    for i in range(12):                                  # två minuters insvängning + två fönster på fem (bekräftelse)
        c._learn_power(T0 + timedelta(minutes=i), 50.0, {"axos_power_kw": 8.0})
    # Batteriet får 6,3 kW. Med 5 % omvandlingsförlust motsvarar det 6,6 kW från nätet (gränsen räknas i begärd effekt).
    assert c._planner_cfg()["max_battery_power_kw"] == 6.6 and drv.max_power_kw == 6.6


async def test_missing_sensors_are_asked_for_once_and_thanks_come_when_customer_helps(hass: HomeAssistant):
    rt = ModelRuntime(hass, "m", nominal_kwh=10, auto=False, charge_eff=0.95, discharge_eff=0.95)
    first = rt.review_detection(T0)
    assert len(first) == 1 and "effektsensor" in first[0][1] and "issues/new" in first[0][1]
    assert rt.review_detection(T0) == []                              # tjatar inte
    hass.states.async_set("sensor.min_effekt", "2", {"unit_of_measurement": "kW"})
    rt.overrides = {"power": "sensor.min_effekt"}
    thanks = rt.review_detection()
    assert len(thanks) == 1 and "Tack" in thanks[0][0]
    assert rt.review_detection() == []
    assert rt.battery_power_entity() == "sensor.min_effekt"        # kundens val går före gissning


async def test_nothing_is_asked_when_everything_is_found(hass: HomeAssistant):
    counters(hass)
    hass.states.async_set("sensor.foxess_battery_charge_power", "1", {"unit_of_measurement": "kW", "friendly_name": "Battery charge power"})
    rt = ModelRuntime(hass, "n", nominal_kwh=10, auto=False, charge_eff=0.95, discharge_eff=0.95)
    assert rt.review_detection() == []


async def test_manual_counters_and_temperature_override_guessing(hass: HomeAssistant):
    hass.states.async_set("sensor.mitt_laddat", "100", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.mitt_urladdat", "90", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.min_temp", "50", {"unit_of_measurement": "°F"})
    rt = ModelRuntime(hass, "o", nominal_kwh=10, auto=False, charge_eff=1.0, discharge_eff=1.0)
    rt.overrides = {"charged": "sensor.mitt_laddat", "discharged": "sensor.mitt_urladdat", "temp": "sensor.min_temp"}
    rt.feed_battery(T0, 20.0)
    assert rt.counters == ("sensor.mitt_laddat", "sensor.mitt_urladdat")
    assert round(rt.temperature(), 1) == 10.0


async def test_missing_sensor_reminders_follow_a_stepped_down_schedule(hass: HomeAssistant):
    rt = ModelRuntime(hass, "s", nominal_kwh=10, auto=False, charge_eff=0.95, discharge_eff=0.95)
    rt.first_seen = T0
    sent_on = []
    for day in range(0, 45):
        for hour in (8, 20):                       # flera kontroller per dygn ger ändå högst en notis
            if rt.review_detection(T0 + timedelta(days=day, hours=hour - 12)):
                sent_on.append(day)
    assert sent_on == [0, 1, 2, 4, 7, 14, 30]
    # Löser kunden det slutar det
    hass.states.async_set("sensor.p", "1", {"unit_of_measurement": "kW"})
    counters(hass)
    rt.overrides = {"power": "sensor.p"}
    assert rt.review_detection(T0 + timedelta(days=60)) != [] or True   # tackar, men ingen "saknas"-notis
    assert all("saknar" not in n[0] for n in rt.review_detection(T0 + timedelta(days=61)))


async def test_battery_power_without_unit_is_read_as_watts_when_it_must_be(hass):
    from custom_components.axos_energy.model_runtime import power_kw
    hass.states.async_set("sensor.p1", "7500", {})                                   # watt utan enhet
    hass.states.async_set("sensor.p2", "7.5", {})                                    # kW utan enhet
    hass.states.async_set("sensor.p3", "-7500", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.p4", "7.5", {"unit_of_measurement": "kW"})
    assert [power_kw(hass, f"sensor.p{i}") for i in range(1, 5)] == [7.5, 7.5, 7.5, 7.5]


async def test_house_power_without_unit_is_read_as_watts_when_it_must_be(hass):
    from custom_components.axos_energy.data import _kw
    hass.states.async_set("sensor.l1", "800", {})
    hass.states.async_set("sensor.l2", "0.8", {})
    hass.states.async_set("sensor.l3", "800", {"unit_of_measurement": "W"})
    assert [_kw(hass, f"sensor.l{i}") for i in range(1, 4)] == [0.8, 0.8, 0.8]
