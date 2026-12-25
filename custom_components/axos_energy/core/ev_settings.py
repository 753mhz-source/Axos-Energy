"""Personliga laddinställningar för bilen. Ren logik utan Home Assistant, så att den kan testas hårt.

Alla regler här är MJUKA: de styr bort laddningen från dyra eller olämpliga kvartar, men bilen ska ändå hinna bli klar.
Behövs de förbjudna kvartarna för att nå målet i tid används de, och AXOS säger det i klartext. Bilen får aldrig bli
stående halvladdad för att ett pris- eller tidsönskemål sade nej.
"""
from __future__ import annotations

import math
from datetime import datetime, time as dtime, timedelta
from typing import Any

# Så mycket (kr/kWh) "kostar" det i planeringen att ladda i en kvart kunden helst vill undvika. Högre än alla verkliga
# priser men lägre än straffet för en bil som inte blir full (50 kr/kWh i optimeraren), så regeln viker bara vid nöd.
AVOID_PENALTY_SEK_KWH = 5.0
DEFAULT_MARGIN_MIN = 30.0
MAX_MARGIN_MIN = 360.0


def parse_clock(value: Any) -> dtime | None:
    """"HH:MM" eller "HH:MM:SS" (så skickar Home Assistants tidväljare) eller ett time-objekt. Annars None."""
    if isinstance(value, dtime):
        return value.replace(second=0, microsecond=0, tzinfo=None)
    if not isinstance(value, str):
        return None
    try:
        parts = [int(p) for p in value.strip().split(":")]
    except ValueError:
        return None
    if len(parts) not in (2, 3) or not (0 <= parts[0] <= 23 and 0 <= parts[1] <= 59):
        return None
    return dtime(parts[0], parts[1])


def _minutes(t: dtime) -> int:
    return t.hour * 60 + t.minute


def in_window(minute_of_day: int, start_min: int, end_min: int) -> bool:
    """Ligger klockslaget i fönstret [start, slut)? Fönster över midnatt (22:00-06:00) hanteras. start == slut: alltid."""
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= minute_of_day < end_min
    return minute_of_day >= start_min or minute_of_day < end_min


def margin_minutes(conf: dict[str, Any]) -> float:
    """Extra marginal före klar-tiden (minuter). Ogiltigt eller utanför 0-360 ger standardvärdet / närmaste gräns."""
    try:
        value = float(conf.get("ev_margin_min", DEFAULT_MARGIN_MIN))
    except (TypeError, ValueError):
        return DEFAULT_MARGIN_MIN
    if not math.isfinite(value):
        return DEFAULT_MARGIN_MIN
    return min(MAX_MARGIN_MIN, max(0.0, value))


def rules(conf: dict[str, Any], tz_name: str) -> dict[str, Any] | None:
    """Kundens pris- och tidsregler som planeraren förstår, eller None om inga är på."""
    out: dict[str, Any] = {"tz": tz_name}
    try:
        price = float(conf.get("ev_max_price") or 0.0)
    except (TypeError, ValueError):
        price = 0.0
    if math.isfinite(price) and price > 0:
        out["max_price"] = price
    if conf.get("ev_window_on"):
        start, end = parse_clock(conf.get("ev_window_start")), parse_clock(conf.get("ev_window_end"))
        if start is not None and end is not None and start != end:
            out["window"] = {"start_min": _minutes(start), "end_min": _minutes(end)}
    if conf.get("ev_solar_only"):
        try:
            min_kw = float(conf.get("ev_solar_min_kw") or 1.4)
        except (TypeError, ValueError):
            min_kw = 1.4
        out["solar_min_kw"] = min_kw if math.isfinite(min_kw) and min_kw > 0 else 1.4
    return out if ("max_price" in out or "window" in out or "solar_min_kw" in out) else None


def slot_avoided(local_start: datetime, buy_price: float, spec: dict[str, Any] | None,
                 surplus_kw: float | None = None) -> bool:
    """Vill kunden helst slippa ladda i den här kvarten? (för dyr, utanför tillåtna timmar, eller för lite solöverskott)"""
    if not isinstance(spec, dict):
        return False
    min_kw = spec.get("solar_min_kw")
    if isinstance(min_kw, (int, float)) and math.isfinite(min_kw) and min_kw > 0:
        if surplus_kw is None or not math.isfinite(surplus_kw) or surplus_kw < min_kw:
            return True
    max_price = spec.get("max_price")
    if isinstance(max_price, (int, float)) and math.isfinite(max_price) and max_price > 0 and buy_price > max_price:
        return True
    window = spec.get("window")
    if isinstance(window, dict):
        try:
            if not in_window(local_start.hour * 60 + local_start.minute, int(window["start_min"]), int(window["end_min"])):
                return True
        except (KeyError, TypeError, ValueError):
            return False
    return False


def ready_by(now: datetime, weekday_time: dtime, weekend_time: dtime | None) -> datetime:
    """Nästa klar-tid efter now. Faller klar-tiden på en lördag eller söndag gäller helgtiden (om den är satt)."""
    for offset in range(0, 9):
        day = now + timedelta(days=offset)
        t = weekend_time if (weekend_time is not None and day.weekday() >= 5) else weekday_time
        candidate = day.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if candidate > now:
            return candidate
    return now + timedelta(days=1)          # kan inte inträffa: någon dag inom 9 ger alltid en framtida tid


def weekend_time(conf: dict[str, Any]) -> dtime | None:
    return parse_clock(conf.get("ev_ready_weekend")) if conf.get("ev_weekend_on") else None
