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


def _has_area(text: str, area: str) -> bool:
    """Området som eget ord i texten (se3 i "nordpool_se3_price", men inte se3 i "se30")."""
    import re
    return re.search(rf"(^|[^a-z0-9]){re.escape(area.lower())}([^a-z0-9]|$)", text) is not None


AREA_TZ = {"FI": "Europe/Helsinki", "EE": "Europe/Tallinn", "LV": "Europe/Riga", "LT": "Europe/Vilnius",
           "GB": "Europe/London", "UK": "Europe/London"}


def market_day_quarters(day: date, area: str) -> tuple[datetime, datetime, int]:
    """Marknadsdygnets början, slut och antal kvartar i elområdets tidszon (92, 96 eller 100)."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(AREA_TZ.get(str(area)[:2].upper(), "Europe/Stockholm"))
    from datetime import timezone
    nxt = day + timedelta(days=1)
    # Till UTC innan subtraktionen: två tider i samma zon subtraheras annars som väggklocka (alltid 24 h).
    start = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(timezone.utc)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).astimezone(timezone.utc)
    return start, end, int(round((end - start).total_seconds() / 900))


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
    # Det unika id:t ändras aldrig (namnet kan bytas fritt), så det går först. Namnet bara om id:t inte säger något.
    uid = str(getattr(entry, "unique_id", "") or "").lower()
    area = next((a for a in areas if _has_area(uid, str(a))), None)
    if area is None:
        area = next((a for a in areas if _has_area(entity_id.lower(), str(a))), None)
    if area is None and len(areas) > 1:
        # Flera områden och sensorn säger inte vilket: hemmets elområde (ur koordinaterna) om det är ett av dem.
        try:
            from .locale_info import detect
            zone = detect(hass).zone
        except Exception:   # noqa: BLE001
            zone = None
        area = next((a for a in areas if zone and str(a).upper() == zone.upper()), None)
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




class CorePriceSource:
    """Hämtar och minns dagens och morgondagens priser från den officiella integrationen.

    Varje kvart minns för sig (efter verklig tid), per integration, område och valuta. Ett nytt svar läggs ihop med
    det som redan finns, så att ett sämre svar (färre rader, dubbletter, timpriser) aldrig tar bort kända kvartar.
    Ett dygn räknas som komplett först när varje kvart i marknadsdygnet finns (92, 96 eller 100 kvartar beroende på
    sommartid); dessförinnan hämtas det om var femtonde minut. Rader från fel datum används inte.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._days: dict[tuple, dict[float, dict[str, Any]]] = {}
        self._tried: dict[tuple, datetime] = {}
        self._res: dict[tuple, dict[float, float]] = {}   # varje kvarts upplösning i källan (sekunder)
        self._tomorrow_tried: datetime | None = None   # kvar för diagnostiken

    def _currency(self) -> str:
        cur = getattr(getattr(self.hass, "config", None), "currency", None)
        cur = cur.strip().upper() if isinstance(cur, str) else ""
        return cur if len(cur) == 3 and cur.isalpha() else "SEK"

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

    def _merge(self, key: tuple, day: date, area: str, rows: list[dict[str, Any]]) -> None:
        start, end, _ = market_day_quarters(day, area)
        # Rader från ett annat datum används inte. Marginalen tillåter att källan räknar dygnet i en annan tidszon.
        lo, hi = start - timedelta(hours=3), end + timedelta(hours=3)
        known = self._days.setdefault(key, {})
        res = self._res.setdefault(key, {})
        for row in rows:
            st, en = _parse(row.get("start")), _parse(row.get("end"))
            if row.get("end") not in (None, "") and en is None:
                continue        # ett slut som finns men inte går att läsa: kvarten hittas inte på (inte 15 minuter)
            length = (en - st).total_seconds() if st and en else 900.0
            if st and en and (length < 900 or length > 86400 or length % 900):
                continue        # bakvänt eller inte hela kvartar: används inte
            for q in to_quarters([row]):
                t = _parse(q["start"])
                if t is None or not lo <= t < hi:
                    continue
                k = t.timestamp()
                # Ett grövre svar (timme) skriver aldrig över en känd finare kvart.
                if k in known and res.get(k, 900.0) < length:
                    continue
                known[k] = q
                res[k] = length

    def _complete(self, key: tuple, day: date, area: str = "SE3") -> bool:
        """Komplett = varje kvart i marknadsdygnet finns, på exakt rätt tidpunkt (ett dygn förskjutet en kvart, med
        nästa dygns första kvart i stället för det egna, räknas inte)."""
        known = self._days.get(key) or {}
        if not known:
            return False
        from datetime import timezone as _tz
        _, _, n = market_day_quarters(day, area)
        starts = {market_day_quarters(day, area)[0].timestamp(), market_day_quarters(day, "SE3")[0].timestamp(),
                  datetime(day.year, day.month, day.day, tzinfo=_tz.utc).timestamp()}
        # Dygnet får börja vid midnatt i områdets tid, i CET eller i UTC (källor räknar olika), men aldrig någon
        # annanstans: en förskjuten följd räknas inte.
        return any(all(first + 900 * i in known for i in range(n)) for first in starts)

    async def get(self, entity_id: str, vat: float, now: datetime) -> dict[str, list[dict[str, Any]]]:
        """{'today': [...], 'tomorrow': [...]} i kronor per kWh med moms. Saknas morgondagen blir den tom."""
        found = core_nordpool_entry(self.hass, entity_id)
        if found is None:
            raise ValueError("prissensorn hör inte längre till Nord Pool-integrationen (eller området går inte att avgöra)")
        config_entry_id, area = found
        currency = self._currency()
        today = dt_util.as_local(now).date()
        tomorrow = today + timedelta(days=1)
        src = (config_entry_id, str(area), currency)
        self._days = {k: v for k, v in self._days.items() if k[3] >= today}   # gamla dagar behövs inte
        self._tried = {k: v for k, v in self._tried.items() if k[3] >= today}
        self._res = {k: v for k, v in self._res.items() if k[3] >= today}
        for day in (today, tomorrow):
            key = (*src, day)
            if self._complete(key, day, area):
                continue
            tried = self._tried.get(key)
            if tried is not None and abs((now - tried).total_seconds()) < RETRY_TOMORROW.total_seconds():
                continue                    # försökte nyss: vänta en kvart
            self._tried[key] = now
            if day == tomorrow:
                self._tomorrow_tried = now
            self._cur = currency
            try:
                rows = await self._fetch(config_entry_id, area, day)
            except Exception as err:   # noqa: BLE001 - Home Assistant kan ge många sorters fel här
                if day == today and not self._days.get(key):
                    raise ValueError(f"kunde inte hämta dagens priser från Nord Pool: {err}") from err
                _LOGGER.debug("Priser för %s finns inte (än): %s", day, err)
                continue
            self._merge(key, day, area, rows)

        def scaled(day: date) -> list[dict[str, Any]]:
            known = self._days.get((*src, day)) or {}
            return [{**known[k], "value": known[k]["value"] * vat} for k in sorted(known)]

        return {"today": scaled(today), "tomorrow": scaled(tomorrow)}
