"""Elpriser från två sorters Nord Pool-integrationer i Home Assistant.

1. HACS-integrationen (custom-components/nordpool): sensorn har attributen raw_today och raw_tomorrow.
2. Den officiella Nord Pool-integrationen i Home Assistant: sensorerna visar bara nuvarande pris, så AXOS hämtar
   dagens och morgondagens priser med åtgärden nordpool.get_prices_for_date. Priserna där är i valuta per MWh
   utan moms, och AXOS gör om dem till kronor per kWh med moms, som planeraren vill ha dem.

Planeraren vill ha rader för varje kvart. Har källan timpriser delas de upp i kvartar.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)

NORDPOOL_DOMAIN = "nordpool"
QUARTER = timedelta(minutes=15)
RETRY_TOMORROW = timedelta(minutes=15)


def _parse(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def to_quarters(rows: Any) -> list[dict[str, Any]]:
    """Gör om prisrader (start, valfri end, value) till kvartsrader. Rader som inte går att tolka hoppas över."""
    out: list[dict[str, Any]] = []
    if not isinstance(rows, (list, tuple)):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = _parse(row.get("start"))
        try:
            value = float(row.get("value"))
        except (TypeError, ValueError):
            continue
        if start is None or not math.isfinite(value):
            continue
        end = _parse(row.get("end"))
        length = (end - start) if end else QUARTER
        # Rimlig längd: en hel multipel av en kvart, högst ett dygn. Annars räknas raden som en kvart.
        if not (QUARTER <= length <= timedelta(days=1)) or length % QUARTER:
            length = QUARTER
        for i in range(int(length / QUARTER)):
            slot = start + i * QUARTER
            out.append({"start": slot.isoformat(), "end": (slot + QUARTER).isoformat(), "value": value})
    return out


def core_nordpool_entry(hass: HomeAssistant, entity_id: str | None) -> tuple[str, str] | None:
    """(config entry-id, område) om sensorn hör till den officiella Nord Pool-integrationen, annars None."""
    if not entity_id:
        return None
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None or entry.platform != NORDPOOL_DOMAIN or not entry.config_entry_id:
        return None
    config_entry = hass.config_entries.async_get_entry(entry.config_entry_id)
    areas = list((config_entry.data.get("areas") if config_entry else None) or [])
    if not areas:
        return None
    lowered = entity_id.lower()
    area = next((a for a in areas if str(a).lower() in lowered), areas[0])
    return entry.config_entry_id, str(area)


def guess_core_price(hass: HomeAssistant) -> str | None:
    """Gissa prissensor hos den officiella Nord Pool-integrationen: 'current price'."""
    best = None
    for entry in er.async_get(hass).entities.values():
        if entry.platform != NORDPOOL_DOMAIN or entry.domain != "sensor" or entry.disabled:
            continue
        key = (0 if "current" in entry.entity_id or "current_price" in (entry.translation_key or "") else 1,
               len(entry.entity_id), entry.entity_id)
        if best is None or key < best:
            best = key
    return best[2] if best else None


class CorePriceSource:
    """Hämtar och minns dagens och morgondagens priser från den officiella integrationen."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._days: dict[date, list[dict[str, Any]]] = {}
        self._tomorrow_tried: datetime | None = None

    async def _fetch(self, config_entry_id: str, area: str, day: date) -> list[dict[str, Any]]:
        response = await self.hass.services.async_call(
            NORDPOOL_DOMAIN, "get_prices_for_date",
            {"config_entry": config_entry_id, "date": day.isoformat(), "areas": [area], "currency": "SEK"},
            blocking=True, return_response=True)
        rows = (response or {}).get(area) or []
        out = []
        for row in rows:
            try:
                price_mwh = float(row["price"])
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(price_mwh):
                out.append({"start": row["start"], "end": row.get("end"), "value": price_mwh / 1000.0})
        return out

    async def get(self, entity_id: str, vat: float, now: datetime) -> dict[str, list[dict[str, Any]]]:
        """{'today': [...], 'tomorrow': [...]} i kronor per kWh med moms. Saknas morgondagen blir den tom."""
        found = core_nordpool_entry(self.hass, entity_id)
        if found is None:
            raise ValueError("prissensorn hör inte längre till Nord Pool-integrationen")
        config_entry_id, area = found
        today = dt_util.as_local(now).date()
        tomorrow = today + timedelta(days=1)
        self._days = {d: v for d, v in self._days.items() if d >= today}   # gamla dagar behövs inte
        if today not in self._days:
            try:
                self._days[today] = await self._fetch(config_entry_id, area, today)
            except Exception as err:   # noqa: BLE001 - Home Assistant kan ge många sorters fel här
                raise ValueError(f"kunde inte hämta dagens priser från Nord Pool: {err}") from err
        if tomorrow not in self._days and (
                self._tomorrow_tried is None or now - self._tomorrow_tried >= RETRY_TOMORROW):
            self._tomorrow_tried = now
            try:
                rows = await self._fetch(config_entry_id, area, tomorrow)
                if rows:
                    self._days[tomorrow] = rows
            except Exception as err:   # noqa: BLE001 - morgondagens priser kommer vid ~13, innan dess är fel väntat
                _LOGGER.debug("Morgondagens priser finns inte än: %s", err)

        def scaled(day: date) -> list[dict[str, Any]]:
            return to_quarters([{**r, "value": r["value"] * vat} for r in self._days.get(day, [])])

        return {"today": scaled(today), "tomorrow": scaled(tomorrow)}
