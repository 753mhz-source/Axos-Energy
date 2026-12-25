"""Hur mycket bilen behöver ladda (kWh). 0 betyder att AXOS inte planerar eller rör något för bilen."""
from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AxosEvNeed(c, entry), AxosEvTarget(c, entry), AxosEvOnce(c, entry), AxosEvFloor(c, entry)])


class AxosEvNeed(CoordinatorEntity[AxosCoordinator], RestoreNumber):
    _attr_has_entity_name = True
    _attr_name = "Bilen behöver ladda"
    _attr_icon = "mdi:car-electric"
    _attr_native_min_value = 0
    _attr_native_max_value = 150
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = "kWh"
    _attr_mode = NumberMode.BOX

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_need"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_value(self) -> float:
        return round(self.coordinator.ev_need_kwh, 1)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value:
            self.coordinator.ev_need_kwh = float(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_ev_need(value)


class _PctNumber(CoordinatorEntity[AxosCoordinator], RestoreNumber):
    _attr_has_entity_name = True
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 5
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.BOX
    _suffix = ""

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_{self._suffix}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}


class AxosEvTarget(_PctNumber):
    """Standardmålet: så full ska bilen vara varje dag vid klar-tiden (t.ex. 80 %)."""
    _attr_name = "Bilens standardmål"
    _attr_icon = "mdi:battery-charging-80"
    _suffix = "ev_target"

    @property
    def native_value(self) -> float:
        return self.coordinator.ev_target_pct

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self.coordinator.ev_target_pct = float(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_ev_target(value)


class AxosEvOnce(_PctNumber):
    """Engångsmål, till exempel 100 % till sommarstugan. Gäller bara en gång och nollas när klar-tiden passerat. 0 = inget."""
    _attr_name = "Bilens engångsmål"
    _attr_icon = "mdi:battery-charging-100"
    _suffix = "ev_once"

    @property
    def native_value(self) -> float:
        return self.coordinator.ev_once_pct

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_ev_once(pct=value)


class AxosEvFloor(_PctNumber):
    """Miniminivå: är bilen under den laddar AXOS direkt, utan att vänta på billigare tid. 0 = av."""
    _attr_name = "Bilens miniminivå (laddas direkt)"
    _attr_icon = "mdi:battery-alert"
    _suffix = "ev_floor"

    @property
    def native_value(self) -> float:
        return self.coordinator.ev_floor_pct

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last and last.native_value is not None:
            self.coordinator.ev_floor_pct = float(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_ev_floor(value)
