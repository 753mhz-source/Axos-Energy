"""Kaosapan: slumpmässigt trasiga sensorer, borttappade entiteter och konstiga värden mot hela integrationen i Home Assistant.

Det som får hända: AXOS gör inget eller släpper till normalläge. Det som aldrig får hända: ett undantag som når Home
Assistant, ett värde utanför vad växelriktaren tillåter, ett alternativ som inte finns, eller en laddbox som blir kvar avstängd.
"""
import random
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant

from custom_components.axos_energy.const import DOMAIN
from tests.test_control_switch import inverter, setup
from tests.test_integration import DATA, price_rows

CHARGER = "switch.laddbox"
SELECT = "select.foxess_modbus_work_mode"
NUMBERS = {"number.foxess_modbus_force_charge_power": (0, 12), "number.foxess_modbus_min_soc_on_grid": (10, 100),
           "number.foxess_modbus_max_discharge_current": (0, 50)}

JUNK = ["unavailable", "unknown", "nan", "inf", "-inf", "abc", "", "1e999", "-50", "999999", "None", "0,5"]


def pick_value(rnd, good):
    return rnd.choice(JUNK) if rnd.random() < 0.35 else good()


async def test_chaos_monkey_never_breaks_anything_and_always_releases(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    hass.states.async_set("sensor.ev_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.car_soc", "60", {"unit_of_measurement": "%"})
    entry = await setup(hass, data={**DATA, "ev_entity": "sensor.ev_power", "ev_switch_entity": CHARGER, "ev_soc_entity": "sensor.car_soc",
                                    "ev_battery_kwh": 60.0, "shadow_mode": True})
    c = hass.data[DOMAIN][entry.entry_id]
    violations: list[str] = []
    written: list[tuple] = []

    async def on_select(call):
        options = (hass.states.get(call.data["entity_id"]).attributes.get("options") or [])
        if call.data["option"] not in options:
            violations.append(f"alternativ som inte finns: {call.data}")
        written.append(("select", call.data["option"]))
        hass.states.async_set(call.data["entity_id"], call.data["option"], hass.states.get(call.data["entity_id"]).attributes)

    async def on_number(call):
        st = hass.states.get(call.data["entity_id"])
        value = float(call.data["value"])
        if not (float(st.attributes["min"]) - 1e-9 <= value <= float(st.attributes["max"]) + 1e-9):
            violations.append(f"värde utanför gränserna: {call.data} {dict(st.attributes)}")
        written.append(("number", call.data["entity_id"], value))
        hass.states.async_set(call.data["entity_id"], str(value), st.attributes)

    async def on_switch(call):
        if call.data["entity_id"] != CHARGER:
            violations.append(f"rörde fel brytare: {call.data}")
        written.append((call.service, call.data["entity_id"]))
        hass.states.async_set(CHARGER, "on" if call.service == "turn_on" else "off")

    hass.services.async_register("select", "select_option", on_select)
    hass.services.async_register("number", "set_value", on_number)
    hass.services.async_register("switch", "turn_on", on_switch)
    hass.services.async_register("switch", "turn_off", on_switch)

    await c.async_set_control(True)
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 20.0

    rnd = random.Random(20261217)
    for i in range(70):
        rows = price_rows()
        roll = rnd.random()
        if roll < 0.25:
            hass.states.async_set("sensor.nordpool", pick_value(rnd, lambda: "1.0"),
                                  {"raw_today": rnd.choice([rows[:48], [], None, "x", [{"start": "x"}], rows[:3]]),
                                   "raw_tomorrow": rnd.choice([rows[48:], [], None, rows[10:20]])})
        elif roll < 0.45:
            hass.states.async_set("sensor.battery_soc", pick_value(rnd, lambda: str(rnd.uniform(0, 100))), {"unit_of_measurement": "%"})
        elif roll < 0.6:
            hass.states.async_set("sensor.house_load", pick_value(rnd, lambda: str(rnd.uniform(0, 12000))),
                                  {"unit_of_measurement": rnd.choice(["W", "kW", "MW", ""])})
        elif roll < 0.72:
            hass.states.async_set("sensor.ev_power", pick_value(rnd, lambda: str(rnd.choice([0, 0, 7400, 3600, 11000]))), {"unit_of_measurement": "W"})
        elif roll < 0.82:
            hass.states.async_set("sensor.car_soc", pick_value(rnd, lambda: str(rnd.choice([12, 30, 55, 79, 80, 95]))),
                                  {"unit_of_measurement": rnd.choice(["%", "", "kWh", "km"])})
        elif roll < 0.88:
            hass.states.async_set(CHARGER, rnd.choice(["on", "off", "unavailable", "unknown"]))
        elif roll < 0.94:
            if rnd.random() < 0.5:
                hass.states.async_remove(rnd.choice([SELECT, *NUMBERS]))
            else:
                inverter(hass)
        else:
            c.ev_need_kwh = rnd.choice([0.0, 5.0, 20.0, 60.0])
        if i % 4 == 0:
            await c.async_refresh()
        await c.async_control_tick()                                     # får aldrig kasta
        await hass.async_block_till_done()

    assert violations == [], violations[:3]
    # Slå av: allt släpps till normalläge och laddboxen lämnas på
    inverter(hass, mode="Force Charge")
    hass.states.async_set(CHARGER, "off" if c.ev_charger and c.ev_charger.we_turned_off else "on")
    was_paused = c.ev_charger is not None and c.ev_charger.we_turned_off
    await c.async_set_control(False)
    await c.async_set_ev_control(False)
    assert hass.states.get(SELECT).state in ("Self Use", "Force Charge")
    assert violations == []
    if was_paused:
        assert hass.states.get(CHARGER).state == "on"                    # AXOS lämnar aldrig bilen avstängd
    assert written, "kaosapan borde ha fått AXOS att skriva något"


async def test_chaos_with_everything_missing_from_the_start(hass: HomeAssistant):
    """Inga sensorer alls, ingen växelriktare: AXOS startar, säger ifrån och rör ingenting."""
    from pytest_homeassistant_custom_component.common import async_mock_service
    calls = async_mock_service(hass, "select", "select_option") + async_mock_service(hass, "number", "set_value") + \
        async_mock_service(hass, "switch", "turn_off") + async_mock_service(hass, "switch", "turn_on")
    entry = await setup(hass, with_inverter=False)
    for entity in ("sensor.battery_soc", "sensor.house_load", "sensor.nordpool", "sensor.pv_power"):
        hass.states.async_remove(entity)
    c = hass.data[DOMAIN][entry.entry_id]
    await c.async_refresh()
    await c.async_control_tick()
    assert calls == []
