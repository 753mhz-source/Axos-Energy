"""Lasthistorik och solobservationer för planeraren (etapp 2b).

Prioritet för lasthistorik:
1. Äldre AXOS-datainsamling (live_snapshots.jsonl) om den finns: kvartsmedel, lång historik.
2. Annars Home Assistants egen långtidsstatistik för husets effekt (timmedel).
Allt är feltåligt: saknas underlag räknar planen med nuvarande last, som innan.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .core import planner

_LOGGER = logging.getLogger(__name__)

HISTORY_DAYS = 56


def _start_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return dt_util.as_local(value)
    return dt_util.as_local(dt_util.utc_from_timestamp(float(value)))


def rows_from_statistics(stats: dict[str, list[dict[str, Any]]], load_id: str,
                         ev_id: str | None = None) -> list[dict[str, Any]]:
    """Gör om timmedel från HA:s statistik till rader för lastprognosen (kW).

    Bilens effekt dras bort, så att laddning inte räknas som normal förbrukning.
    """
    ev_by_start: dict[str, float] = {}
    for row in stats.get(ev_id or "", []):
        if row.get("mean") is not None:
            ev_by_start[_start_dt(row["start"]).isoformat()] = max(0.0, float(row["mean"]))
    rows = []
    for row in stats.get(load_id, []):
        if row.get("mean") is None:
            continue
        start = _start_dt(row["start"]).isoformat()
        load = float(row["mean"]) - ev_by_start.get(start, 0.0)
        if load >= 0:
            rows.append({"start": start, "load_kw": round(load, 4)})
    return rows


async def async_statistics_load(hass: HomeAssistant, load_id: str,
                                ev_id: str | None = None) -> list[dict[str, Any]]:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    end = dt_util.utcnow()
    ids = {load_id} | ({ev_id} if ev_id else set())
    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, end - timedelta(days=HISTORY_DAYS), end,
        ids, "hour", {"power": "kW"}, {"mean"})
    return rows_from_statistics(stats, load_id, ev_id)


async def async_load_history(
    hass: HomeAssistant, load_id: str, ev_id: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Returnerar (lasthistorik, solobservationer från äldre AXOS, källa)."""
    legacy = Path(hass.config.path("heos_data", "live_snapshots.jsonl"))
    legacy_loads: list[dict[str, Any]] = []
    legacy_solar: list[dict[str, Any]] = []
    try:
        legacy_loads, legacy_solar = await hass.async_add_executor_job(
            planner.load_legacy_history, legacy)
    except Exception as err:  # noqa: BLE001 - historik får aldrig stoppa planen
        _LOGGER.warning("Kunde inte läsa äldre AXOS-historik: %s", err)
    stat_loads: list[dict[str, Any]] = []
    try:
        stat_loads = await async_statistics_load(hass, load_id, ev_id)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Ingen statistik tillgänglig för lasthistorik: %s", err)
    if len(legacy_loads) >= 7 * 96:
        return legacy_loads, legacy_solar, "äldre AXOS-datainsamling"
    if stat_loads:
        return stat_loads, legacy_solar, "Home Assistants statistik"
    return legacy_loads, legacy_solar, "saknas"
