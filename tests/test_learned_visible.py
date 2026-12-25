"""Öppenhetskontraktet: allt AXOS lär sig och sparar är synligt för användaren, mätning för mätning."""
import json
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.model_runtime import ModelRuntime
from tests.test_dashboard import dashboard, markdowns
from tests.test_integration import DATA, price_rows

SENSOR = "sensor.axos_inlarda_varden"
SECTIONS = {"installation", "batteri", "verkningsgrad", "effekt", "bil", "aviseringar", "sol", "forbrukning"}


async def _setup(hass):
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "battery_capacity_kwh": 16.0})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return hass.data[DOMAIN][entry.entry_id]


async def test_the_learned_sensor_exists_with_every_section(hass: HomeAssistant):
    await _setup(hass)
    st = hass.states.get(SENSOR)
    assert st is not None and st.state == "lär sig"
    assert SECTIONS <= set(st.attributes)


async def test_everything_that_is_saved_is_exposed_and_a_new_saved_key_fails_this_test(hass: HomeAssistant):
    c = await _setup(hass)
    await c.model.async_save(datetime.now().astimezone(), force=True)
    saved = await c.model._store.async_load()
    assert set(saved) == set(ModelRuntime.PERSISTED_EXPOSURE), (
        "AXOS sparar en ny sorts data. Lägg den i ModelRuntime.PERSISTED_EXPOSURE och visa den i learned_report(). "
        "Inget inlärt får sparas utan att synas.")
    attrs = hass.states.get(SENSOR).attributes
    for key, section in ModelRuntime.PERSISTED_EXPOSURE.items():
        assert section in attrs, (key, section)
    # solhistoriken (egen fil) syns som antal och kvalitet
    assert {"sparade_matpunkter", "anvandbara_matpunkter", "historik_dagar", "kvalitet"} <= set(attrs["sol"])


async def test_every_single_measurement_is_listed_not_just_the_conclusion(hass: HomeAssistant):
    c = await _setup(hass)
    now = datetime.now().astimezone()
    c.model.capacity._estimates = [(now - timedelta(days=i), 15.0 + i / 10, bool(i % 2)) for i in range(4)]
    c.model.efficiency._estimates = [(now - timedelta(days=i), 0.88 + i / 100) for i in range(3)]
    for kw in (7.1, 7.3, 11.0):
        c.model.ev._sessions.append(kw)
    await c.async_refresh()
    await hass.async_block_till_done()
    a = hass.states.get(SENSOR).attributes
    assert [m["kwh"] for m in a["batteri"]["matningar"]] == [15.0, 15.1, 15.2, 15.3]
    assert [m["varmt"] for m in a["batteri"]["matningar"]] == [False, True, False, True]
    assert [m["tur_och_retur_pct"] for m in a["verkningsgrad"]["matningar"]] == [88.0, 89.0, 90.0]
    assert a["bil"]["laddningar_kw"] == [7.1, 7.3, 11.0] and a["bil"]["profiler_kw"] == [7.2, 11.0]
    assert a["batteri"]["antal_matningar"] == 4 and a["verkningsgrad"]["antal_matningar"] == 3
    assert a["effekt"]["hittad"] is False and "Startvärde" in a["effekt"]["forklaring"]


async def test_the_attributes_stay_small_enough_for_home_assistant_even_when_full(hass: HomeAssistant):
    c = await _setup(hass)
    now = datetime.now().astimezone()
    c.model.capacity._estimates = [(now - timedelta(days=i), 15.123, True) for i in range(400)]
    c.model.efficiency._estimates = [(now - timedelta(days=i), 0.8812) for i in range(400)]
    await c.async_refresh()
    await hass.async_block_till_done()
    attrs = dict(hass.states.get(SENSOR).attributes)
    assert len(json.dumps(attrs, default=str)) < 16000               # Home Assistants gräns är 16 kB
    assert len(attrs["batteri"]["matningar"]) == 20                    # visar de 20 senaste, antalet visas i sin helhet
    assert attrs["batteri"]["antal_matningar"] == 400


async def test_the_dashboard_card_shows_the_individual_numbers(hass: HomeAssistant):
    c = await _setup(hass)
    now = datetime.now().astimezone()
    c.model.capacity._estimates = [(now, 15.4, True), (now, 15.6, False)]
    c.model.efficiency._estimates = [(now, 0.9025)] * 5
    c.model.ev._sessions.extend([7.2, 7.4])
    await c.async_refresh()
    await hass.async_block_till_done()
    card = dict(markdowns(dashboard()))["Vad AXOS har lärt sig om din anläggning"]
    text = Template(card, hass).async_render(parse_result=False)
    for expected in ("15.40 kWh", "15.60 kWh", "90.2 %", "7.2 kW, 7.4 kW", "varmt", "kallt", "sensor.axos_inlarda_varden"):
        assert expected in text, (expected, text)
    for bad in ("Error", "UndefinedError", "None", "nan", "{{", "{%"):
        assert bad not in text, (bad, text)
