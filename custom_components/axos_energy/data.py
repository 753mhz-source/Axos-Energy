"""Bygger planerarens indata från Home Assistants tillstånd."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

from .prices import to_quarters
from .const import (CONF_EV_ENTITY, CONF_LOAD_ENTITY, CONF_PRICE_ENTITY,
                    CONF_SOC_ENTITY)


def _num(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable", ""):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(value):          # NaN och oändligheter är aldrig riktiga mätvärden
        return None
    unit = str(state.attributes.get("unit_of_measurement", "")).lower()
    return value * 1000 if unit == "mw" else value


def _kw(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Effekt i kW oavsett om sensorn anger W eller kW."""
    value = _num(hass, entity_id)
    if value is None:
        return None
    state = hass.states.get(entity_id)
    unit = str(state.attributes.get("unit_of_measurement") or "").strip().lower()
    if unit == "w":
        return value / 1000
    if unit == "kw":
        return value
    # Ingen eller okänd enhet: ett hushåll ligger på högst några tiotal kW, så ett större tal är watt.
    return value / 1000 if abs(value) > 100 else value


MAX_POWER_KW = 150.0   # allt över detta är ett trasigt mätvärde för ett hushåll


def _sane_kw(value: float | None) -> float | None:
    """Effekt som ett hushåll rimligen kan ha: 0 till 150 kW. Annat räknas som saknat."""
    if value is None or not math.isfinite(value) or value < 0 or value > MAX_POWER_KW:
        return None
    return value


def build_live_input(hass: HomeAssistant, conf: dict[str, Any],
                     prices: dict[str, list] | None = None) -> dict[str, Any]:
    """Samma format som planeraren (core.planner.build_simulation) vill ha."""
    price = hass.states.get(conf[CONF_PRICE_ENTITY])
    attrs = price.attributes if price else {}
    soc = _num(hass, conf[CONF_SOC_ENTITY])
    if soc is not None and not 0 <= soc <= 100:
        soc = None                         # batterinivå utanför 0 till 100 är inte trovärdig
    load = _sane_kw(_kw(hass, conf[CONF_LOAD_ENTITY]))
    if soc is None or load is None:
        raise ValueError("batterinivå eller husets effekt saknas just nu")
    ev = _sane_kw(_kw(hass, conf.get(CONF_EV_ENTITY))) or 0.0
    # Mäts laddboxen utanför husets lastsensor kan bilen vara större än hela "lasten". Då ingår den inte,
    # och ska inte dras bort (annars blir husets last 0).
    base_load = load - ev if ev <= load * 1.05 + 0.1 else load
    return {
        "mode": "simulation",
        "control_writes_enabled": False,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        # Husets last utan bilen, så att laddningen inte räknas som normal förbrukning.
        "measurements": {"soc_pct": soc, "load_kw": max(0.0, base_load),
                         "ev_kw": ev},
        "prices": prices if prices is not None else {
            "today": to_quarters(attrs.get("raw_today")), "tomorrow": to_quarters(attrs.get("raw_tomorrow"))},
        # TODO etapp 2b: solprognos (Forecast.Solar), hämtas från datainsamlingen.
        "solar_forecast": {"watts": {}},
    }
