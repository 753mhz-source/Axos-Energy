"""Engångsmålets klar-tid: när bilen ska vara klar den enda gången (t.ex. imorgon 16:00)."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AxosEvOnceReady(hass.data[DOMAIN][entry.entry_id], entry)])


class AxosEvOnceReady(CoordinatorEntity[AxosCoordinator], DateTimeEntity):
    _attr_has_entity_name = True
    _attr_name = "Bilens engångsmål klart senast"
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_once_ready"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.ev_once_ready

    async def async_set_value(self, value: datetime) -> None:
        await self.coordinator.async_set_ev_once(ready=value)
