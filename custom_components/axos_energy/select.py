"""Vilken bil laddas? Visas bara när fler än en bil är inställd (t.ex. din och partnerns)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    if len(coordinator.ev_cars()) > 1:
        async_add_entities([AxosEvCarSelect(coordinator, entry)])


class AxosEvCarSelect(CoordinatorEntity[AxosCoordinator], SelectEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Vilken bil laddas"
    _attr_icon = "mdi:car-multiple"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_car"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def options(self) -> list[str]:
        return [car["name"] for car in self.coordinator.ev_cars()]

    @property
    def current_option(self) -> str:
        return self.coordinator.active_car()["name"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in self.options:
            try:
                await self.coordinator.async_set_ev_car(last.state)
            except ServiceValidationError:
                pass

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_ev_car(option)
        self.async_write_ha_state()
