"""Bilens nivå från olika märkens integrationer. Entitetsnamnen är rimliga gissningar efter hur integrationerna brukar
heta, inte provade mot de riktiga integrationerna. Testet visar att AXOS klarar formerna och de fula fallen."""
from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.axos_energy.diagnostics import _car_candidates
from custom_components.axos_energy.validate import check_ev_soc
from tests.test_control_switch import setup as full_setup
from tests.test_integration import DATA

CAR = "sensor.min_bil_batteri"
CFG = {**DATA, "ev_soc_entity": CAR, "ev_battery_kwh": 60.0, "ev_power_entity": "sensor.box_power"}


def brands(hass):
    shapes = {
        "sensor.tesla_battery_level": {"unit_of_measurement": "%", "device_class": "battery", "friendly_name": "Tesla Battery level"},
        "sensor.ev6_ev_battery_level": {"unit_of_measurement": "%", "friendly_name": "EV6 EV Battery Level"},
        "sensor.ev6_car_battery_level": {"unit_of_measurement": "%", "friendly_name": "EV6 Car Battery Level (12V)"},
        "sensor.volvo_xc40_battery_charge_level": {"unit_of_measurement": "%", "friendly_name": "Volvo XC40 Battery charge level"},
        "sensor.zoe_battery_level": {"unit_of_measurement": "%", "device_class": "battery", "friendly_name": "Zoe Battery level"},
        "sensor.id3_battery_level": {"unit_of_measurement": "%", "friendly_name": "ID.3 Battery level"},
        "sensor.polestar_2_battery_charge_level": {"unit_of_measurement": "%", "friendly_name": "Polestar 2 Battery charge level"},
        "sensor.leaf_battery_level": {"unit_of_measurement": "%", "friendly_name": "Leaf Battery level"},
        "sensor.mercedes_soc": {"unit_of_measurement": "%", "friendly_name": "Mercedes State of charge"},
        "sensor.hus_batteri_soc": {"unit_of_measurement": "%", "friendly_name": "Husbatteri SoC"},      # inte bil
        "sensor.telefon_battery_level": {"unit_of_measurement": "%", "device_class": "battery", "friendly_name": "Telefon"},
        "sensor.device_temperature": {"unit_of_measurement": "°C", "friendly_name": "Device"},          # 'ev' i 'device'
    }
    for entity_id, attrs in shapes.items():
        hass.states.async_set(entity_id, "55", attrs)


async def test_candidate_list_finds_brands_flags_12v_and_skips_noise(hass: HomeAssistant):
    brands(hass)
    got = {c["entity_id"]: c for c in _car_candidates(hass)}
    for must in ("sensor.tesla_battery_level", "sensor.ev6_ev_battery_level", "sensor.volvo_xc40_battery_charge_level",
                 "sensor.zoe_battery_level", "sensor.id3_battery_level", "sensor.polestar_2_battery_charge_level",
                 "sensor.leaf_battery_level", "sensor.mercedes_soc"):
        assert must in got, must
    assert got["sensor.ev6_car_battery_level"]["looks_like_12v_battery"] is True
    assert got["sensor.ev6_ev_battery_level"]["looks_like_12v_battery"] is False
    assert "sensor.device_temperature" not in got and "sensor.hus_batteri_soc" not in got


def test_12v_names_are_refused(hass):
    hass.states.async_set("sensor.ev6_car_battery_level", "90", {"friendly_name": "EV6 Car Battery Level (12V)"})
    hass.states.async_set("sensor.ev6_ev_battery_level", "50", {"friendly_name": "EV6 EV Battery Level"})
    assert check_ev_soc({"ev_soc_entity": "sensor.ev6_car_battery_level"}, hass) == "ev_soc_12v"
    assert check_ev_soc({"ev_soc_entity": "sensor.ev6_ev_battery_level"}, hass) is None
    assert check_ev_soc({}, hass) is None


