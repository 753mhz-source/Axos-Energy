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
        if start.second or start.microsecond or start.minute % 15:
            continue                        # inte på en kvartsgräns: ingen kvart att lägga priset på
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
    area = next((a for a in areas if str(a).lower() in lowered), None)
    if area is None:
        # Bytt namn på sensorn: det unika id:t (som inte ändras) innehåller fortfarande området.
        uid = str(getattr(entry, "unique_id", "") or "").lower()
        area = next((a for a in areas if str(a).lower() in uid), None)
    if area is None:
        if len(areas) > 1:
            return None                     # flera områden och inget sätt att veta vilket: gissa inte
        area = areas[0]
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


COMPLETE_QUARTERS = 92     # ett helt marknadsdygn: minst 23 timmar (dagen när sommartiden börjar har 92 kvartar)


class CorePriceSource:
    """Hämtar och minns dagens och morgondagens priser från den officiella integrationen.

    Ett dygn som saknar kvartar (tomt svar, eller bara en del av dygnet) hämtas om var femtonde minut tills det är
    komplett. Priserna minns per integration, område och valuta, så att ett byte av område aldrig ger gamla priser.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._days: dict[tuple, list[dict[str, Any]]] = {}
        self._tried: dict[tuple, datetime] = {}
        self._tomorrow_tried: datetime | None = None   # kvar för bakåtkompatibilitet (diagnostik)

    def _currency(self) -> str:
        cur = getattr(getattr(self.hass, "config", None), "currency", None)
        return str(cur).upper() if isinstance(cur, str) and len(cur.strip()) == 3 else "SEK"

    async def _fetch(self, config_entry_id: str, area: str, day: date) -> list[dict[str, Any]]:
        currency = getattr(self, "_cur", None) or "SEK"
        response = await self.hass.services.async_call(
            NORDPOOL_DOMAIN, "get_prices_for_date",
            {"config_entry": config_entry_id, "date": day.isoformat(), "areas": [area], "currency": currency},
            blocking=True, return_response=True)
        rows = (response or {}).get(area) if isinstance(response, dict) else None
        out = []
        for row in rows if isinstance(rows, (list, tuple)) else []:
            # En trasig rad hoppas över; resten av dygnets priser gäller ändå.
            try:
                price_mwh = float(row["price"])
                start = row["start"]
            except (KeyError, TypeError, ValueError):
                continue
            if math.isfinite(price_mwh) and _parse(start) is not None:
                out.append({"start": start, "end": row.get("end"), "value": price_mwh / 1000.0})
        return out

    def _complete(self, key: tuple, day: date) -> bool:
        # Marknadens dygn följer elområdets tidszon, inte nödvändigtvis Home Assistants, så det som räknas är antalet
        # olika kvartar, inte exakt vilka klockslag de täcker.
        rows = self._days.get(key)
        if not rows:
            return False
        return len({q["start"] for q in to_quarters(rows)}) >= COMPLETE_QUARTERS

    async def get(self, entity_id: str, vat: float, now: datetime) -> dict[str, list[dict[str, Any]]]:
        """{'today': [...], 'tomorrow': [...]} i kronor per kWh med moms. Saknas morgondagen blir den tom."""
        found = core_nordpool_entry(self.hass, entity_id)
        if found is None:
            raise ValueError("prissensorn hör inte längre till Nord Pool-integrationen")
        config_entry_id, area = found
        currency = self._currency()
        today = dt_util.as_local(now).date()
        tomorrow = today + timedelta(days=1)
        src = (config_entry_id, str(area), currency)
        self._days = {k: v for k, v in self._days.items() if k[3] >= today}   # gamla dagar behövs inte
        self._tried = {k: v for k, v in self._tried.items() if k[3] >= today}

        for day in (today, tomorrow):
            key = (*src, day)
            if self._complete(key, day):
                continue
            tried = self._tried.get(key)
            if key in self._days and tried is not None and abs((now - tried).total_seconds()) < RETRY_TOMORROW.total_seconds():
                continue                    # försökte nyss: vänta en kvart
            if day == tomorrow and tried is not None and abs((now - tried).total_seconds()) < RETRY_TOMORROW.total_seconds():
                continue
            self._tried[key] = now
            if day == tomorrow:
                self._tomorrow_tried = now
            try:
                self._cur = currency
                rows = await self._fetch(config_entry_id, area, day)
            except Exception as err:   # noqa: BLE001 - Home Assistant kan ge många sorters fel här
                if day == today and key not in self._days:
                    raise ValueError(f"kunde inte hämta dagens priser från Nord Pool: {err}") from err
                _LOGGER.debug("Priser för %s finns inte (än): %s", day, err)
                continue
            old = self._days.get(key) or []
            # Behåll det som var känt om ett nytt svar är sämre (färre rader) än det gamla.
            if rows and len(rows) >= len(old):
                self._days[key] = rows
            elif day == today and key not in self._days:
                self._days[key] = rows

        def scaled(day: date) -> list[dict[str, Any]]:
            return to_quarters([{**r, "value": r["value"] * vat} for r in self._days.get((*src, day), [])])

        return {"today": scaled(today), "tomorrow": scaled(tomorrow)}
