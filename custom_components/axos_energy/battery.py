"""Hämta batteriets uppgifter från växelriktarens entiteter. Ren logik, utan Home Assistant.

Det som inte går att läsa ut lämnas utanför resultatet; formuläret säger då att användaren måste ange det själv.
Max effekt räknas ur högsta tillåtna ström och batterispänningen, med 10 % marginal (skonsamt, som vi kör hemma).
"""
from __future__ import annotations

import math
from typing import Any

Entity = tuple[str, dict[str, Any], str]  # (entity_id, attributes, state)

_NOT_CAPACITY = ("today", "total", "charge", "discharge", "daily", "power", "energy", "emhass", "forecast")


def _num(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value else None


def _blob(entity_id: str, attrs: dict[str, Any]) -> str:
    return f"{entity_id} {attrs.get('friendly_name', '')}".lower()


def _first(entities: list[Entity], accept) -> tuple[str, float] | None:
    best = None
    for entity_id, attrs, state in entities:
        value = _num(state)
        if value is None:
            continue
        text = _blob(entity_id, attrs)
        if accept(entity_id, attrs, text, value):
            key = (0 if "foxess" in text else 1, len(entity_id), entity_id)
            if best is None or key < best[0]:
                best = (key, entity_id, value)
    return (best[1], best[2]) if best else None


def detect_battery(entities: list[Entity], safety: float = 0.9) -> dict[str, Any]:
    found: dict[str, Any] = {}
    sources: dict[str, str] = {}

    def capacity(entity_id, attrs, text, value):
        unit = str(attrs.get("unit_of_measurement", "")).lower()
        if "capacity" not in text or any(w in text for w in _NOT_CAPACITY):
            return False
        return unit in ("kwh", "wh") and 0.5 <= (value / 1000 if unit == "wh" else value) <= 200
    hit = _first(entities, capacity)
    if hit:
        unit = str(next(a for e, a, _ in entities if e == hit[0]).get("unit_of_measurement", "")).lower()
        found["capacity_kwh"] = round(hit[1] / 1000 if unit == "wh" else hit[1], 2)
        sources["capacity_kwh"] = hit[0]

    # Lägsta nivå hämtas medvetet INTE: "Min SoC on grid" (och liknande) är en inställning som styrningen
    # ändrar hela tiden (hold = nuvarande nivå), alltså inte batteriets riktiga golv. Standardvärdet 10 % gäller.
    hit = _first(entities, lambda e, a, t, v: e.lower().endswith("_max_soc") and "emhass" not in t and 50 <= v <= 100)
    if hit:
        found["soc_max_pct"] = hit[1]
        sources["soc_max_pct"] = hit[0]

    voltage = _first(entities, lambda e, a, t, v: str(a.get("unit_of_measurement", "")) == "V"
                     and "batvolt" in e.lower() + t.replace(" ", "") and "inv" not in e.lower() and v > 20)
    if voltage is None:
        voltage = _first(entities, lambda e, a, t, v: str(a.get("unit_of_measurement", "")) == "V"
                         and "battery" in t and "voltage" in t and v > 20)
    amps = [hit for hit in (
        _first(entities, lambda e, a, t, v, w=word: e.startswith("number.") and w in e.lower() and 0 < v <= 500)
        for word in ("max_discharge_current", "max_charge_current")) if hit]
    if voltage and amps:
        limit_amps = min(hit[1] for hit in amps)
        found["max_power_kw"] = math.floor(limit_amps * voltage[1] / 1000 * safety * 2) / 2
        sources["max_power_kw"] = f"{limit_amps:g} A × {voltage[1]:g} V × {safety:g}"
    found["sources"] = sources
    return found
