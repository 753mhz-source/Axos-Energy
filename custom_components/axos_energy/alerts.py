"""Varningar som ska nå kunden: alltid som notis i Home Assistant, och som pushnotis om kunden valt en notifieringstjänst."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


def notify_services(hass: HomeAssistant) -> list[str]:
    """Alla notify-tjänster (t.ex. mobile_app_min_telefon) som kunden kan välja bland."""
    return sorted(hass.services.async_services().get("notify", {}))


async def async_alert(hass: HomeAssistant, conf: dict[str, Any], title: str, message: str, notification_id: str,
                      urgent: bool = False) -> None:
    persistent_notification.async_create(hass, message, title=title, notification_id=notification_id)
    service = conf.get("notify_service")
    if not service:
        return
    data: dict[str, Any] = {"tag": notification_id}
    if urgent:
        data.update({"ttl": 0, "priority": "high", "push": {"interruption-level": "time-sensitive"}})
    try:
        await hass.services.async_call("notify", str(service).removeprefix("notify."),
                                       {"title": title, "message": message.replace("**", ""), "data": data}, blocking=True)
    except Exception as err:   # noqa: BLE001 - en trasig notifieringstjänst får aldrig stoppa styrningen
        _LOGGER.warning("Kunde inte skicka pushnotis via %s: %s", service, err)
