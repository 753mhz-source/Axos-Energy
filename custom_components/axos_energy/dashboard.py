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


FULL_TEMPLATE = Path(__file__).parent / "dashboard_full.yaml"
# Platshållare i mallen → AXOS egna entiteter (unique_id-ändelse).
UNIQUE = {"AXT_PLAN": "plan", "AXT_CMP": "comparison", "AXT_ELPRIS": "price", "AXT_MONTH": "month",
          "AXT_PERIOD": "view_period", "AXT_FLIK": "view_flik", "AXT_DATE": "view_date",
          "AXT_CONTROL": "control", "AXT_EV_CONTROL": "ev_control"}


MONEY = {"EUR": ("€", "ct"), "GBP": ("£", "p"), "NOK": ("kr", "øre"), "DKK": ("kr", "øre"), "CHF": ("CHF", "Rp"),
         "PLN": ("zł", "gr"), "AUD": ("$", "c"), "USD": ("$", "¢"), "CZK": ("Kč", "hal"), "HUF": ("Ft", "f")}


def money_text(text: str, currency: str | None) -> str:
    """Kronor och öre i en text byts mot valutans tecken och mindre enhet (bara hela ord)."""
    import re
    if not currency or currency == "SEK" or not isinstance(text, str):
        return text
    major, minor = MONEY.get(currency, (currency, f"1/100 {currency}"))
    text = re.sub(r"(?<![^\W\d_])öre(?![^\W\d_])", minor, text)
    return re.sub(r"(?<![^\W\d_])kr(?![^\W\d_])", major, text)


def build_full_config(conf: dict[str, Any], ids: dict[str, str], weather: str | None,
                      phrases: dict[str, str] | None = None, currency: str | None = None) -> dict[str, Any]:
    """Den fullständiga dashboarden (samma som Joakims egen) med kundens entiteter. ids: platshållare → entity_id.
    phrases: svensk text → översättning (för andra språk)."""
    import re
    text = FULL_TEMPLATE.read_text(encoding="utf-8")
    values = dict(ids)
    values["AXT_SOC"] = conf.get(CONF_SOC_ENTITY) or "sensor.axos_saknas"
    values["AXT_WEATHER"] = weather or "weather.saknas"
    # Det som inte finns (till exempel en entitet som inte skapats än) blir ett namn som inte finns, så att korten
    # visar "–" i stället för att gå sönder.
    text = re.sub(r"AXT_[A-Za-z0-9_]+", lambda m: values.get(m.group(0)) or "sensor.axos_saknas", text)
    data = yaml.safe_load(text)
    if phrases:
        # Bara rubriker och namn (aldrig värden som korten jämför med, till exempel periodernas namn).
        def walk(node: Any) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in ("title", "name", "label", "sub") and isinstance(value, str) and value in phrases:
                        node[key] = phrases[value]
                    else:
                        walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(data)
    if currency and currency != "SEK":
        # Enheter och rubriker i diagrammen (texterna i rutorna byts i webbläsaren, se axos-cards.js).
        def money(node: Any) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in ("unit", "text", "title", "name", "label", "sub", "content") and isinstance(value, str):
                        node[key] = money_text(value, currency)
                    else:
                        money(value)
            elif isinstance(node, list):
                for value in node:
                    money(value)
        money(data)
    from .dashboard_cards import to_axos_cards
    return to_axos_cards(data)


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
    cache: dict[str, Any] = {"at": 0.0, "config": None}

    async def build() -> dict[str, Any]:
        """Bygg dashboarden när den öppnas (högst en gång i minuten), så att AXOS egna entiteter och kundens
        tillägg alltid stämmer, även om AXOS startade före dem."""
        import time
        if cache["config"] is not None and time.monotonic() - cache["at"] < 60:
            return cache["config"]
        weather = next((s.entity_id for s in hass.states.async_all("weather")), None)
        config = None
        try:
            ids = _axos_ids(hass, conf)
            from .i18n import dashboard_phrases
            phrases = await hass.async_add_executor_job(dashboard_phrases, hass.config.language)
            config = await hass.async_add_executor_job(build_full_config, conf, ids, weather, phrases,
                                                       str(getattr(hass.config, "currency", "") or "SEK").upper())
            _tell_missing(hass, [])
        except Exception as err:   # noqa: BLE001 - går den fullständiga inte används den enklare
            _LOGGER.warning("Den fullständiga AXOS-dashboarden kunde inte byggas, använder den enklare: %s", err)
            config = None
        if config is None:
            config = await hass.async_add_executor_job(build_config, conf, weather)
        cache["at"], cache["config"] = time.monotonic(), config
        return config

    class AxosDashboard(LovelaceConfig):
        mode = "yaml"

        async def async_get_info(self):
            return {"mode": self.mode}

        async def async_load(self, force: bool) -> dict[str, Any]:
            return await build()

        async def async_json(self, force: bool):
            from homeassistant.helpers.json import json_bytes, json_fragment
            return json_fragment(json_bytes(await build()))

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


def _axos_ids(hass: HomeAssistant, conf: dict[str, Any]) -> dict[str, str]:
    """Platshållare → AXOS egna entity_id, slagna upp på unique_id (fungerar även om kunden döpt om dem)."""
    from homeassistant.helpers import entity_registry as er
    from .const import DOMAIN
    reg = er.async_get(hass)
    by_suffix: dict[str, str] = {}
    for entry in reg.entities.values():
        if entry.platform == DOMAIN and entry.unique_id and "_" in entry.unique_id:
            by_suffix[entry.unique_id.split("_", 1)[1]] = entry.entity_id
    ids = {token: by_suffix.get(suffix, "sensor.axos_saknas") for token, suffix in UNIQUE.items()}
    for suffix, entity_id in by_suffix.items():
        if suffix.startswith("flow_"):
            ids["AXT_F_" + suffix[5:]] = entity_id
        ids["AXT_U_" + suffix] = entity_id      # alla AXOS egna entiteter, även om kunden döpt om dem
    # FoxESS arbetsläge och lägsta nivå visas om de finns (annars visar kortet –).
    for token, name in (("AXT_INV_MODE", "select.foxess_modbus_work_mode"),
                        ("AXT_INV_MINSOC", "number.foxess_modbus_min_soc_on_grid")):
        ids[token] = name if hass.states.get(name) is not None else "sensor.axos_saknas"
    return ids


def _tell_missing(hass: HomeAssistant, missing: list[str]) -> None:
    """Förr behövde den fullständiga dashboarden tillägg från HACS. Nu har AXOS egna kort: ta bort den gamla notisen."""
    from homeassistant.components import persistent_notification
    persistent_notification.async_dismiss(hass, "axos_energy_dashboard_needs")
