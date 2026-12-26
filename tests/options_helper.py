"""Hjälp för testerna: gå igenom Konfigurera-menyn (3.5.0) och fyll i värden, som en användare som öppnar varje
avdelning, ändrar det som ska ändras och trycker Skicka. Returnerar första felet eller resultatet av Spara och stäng."""
from __future__ import annotations

import voluptuous as vol
from homeassistant.data_entry_flow import FlowResultType

from custom_components.axos_energy.config_flow import OPTION_MENU


def _fill(result, values: dict) -> dict:
    out = {}
    for marker in result["data_schema"].schema:
        key = str(marker)
        if key in values:
            if values[key] is not None:
                out[key] = values[key]
        elif marker.default is not vol.UNDEFINED:
            out[key] = marker.default()
        elif isinstance(marker, vol.Optional):
            suggested = (marker.description or {}).get("suggested_value")
            if suggested not in (None, "", []):
                out[key] = suggested
    return out


async def set_options(hass, entry_id: str, values: dict, sections: list[str] | None = None):
    flow = hass.config_entries.options
    result = await flow.async_init(entry_id)
    menu = result["menu_options"]
    for section in sections or [s for s in OPTION_MENU if s != "save" and s in menu]:
        result = await flow.async_configure(result["flow_id"], {"next_step_id": section})
        while result["type"] is FlowResultType.FORM:
            filled = _fill(result, values)
            result["data_schema"](filled)
            result = await flow.async_configure(result["flow_id"], filled)
            if result["type"] is FlowResultType.FORM and result.get("errors"):
                return result
        assert result["type"] is FlowResultType.MENU, result
    return await flow.async_configure(result["flow_id"], {"next_step_id": "save"})
