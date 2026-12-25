"""Dashboarden: filen är giltig, alla entiteter den pekar på finns, och alla mallar går att rendera (med och utan data)."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import yaml
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.template import Template
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from tests.test_comparison import DATA, _states

FILE = Path(__file__).parent.parent / "dashboard" / "axos-dashboard.yaml"


def walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def dashboard():
    return yaml.safe_load(FILE.read_text())


def referenced_entities(d):
    found = set()
    for n in walk(d):
        if isinstance(n.get("entity"), str):
            found.add(n["entity"])
        if isinstance(n.get("entities"), list):
            found.update(x if isinstance(x, str) else x.get("entity") for x in n["entities"] if isinstance(x, (str, dict)) and (isinstance(x, str) or "entity" in x))
    return {x for x in found if x}


def markdowns(d):
    return [(n.get("title", "?"), n["content"]) for n in walk(d) if n.get("type") == "markdown"]


def test_file_is_valid_and_has_no_personal_traces():
    text = FILE.read_text().lower()
    d = dashboard()
    assert d["views"][0]["cards"]
    for bad in ("foxess", "192.168", "kund", "föräldrar", "emhass_", "sensor.nordpool"):
        assert bad not in text.replace("emhass", "emhass"), bad
    assert all(e.split(".")[0] in ("sensor", "binary_sensor", "switch", "number", "select", "time", "datetime")
               for e in referenced_entities(d))
    assert all(e.split(".")[1].startswith("axos_") for e in referenced_entities(d))


async def _setup(hass, data, emhass=True):
    _states(hass)
    if not emhass:
        hass.states.async_remove("sensor.p_batt_forecast")
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def render_all(hass):
    out = {}
    for title, content in markdowns(dashboard()):
        out[title] = Template(content, hass).async_render(parse_result=False)
    return out


async def test_every_entity_in_the_dashboard_exists_with_two_cars(hass: HomeAssistant) -> None:
    entry = await _setup(hass, DATA)
    ids = {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    missing = referenced_entities(dashboard()) - ids
    assert not missing, missing


async def test_with_one_car_only_the_two_car_things_are_missing_and_those_are_hidden_cleanly(hass: HomeAssistant) -> None:
    data = {k: v for k, v in DATA.items() if not k.startswith("ev2_")}
    entry = await _setup(hass, data)
    ids = {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    missing = referenced_entities(dashboard()) - ids
    assert missing == {"select.axos_vilken_bil_laddas", "switch.axos_visa_bilknapp_vilken_bil"}, missing
    d = dashboard()
    # Båda döljs: raden ligger bakom en conditional som kräver att knappen finns och är på, och Anpassa filtrerar bort saknade
    for n in walk(d):
        if n.get("entity") == "select.axos_vilken_bil_laddas":
            continue
    cond = [n for n in walk(d) if n.get("type") == "conditional" and n.get("row", {}).get("entity") == "select.axos_vilken_bil_laddas"]
    assert cond and cond[0]["conditions"][0]["entity"] == "switch.axos_visa_bilknapp_vilken_bil" and cond[0]["conditions"][0]["state"] == "on"
    assert any(n.get("type") == "entity-filter" for n in walk(d))


async def test_every_template_renders_with_real_data(hass: HomeAssistant) -> None:
    entry = await _setup(hass, DATA)
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    for i in range(1, 40):
        hass.states.async_set("sensor.p_batt_forecast", "1500", {"unit_of_measurement": "W"})
        c._comparison_tick(now + timedelta(minutes=i))
    await hass.async_block_till_done()
    out = await render_all(hass)
    assert set(out) == {"AXOS just nu", "Planen", "Billaddning", "Vilken styrning är billigast?", "Vad AXOS har lärt sig om din anläggning"}
    for title, text in out.items():
        assert text.strip(), title
        for bad in ("Error", "UndefinedError", "TemplateError", "None", "nan", "{{", "{%"):
            assert bad not in text, (title, bad, text)
    assert "|" in out["Planen"] and "Batteri efter" in out["Planen"]
    assert "Tesla" in out["Billaddning"] and "Volvo" in out["Billaddning"] and "40 %" in out["Billaddning"] and "55 %" in out["Billaddning"]
    assert "EMHASS" in out["Vilken styrning är billigast?"] and "Self Use" in out["Vilken styrning är billigast?"]
    assert "Skuggläge" in out["AXOS just nu"]
    if os.environ.get("AXOS_SHOW"):
        for title, text in out.items():
            print("\n=====", title, "=====\n" + text)


async def test_every_template_renders_when_nothing_exists_yet(hass: HomeAssistant) -> None:
    """Före första planen, utan sensorer: inga felmeddelanden, bara vänliga texter."""
    out = await render_all(hass)
    for title, text in out.items():
        assert text.strip(), title
        for bad in ("Error", "UndefinedError", "TemplateError", "None", "{{", "{%"):
            assert bad not in text, (title, bad, text)


async def test_templates_survive_weird_values(hass: HomeAssistant) -> None:
    for state, attrs in (("unavailable", {}), ("unknown", {"slots": "inte en lista", "bilar": "x", "windows": "x", "names": 5}),
                         ("hold", {"slots": ["trasig", "a|b"], "ev_slots": ["x"], "ev_ready_by": "inte ett datum", "ev_planned_kwh": 3,
                                   "soc_end_pct": "abc", "capacity_kwh_used": None, "bilar": [{"namn": "X"}]})):
        for eid in ("sensor.axos_batteriplan", "sensor.axos_billaddning", "sensor.axos_jamforelse"):
            hass.states.async_set(eid, state, attrs)
        out = await render_all(hass)
        for title, text in out.items():
            for bad in ("UndefinedError", "TemplateError", "Traceback"):
                assert bad not in text, (state, title, text)


async def test_no_emhass_tip_without_emhass_and_open_explanation_with_it(hass: HomeAssistant) -> None:
    data = {k: v for k, v in DATA.items() if not k.startswith("compare_other")}
    entry = await _setup(hass, data, emhass=False)                    # inget EMHASS i huset
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    for i in range(1, 15):
        c._comparison_tick(now + timedelta(minutes=i))
    await hass.async_block_till_done()
    text = (await render_all(hass))["Vilken styrning är billigast?"]
    assert "EMHASS" not in text and "Konfigurera" not in text and "annat system" not in text.lower()
    assert "Self Use" in text and "AXOS" in text
    await hass.config_entries.async_unload(entry.entry_id)


async def test_with_emhass_the_card_explains_exactly_what_is_compared(hass: HomeAssistant) -> None:
    data = {k: v for k, v in DATA.items() if not k.startswith("compare_other")}
    entry = await _setup(hass, data)                                  # sensor.p_batt_forecast finns: hittas av sig självt
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    for i in range(1, 15):
        hass.states.async_set("sensor.p_batt_forecast", "1500", {"unit_of_measurement": "W"})
        c._comparison_tick(now + timedelta(minutes=i))
    await hass.async_block_till_done()
    text = (await render_all(hass))["Vilken styrning är billigast?"]
    for needed in ("EMHASS", "sensor.p_batt_forecast", "hittad automatiskt", "exakt de minuterna", "bara teoretisk", "simulering"):
        assert needed in text, (needed, text)
    assert "Error" not in text and "None" not in text
    await hass.config_entries.async_unload(entry.entry_id)


async def test_learned_card_says_start_value_and_shows_measured_efficiency(hass: HomeAssistant) -> None:
    entry = await _setup(hass, DATA)
    title = "Vad AXOS har lärt sig om din anläggning"
    out = await render_all(hass)
    assert "Startvärde" in out[title] and "lär sig, planen använder inskrivna 95.0 % per håll" in out[title]
    c = hass.data[DOMAIN][entry.entry_id]
    c.model.efficiency._estimates = [(datetime.now().astimezone(), 0.8836)] * 5       # fem mätningar: 94 % per håll
    c.model.power.settled = True
    await c.async_refresh()
    await hass.async_block_till_done()
    out = await render_all(hass)
    assert "**88.4 %** uppmätt, planen använder 94.0 % per håll" in out[title] and "Startvärde" not in out[title]
    c.model.efficiency._estimates = [(datetime.now().astimezone(), 0.60)] * 5          # omöjligt lågt: planen håller sig nära inskrivet
    await c.async_refresh()
    await hass.async_block_till_done()
    out = await render_all(hass)
    assert "**60.0 %** uppmätt, planen använder 85.0 % per håll" in out[title]
