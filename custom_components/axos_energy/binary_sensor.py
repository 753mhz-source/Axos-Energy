"""Problemflagga för bilen: PÅ när bilen inte planeras bli full, inte hinner, eller inte laddar. För automationer och notiser."""
from __future__ import annotations

from datetime import datetime as _dt

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    async_add_entities([AxosEvProblem(hass.data[DOMAIN][entry.entry_id], entry)])


class AxosEvProblem(CoordinatorEntity[AxosCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Billaddning problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_problem"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    def _summary(self) -> dict:
        return self.coordinator.ev_summary(_dt.now().astimezone())

    @property
    def is_on(self) -> bool:
        s = self._summary()
        return bool(s["problem"] and s["commitment"])

    @property
    def extra_state_attributes(self) -> dict:
        return {"förklaring": self._summary()["reason"]}
