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
    entities = [AxosViewSelect(entry, "period", "Period", "mdi:calendar-range", PERIODS),
                AxosViewSelect(entry, "flik", "Flik", "mdi:tab", TABS)]
    if len(coordinator.ev_cars()) > 1:
        entities.append(AxosEvCarSelect(coordinator, entry))
    async_add_entities(entities)


# Dashboardens val (vilken period och vilken flik som visas). Värdena är nycklar som dashboarden läser; texten på
# knapparna översätts i dashboarden.
PERIODS = ["Idag", "Igår", "Datum", "Vecka", "Månad", "3 mån", "6 mån", "1 år", "Från start"]
TABS = ["Översikt", "Elpris", "Batteri", "Ekonomi"]


class AxosViewSelect(SelectEntity, RestoreEntity):
    """Ett val som bara styr vad dashboarden visar. Påverkar aldrig styrningen."""
    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, key: str, name: str, icon: str, options: list[str]) -> None:
        self._attr_name, self._attr_icon, self._attr_options = name, icon, options
        self._attr_current_option = options[0]
        self._attr_unique_id = f"{entry.entry_id}_view_{key}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state in self._attr_options:
            self._attr_current_option = last.state

    async def async_select_option(self, option: str) -> None:
        self._attr_current_option = option
        self.async_write_ha_state()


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
