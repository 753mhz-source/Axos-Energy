"""När bilen ska vara klar. AXOS planerar laddningen så att den hinner före denna tid."""
from __future__ import annotations

from datetime import time as dtime

from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AxosEvReady(hass.data[DOMAIN][entry.entry_id], entry)])


class AxosEvReady(CoordinatorEntity[AxosCoordinator], TimeEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Bilen ska vara klar"
    _attr_icon = "mdi:clock-check"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_ready"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_value(self) -> dtime:
        return self.coordinator.ev_ready

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state not in ("unknown", "unavailable"):
            try:
                self.coordinator.ev_ready = dtime.fromisoformat(last.state)
            except ValueError:
                pass

    async def async_set_value(self, value: dtime) -> None:
        await self.coordinator.async_set_ev_ready(value)
