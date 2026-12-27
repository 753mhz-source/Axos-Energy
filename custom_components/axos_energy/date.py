"""Datum för dashboarden: vilken dag som visas när perioden är "Datum". Påverkar aldrig styrningen."""
from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AxosViewDate(entry)])


class AxosViewDate(DateEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Datum"
    _attr_icon = "mdi:calendar"

    def __init__(self, entry: ConfigEntry) -> None:
        self._attr_unique_id = f"{entry.entry_id}_view_date"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}
        self._attr_native_value = dt_util.now().date()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state not in (None, "unknown", "unavailable"):
            try:
                self._attr_native_value = date.fromisoformat(last.state)
            except ValueError:
                pass

    async def async_set_value(self, value: date) -> None:
        self._attr_native_value = value
        self.async_write_ha_state()
