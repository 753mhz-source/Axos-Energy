"""Strömbrytaren "Styr batteriet": av = AXOS planerar bara (skuggläge), på = AXOS styr växelriktaren."""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.const import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .alerts import async_alert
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

    RESUME_EVERY = timedelta(minutes=1)
    RESUME_TRIES = 15                                    # 15 försök, en minut isär

    _resume_unsub = None
    _resume_left = 0
    _resume_reason: str | None = None

    @property
    def available(self) -> bool:
        # Brytaren ska synas även när planen inte kunde räknas (till exempel utan kontakt med växelriktaren): det är
        # just då dashboarden behöver kunna säga varför.
        return True

    def _contact(self) -> dict[str, Any]:
        watch = getattr(self.coordinator, "_conn_watch", None)
        if watch is not None and getattr(watch, "status", None) == "borta":
            return {"ingen_kontakt": list(watch.problems), "ingen_kontakt_med": list(watch.integrations)}
        return {}

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {**self._attrs(), **self._contact()}

    def _attrs(self) -> dict[str, Any]:
        report = self.coordinator.control_report
        if not report:
            attrs = {"läge": "skuggläge: AXOS planerar men styr inget"}
            if self._resume_unsub:
                attrs["återupptar"] = True
                attrs["väntar_på"] = self._resume_reason
            refused = getattr(self.coordinator, "control_refused", None)
            if refused:
                attrs["kan_inte_styra"] = refused       # varför Styr batteriet senast nekades (visas i dashboarden)
            return attrs
        return {"senaste_åtgärd": report.action, "varför": report.reason, "bilskydd_aktivt": report.ev_active,
                "fel_i_rad": report.failures, "gav_upp": report.gave_up,
                "forsoker_igen": report.resume_at.isoformat() if report.resume_at else None,
                "laddar_inte": self.coordinator.charge_watch.status == "laddar_inte",
                "säkringsskydd_tak_kw": self.coordinator.fuse_guard.cap_kw,
                "säkringsskydd_aktivt": getattr(report, "fuse_limited", False)}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        # "återupptar" betyder att den var på före en tidigare omstart och fortfarande väntade på att få styra.
        if last and (last.state == "on" or last.attributes.get("återupptar")):
            # Efter omstart: slå på igen bara om alla säkerhetskrav stämmer. Vid uppstart är växelriktaren
            # och planen ofta inte klara än, så AXOS försöker igen varje minut i en kvart innan den ger upp.
            self._resume_left = self.RESUME_TRIES
            if not await self._try_resume():
                self._resume_unsub = async_track_time_interval(self.hass, self._resume_tick, self.RESUME_EVERY)
                self.async_on_remove(self._stop_resume)
                self.async_write_ha_state()

    async def _try_resume(self) -> bool:
        try:
            await self.coordinator.async_set_control(True)
        except ServiceValidationError as err:
            self._resume_reason = str(err)
            self.coordinator.control_refused = str(err)
            self._resume_left -= 1
            return False
        self._resume_reason = None
        self.coordinator.control_refused = None
        persistent_notification.async_dismiss(self.hass, "axos_energy_not_resumed")
        return True

    async def _resume_tick(self, _now=None) -> None:
        if await self._try_resume():
            self._stop_resume()
        elif self._resume_left <= 0:
            self._stop_resume()
            # Till telefonen också, inte bara en notis i Home Assistant: annars går batteriet i skuggläge utan att
            # någon märker det (hände 30 dec 2026, en hel förmiddag).
            tr = self.coordinator._tr
            await async_alert(
                self.hass, self.coordinator.conf, tr("⚠️ AXOS styr inte batteriet", "⚠️ AXOS is not controlling the battery"),
                tr(f"AXOS styr inte efter omstarten: {self._resume_reason}\n\nAXOS försökte i "
                   f"{self.RESUME_TRIES} minuter. Slå på Styr batteriet igen när felet är åtgärdat.",
                   f"AXOS did not resume control after the restart: {self._resume_reason}\n\nAXOS tried for "
                   f"{self.RESUME_TRIES} minutes. Switch Control battery on again once the problem is fixed."),
                "axos_energy_not_resumed", urgent=True)
        self.async_write_ha_state()

    def _stop_resume(self) -> None:
        if self._resume_unsub:
            self._resume_unsub()
            self._resume_unsub = None

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._stop_resume()
        try:
            await self.coordinator.async_set_control(True)
        except ServiceValidationError as err:
            # Knappen hoppar tillbaka. Säg varför, även i dashboarden där Home Assistants felruta inte alltid syns.
            self.coordinator.control_refused = str(err)
            tr = self.coordinator._tr
            persistent_notification.async_create(
                self.hass, tr(f"Styr batteriet gick inte att slå på: {err}", f"Control battery could not be switched on: {err}"),
                title=tr("AXOS styr inte", "AXOS is not controlling"), notification_id="axos_energy_refused")
            self.async_write_ha_state()
            raise
        self.coordinator.control_refused = None
        persistent_notification.async_dismiss(self.hass, "axos_energy_refused")
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._stop_resume()                              # användaren stängde av: inga fler försök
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
