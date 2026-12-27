"""3.6.0: AXOS-dashboarden i sidomenyn fylls i med kundens egna sensorer."""
import json

from custom_components.axos_energy.dashboard import build_config


def test_own_sensors_are_filled_in_and_missing_ones_removed():
    cfg = build_config({"solar_power_entity": "sensor.pv", "load_power_entity": "sensor.house", "soc_entity": "sensor.soc"},
                       "weather.home")
    text = json.dumps(cfg)
    for name in ("sensor.solproduktion", "sensor.husets_effekt", "sensor.batteriniva", "sensor.batteriets_effekt",
                 "sensor.nateffekt", "weather.forecast_home"):
        assert name not in text
    assert "sensor.pv" in text and "sensor.house" in text and "sensor.soc" in text and "weather.home" in text
    assert cfg["title"] == "AXOS" and len(cfg["views"]) == 5


def test_template_matches_the_published_dashboard():
    from pathlib import Path
    root = Path(__file__).parents[1]
    assert (root / "dashboard" / "axos-kort.yaml").read_text() == \
        (root / "custom_components" / "axos_energy" / "dashboard_template.yaml").read_text()


async def test_panel_is_registered_in_a_real_home_assistant_and_serves_the_config(hass):
    from homeassistant.setup import async_setup_component
    from homeassistant.components.frontend import DATA_PANELS
    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from custom_components.axos_energy import dashboard
    assert await async_setup_component(hass, "lovelace", {})
    hass.states.async_set("weather.home", "sunny")
    ok = await dashboard.async_register(hass, {"load_power_entity": "sensor.house"})
    assert ok and dashboard.URL_PATH in hass.data[DATA_PANELS]
    board = hass.data[LOVELACE_DATA].dashboards[dashboard.URL_PATH]
    cfg = await board.async_load(False)
    assert "custom:axos-tile-card" in json.dumps(cfg) and (await board.async_get_info())["mode"] == "yaml"
    assert json.loads(bytes(json.dumps(cfg), "utf-8")) == cfg
    ok2 = await dashboard.async_register(hass, {"load_power_entity": "sensor.house2"})   # omladdning: ersätts
    assert ok2
    dashboard.async_remove(hass)
    assert dashboard.URL_PATH not in hass.data[DATA_PANELS]


def test_full_dashboard_is_built_with_the_customers_entities_and_nothing_private():
    import re
    from custom_components.axos_energy.dashboard import FULL_TEMPLATE, UNIQUE, build_full_config
    ids = {t: f"x.{t.lower()}" for t in UNIQUE}
    for key in ("solar_kw", "load_kw", "ev_kw", "battery_kw", "grid_kw", "charge_kw", "discharge_kw", "import_kw",
                "export_kw", "solar_kwh", "load_kwh", "import_kwh", "export_kwh", "charge_kwh", "discharge_kwh",
                "self_solar_kwh", "buy_sek", "buy_sek_month", "sell_sek", "sell_sek_month", "avg_price"):
        ids["AXT_F_" + key] = f"sensor.axos_{key}"
    ids["AXT_INV_MODE"] = ids["AXT_INV_MINSOC"] = ""
    cfg = build_full_config({"soc_entity": "sensor.soc"}, ids, "weather.home")
    text = json.dumps(cfg, ensure_ascii=False)
    assert "AXT_" not in text
    assert [v["path"] for v in cfg["views"]] == ["live", "energi", "axos", "styrning", "mer"]
    assert "sensor.soc" in text and "weather.home" in text
    # Bara AXOS egna kort: inget behöver installeras från HACS.
    for addon in ("custom:button-card", "custom:apexcharts-card", "card_mod", "button_card_templates", "config_templates"):
        assert addon not in text, addon
    types = set(re.findall(r'"type": "(custom:[a-z-]+)"', text))
    assert types <= {"custom:axos-tile-card", "custom:axos-graph-card", "custom:axos-style-card", "custom:axos-now-card",
                     "custom:axos-chart-card", "custom:axos-plan-card", "custom:axos-comparison-card",
                     "custom:axos-learned-card", "custom:axos-feedback-card"}, types
    raw = FULL_TEMPLATE.read_text(encoding="utf-8")
    for private in ("heos_comparison", "192.168", "Höökvide", "hookvide", "foxess_modbus_battery", "nordpool_kwh",
                    "input_select.heos", "input_boolean.heos", "automation.heos"):
        assert private not in raw, private


