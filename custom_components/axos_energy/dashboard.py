"""AXOS-dashboarden i sidomenyn, skapad av sig själv.

AXOS lägger till "AXOS" i Home Assistants sidomeny med de egna korten och fyller i dina egna sensorer (sol, huset,
nätet, batterinivån och väder) från inställningarna. Inget behöver klistras in.

Dashboarden är skrivskyddad (den skapas på nytt vid varje start, så den alltid stämmer med inställningarna).
Vill du ändra i den: skapa en egen dashboard och klistra in dashboard/axos-kort.yaml som förut.
Går något fel här fortsätter AXOS som vanligt utan dashboarden i sidomenyn.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

from homeassistant.core import HomeAssistant

from .const import CONF_LOAD_ENTITY, CONF_PEAK_GRID_ENTITY, CONF_SOC_ENTITY, CONF_SOLAR_ENTITY

_LOGGER = logging.getLogger(__name__)
URL_PATH = "axos-energy"
TEMPLATE = Path(__file__).parent / "dashboard_template.yaml"
# Platshållarna i mallen → inställningen som ger kundens egen sensor.
PLACEHOLDERS = {
    "sensor.solproduktion": CONF_SOLAR_ENTITY,
    "sensor.husets_effekt": CONF_LOAD_ENTITY,
    "sensor.nateffekt": CONF_PEAK_GRID_ENTITY,
    "sensor.batteriniva": CONF_SOC_ENTITY,
    # Batteriets effekt lämnas tom: tecknet (+ = urladdning) skiljer sig mellan märken och AXOS kan inte veta det säkert.
    "sensor.batteriets_effekt": None,
}


def build_config(conf: dict[str, Any], weather: str | None) -> dict[str, Any]:
    """Mallen med kundens egna sensorer. Det som saknas tas bort, så kortet visar "–" i stället för fel värde."""
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    swap = {ph: (conf.get(key) or None) if key else None for ph, key in PLACEHOLDERS.items()}
    swap["weather.forecast_home"] = weather

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if isinstance(v, str) and v in swap:
                    if swap[v]:
                        out[k] = swap[v]
                    continue
                out[k] = walk(v)
            return out
        if isinstance(node, list):
            items = [walk(v) for v in node if not (isinstance(v, str) and v in swap and not swap[v])]
            return [swap.get(v, v) if isinstance(v, str) else v for v in items]
        return node

    return walk(data)


async def async_register(hass: HomeAssistant, conf: dict[str, Any]) -> bool:
    """Lägg AXOS i sidomenyn. Returnerar False om Home Assistant inte tillät det (AXOS fungerar ändå)."""
    try:
        from homeassistant.components import frontend
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        from homeassistant.components.lovelace.dashboard import LovelaceConfig
    except ImportError as err:
        _LOGGER.info("AXOS-dashboarden i sidomenyn stöds inte i den här Home Assistant: %s", err)
        return False
    data = hass.data.get(LOVELACE_DATA)
    if data is None:
        return False
    weather = next((s.entity_id for s in hass.states.async_all("weather")), None)
    config = await hass.async_add_executor_job(build_config, conf, weather)

    class AxosDashboard(LovelaceConfig):
        mode = "yaml"

        async def async_get_info(self):
            return {"mode": self.mode}

        async def async_load(self, force: bool) -> dict[str, Any]:
            return config

        async def async_json(self, force: bool):
            from homeassistant.helpers.json import json_bytes, json_fragment
            return json_fragment(json_bytes(config))

    try:
        data.dashboards[URL_PATH] = AxosDashboard(hass, URL_PATH, None)
        frontend.async_register_built_in_panel(
            hass, "lovelace", frontend_url_path=URL_PATH, sidebar_title="AXOS", sidebar_icon="mdi:lightning-bolt",
            require_admin=False, config={"mode": "yaml"}, update=URL_PATH in hass.data.get(frontend.DATA_PANELS, {}))
        return True
    except Exception as err:   # noqa: BLE001 - dashboarden får aldrig stoppa AXOS
        _LOGGER.warning("AXOS-dashboarden kunde inte läggas i sidomenyn: %s", err)
        data.dashboards.pop(URL_PATH, None)
        return False


def async_remove(hass: HomeAssistant) -> None:
    try:
        from homeassistant.components import frontend
        from homeassistant.components.lovelace.const import LOVELACE_DATA
        frontend.async_remove_panel(hass, URL_PATH)
        data = hass.data.get(LOVELACE_DATA)
        if data is not None:
            data.dashboards.pop(URL_PATH, None)
    except Exception:   # noqa: BLE001
        pass
