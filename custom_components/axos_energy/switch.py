"""Strömbrytaren "Styr batteriet": av = AXOS planerar bara (skuggläge), på = AXOS styr växelriktaren."""
from __future__ import annotations

from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AxosControlSwitch(coordinator, entry), AxosEvControlSwitch(coordinator, entry), AxosChargeNowSwitch(coordinator, entry),
                        *[AxosShowSwitch(entry, key, name, icon) for key, name, icon in SHOW_SWITCHES
                          if key != "ev_car" or len(coordinator.ev_cars()) > 1]])


class AxosControlSwitch(CoordinatorEntity[AxosCoordinator], SwitchEntity, RestoreEntity):
    _attr_has_entity_name = True
    _attr_name = "Styr batteriet"
    _attr_icon = "mdi:battery-sync"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_control"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def is_on(self) -> bool:
        return self.coordinator.control_on

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        report = self.coordinator.control_report
        if not report:
            return {"läge": "skuggläge: AXOS planerar men styr inget"}
        return {"senaste_åtgärd": report.action, "varför": report.reason, "bilskydd_aktivt": report.ev_active,
                "fel_i_rad": report.failures, "gav_upp": report.gave_up,
                "forsoker_igen": report.resume_at.isoformat() if report.resume_at else None,
                "laddar_inte": self.coordinator.charge_watch.status == "laddar_inte",
                "säkringsskydd_tak_kw": self.coordinator.fuse_guard.cap_kw,
                "säkringsskydd_aktivt": getattr(report, "fuse_limited", False)}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state == "on":
            # Efter omstart: slå på igen bara om alla säkerhetskrav fortfarande stämmer.
            try:
                await self.coordinator.async_set_control(True)
            except ServiceValidationError as err:
                persistent_notification.async_create(
                    self.hass, f"AXOS styr inte efter omstarten: {err}", title="AXOS styr inte",
                    notification_id="axos_energy_not_resumed")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_control(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_control(False)
        self.async_write_ha_state()


class AxosEvControlSwitch(CoordinatorEntity[AxosCoordinator], SwitchEntity, RestoreEntity):
    """Av: AXOS visar bara billaddningsplanen. På: AXOS slår laddboxen av och på efter planen."""
    _attr_has_entity_name = True
    _attr_name = "Styr billaddning"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_control"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def is_on(self) -> bool:
        return self.coordinator.ev_charger is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        charger = self.coordinator.ev_charger
        return {"senaste_åtgärd": charger.last_reason if charger else "av: AXOS visar bara planen"}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state == "on":
            try:
                await self.coordinator.async_set_ev_control(True)
            except ServiceValidationError:
                pass                      # kan inte återupptas just nu: förblir av

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_ev_control(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_ev_control(False)
        self.async_write_ha_state()


class AxosChargeNowSwitch(CoordinatorEntity[AxosCoordinator], SwitchEntity):
    """Ladda bilen direkt: AXOS pausar inte, laddar tills målet är nått (eller i högst 12 timmar)."""
    _attr_has_entity_name = True
    _attr_name = "Ladda bilen direkt"
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_charge_now"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def is_on(self) -> bool:
        return self.coordinator.ev_charge_now_since is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_charge_now(True)
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_charge_now(False)
        self.async_write_ha_state()


# Vad som syns på AXOS-dashboarden. Allt är på som standard; slå av det du inte vill se.
SHOW_SWITCHES = (
    ("plan", "Visa plan", "mdi:chart-timeline-variant"),
    ("ev", "Visa billaddning", "mdi:ev-station"),
    ("compare", "Visa jämförelse", "mdi:scale-balance"),
    ("learn", "Visa vad AXOS lärt sig", "mdi:school"),
    ("ev_charge_now", "Visa bilknapp ladda direkt", "mdi:flash"),
    ("ev_control", "Visa bilknapp styr billaddning", "mdi:ev-station"),
    ("ev_target", "Visa bilknapp standardmål", "mdi:target"),
    ("ev_once", "Visa bilknapp engångsmål", "mdi:flag-checkered"),
    ("ev_ready", "Visa bilknapp klar-tid", "mdi:clock-outline"),
    ("ev_floor", "Visa bilknapp miniminivå", "mdi:battery-low"),
    ("ev_need", "Visa bilknapp behöver ladda", "mdi:battery-charging"),
    ("ev_car", "Visa bilknapp vilken bil", "mdi:car-multiple"),
)


class AxosShowSwitch(SwitchEntity, RestoreEntity):
    """Bara ett val som dashboarden läser. Påverkar inte hur AXOS planerar eller styr."""
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry: ConfigEntry, key: str, name: str, icon: str) -> None:
        self._attr_unique_id = f"{entry.entry_id}_show_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}
        self._on = True

    @property
    def is_on(self) -> bool:
        return self._on

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state == "off":
            self._on = False

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._on = False
        self.async_write_ha_state()