def test_templates_are_filled_in_like_the_add_ons_did():
    from custom_components.axos_energy.dashboard_cards import to_axos_cards
    data = {
        "button_card_templates": {"bas": {"show_name": False, "styles": {"card": [{"padding": 0}]}, "extra_styles": ".a{}"},
                                  "kpi": {"template": "bas", "styles": {"card": [{"color": "red"}]}, "variables": {"x": 1}}},
        "apexcharts_card_templates": {"t": {"series": [{"color": "#fff"}], "apex_config": {"chart": {"height": 240}},
                                            "card_mod": {"style": "ha-card {}"}}},
        "views": [{"cards": [
            {"type": "custom:button-card", "template": "kpi", "variables": {"y": 2}},
            {"type": "custom:apexcharts-card", "config_templates": "t", "series": [{"entity": "sensor.a"}]},
            {"type": "markdown", "content": "x", "card_mod": {"style": "ha-card { color: red }"}},
            {"type": "entity-filter", "card_mod": {"style": "s"}, "card": {"type": "entities", "card_mod": {"style": "s"}}},
        ]}],
    }
    tile, graph, md, ef = to_axos_cards(data)["views"][0]["cards"]
    assert tile["type"] == "custom:axos-tile-card" and "template" not in tile
    assert tile["styles"]["card"] == [{"padding": 0}, {"color": "red"}]            # listor läggs efter varandra
    assert tile["variables"] == {"x": 1, "y": 2} and tile["extra_styles"] == [".a{}"] and tile["show_name"] is False
    assert graph["type"] == "custom:axos-graph-card" and graph["series"] == [{"color": "#fff", "entity": "sensor.a"}]
    assert graph["apex_config"]["chart"]["height"] == 240 and graph["style"] == "ha-card {}"
    assert md == {"type": "custom:axos-style-card", "style": "ha-card { color: red }", "card": {"type": "markdown", "content": "x"}}
    assert ef["type"] == "custom:axos-style-card" and ef["card"]["card"] == {"type": "entities"}


def test_sensor_names_used_by_the_full_dashboard_all_exist():
    import re
    from custom_components.axos_energy.dashboard import FULL_TEMPLATE, UNIQUE
    from custom_components.axos_energy.sensor import FLOW_SENSORS
    tokens = set(re.findall(r"AXT_[A-Za-z0-9_]+", FULL_TEMPLATE.read_text(encoding="utf-8")))
    known = set(UNIQUE) | {"AXT_F_" + k for k, *_ in FLOW_SENSORS} | {"AXT_SOC", "AXT_WEATHER", "AXT_INV_MODE", "AXT_INV_MINSOC"}
    # AXT_U_<ändelse>: AXOS egna entiteter, slagna upp på unique_id (finns de inte visar kortet –).
    assert {t for t in tokens if not t.startswith("AXT_U_")} <= known, tokens - known
    assert "AXT_U_control" in tokens and "AXT_U_show_ev" in tokens


async def test_full_dashboard_in_a_real_home_assistant_without_any_add_ons(hass):
    from homeassistant.setup import async_setup_component
    from homeassistant.components.lovelace.const import LOVELACE_DATA
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from custom_components.axos_energy import dashboard
    from custom_components.axos_energy.const import DOMAIN
    from tests.test_integration import DATA, price_rows
    assert await async_setup_component(hass, "lovelace", {})
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    board = hass.data[LOVELACE_DATA].dashboards[dashboard.URL_PATH]
    cfg = await board.async_load(False)
    text = json.dumps(cfg, ensure_ascii=False)
    assert "custom:axos-tile-card" in text and "custom:axos-graph-card" in text and "AXT_" not in text
    for needle in ("sensor.axos_solproduktion_idag", "sensor.axos_elpris", "select.axos_period"):
        assert needle in text, needle
    assert hass.states.get("select.axos_period").state == "Idag"
    assert hass.states.get("sensor.axos_elpris") is not None


def test_renamed_axos_entities_are_used_everywhere_and_regional_chinese_works():
    import re
    from custom_components.axos_energy.dashboard import FULL_TEMPLATE, build_full_config
    from custom_components.axos_energy.i18n import dashboard_phrases
    src = FULL_TEMPLATE.read_text(encoding="utf-8")
    ids = {k: "sensor.renamed_" + k.lower() for k in set(re.findall(r"AXT_[A-Za-z0-9_]+", src))}
    text = json.dumps(build_full_config({"soc_entity": "sensor.soc"}, ids, "weather.home"), ensure_ascii=False)
    left = set(re.findall(r"(?:sensor|switch|number|select|binary_sensor|datetime|time)\.axos_[a-z0-9_]+", text)) - {"sensor.axos_saknas"}
    assert not left, left
    assert dashboard_phrases("zh-TW") == dashboard_phrases("zh-Hant") != dashboard_phrases("en")
