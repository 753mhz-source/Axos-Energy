"""Knappen "Nollställ jämförelse". Rensar bara jämförelsen mellan styrningarna, inget av det AXOS har lärt sig.
Dashboardens jämförelsekort frågar "Är du säker?" innan den trycks."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AxosResetComparisonButton(hass.data[DOMAIN][entry.entry_id], entry)])


class AxosResetComparisonButton(ButtonEntity):
    _attr_has_entity_name = True
    _attr_name = "Nollställ jämförelse"
    _attr_icon = "mdi:restart"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        self.coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_reset_comparison"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    async def async_press(self) -> None:
        await self.coordinator.async_reset_comparison()