@pytest.mark.parametrize("state,expected_source", [
    ("30", "standardmål från bilens nivå"),
    ("unavailable", "bilens nivå är okänd just nu"),
    ("unknown", "bilens nivå är okänd just nu"),
    ("", "bilens nivå är okänd just nu"),
    ("abc", "bilens nivå är okänd just nu"),
    ("55 %", "bilens nivå är okänd just nu"),
    ("nan", "bilens nivå är okänd just nu"),
    ("inf", "bilens nivå är okänd just nu"),
    ("-5", "bilens nivå är okänd just nu"),
    ("150", "bilens nivå är okänd just nu"),
])
async def test_ugly_car_level_states_never_crash_and_never_guess(hass: HomeAssistant, state, expected_source):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, state, {"unit_of_measurement": "%"})
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    req = c.ev_request(datetime.now().astimezone())
    assert c.ev_source == expected_source
    if "okänd" in expected_source:
        assert req["need_kwh"] == 0.0                     # okänd nivå: AXOS planerar ingenting, bilen laddar som vanligt
    else:
        assert req["need_kwh"] > 0


async def test_frozen_sensor_while_charging_is_detected_and_ignored(hass: HomeAssistant):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, "90", {"unit_of_measurement": "%"})            # 12 V-batteriet: alltid ~90
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    t = datetime.now().astimezone()
    c._probe_last = t
    for minute in range(1, 40):                                                # 7 kW i 39 minuter = ca 4,5 kWh
        await c._probe_ev_soc(t + timedelta(minutes=minute), 7.0)
    assert c.ev_soc_suspect is True
    c.ev_request(t + timedelta(minutes=40))
    assert c.ev_source.startswith("bilens nivå ändras inte") and c.ev_effective_need == 0.0
    from homeassistant.components import persistent_notification
    assert "axos_energy_ev_soc_suspect" in persistent_notification._async_get_or_create_notifications(hass)
    hass.states.async_set(CAR, "45", {"unit_of_measurement": "%"})            # kunden byter till rätt sensor
    hass.states.async_set(CAR, "50", {"unit_of_measurement": "%"})
    await c._probe_ev_soc(t + timedelta(minutes=41), 7.0)
    assert c.ev_soc_suspect is False


async def test_normal_charging_sensor_is_not_flagged(hass: HomeAssistant):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, "40", {"unit_of_measurement": "%"})
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    t = datetime.now().astimezone()
    c._probe_last = t
    for minute in range(1, 120):
        hass.states.async_set(CAR, str(40 + minute * 0.1), {"unit_of_measurement": "%"})
        await c._probe_ev_soc(t + timedelta(minutes=minute), 7.0)
    assert c.ev_soc_suspect is False


async def test_slow_small_session_is_not_flagged_and_no_power_sensor_is_fine(hass: HomeAssistant):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, "80", {"unit_of_measurement": "%"})
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    t = datetime.now().astimezone()
    c._probe_last = t
    for minute in range(1, 30):
        await c._probe_ev_soc(t + timedelta(minutes=minute), 1.4)             # 0,7 kWh: för lite för att dra slutsats
    assert c.ev_soc_suspect is False
    await c._probe_ev_soc(t + timedelta(minutes=31), None)                    # saknad effektsensor: inget händer
    assert c.ev_soc_suspect is False


@pytest.mark.parametrize("unit", ["kWh", "km", "Wh", "V"])
async def test_car_sensor_not_in_percent_is_never_read_as_percent(hass: HomeAssistant, unit):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, "45", {"unit_of_measurement": unit})           # 45 kWh får inte bli "45 %"
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    req = c.ev_request(datetime.now().astimezone())
    assert c.ev_car_soc is None and req["need_kwh"] == 0.0 and "okänd" in c.ev_source


@pytest.mark.parametrize("state,unit,known", [("0.55", None, False), ("0.99", None, False), ("55", None, True),
                                              ("0.55", "%", True), ("1", None, True)])
async def test_fraction_without_unit_is_not_guessed(hass: HomeAssistant, state, unit, known):
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CAR, state, {"unit_of_measurement": unit} if unit else {})
    entry = await full_setup(hass, data=CFG)
    c = hass.data["axos_energy"][entry.entry_id]
    c.ev_request(datetime.now().astimezone())
    assert (c.ev_car_soc is not None) is known
