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
    assert "sensor.house" in json.dumps(cfg) and (await board.async_get_info())["mode"] == "yaml"
    assert json.loads(bytes(json.dumps(cfg), "utf-8")) == cfg
    ok2 = await dashboard.async_register(hass, {"load_power_entity": "sensor.house2"})   # omladdning: ersätts
    assert ok2
    dashboard.async_remove(hass)
    assert dashboard.URL_PATH not in hass.data[DATA_PANELS]
