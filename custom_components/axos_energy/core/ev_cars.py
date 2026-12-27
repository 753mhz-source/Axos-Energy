"""Flera bilar på en laddbox (t.ex. din och partnerns): varje bil har eget namn, batteri, laddeffekt och nivåsensor.

Ren logik utan Home Assistant. Bil 1 använder de vanliga fälten; bil 2-4 har fälten ev2_*, ev3_*, ev4_*.
"""
from __future__ import annotations

import math
from typing import Any

MAX_CARS = 4


def _num(value: Any, lo: float, hi: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) and lo <= number <= hi else 0.0


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def cars(conf: dict[str, Any]) -> list[dict[str, Any]]:
    """Alla inställda bilar med unika namn. Bil 1 finns alltid; de andra finns om de fått namn, batteri eller sensor."""
    found = [{"index": 0, "name": _text(conf.get("ev_name")) or "Bil 1", "battery_kwh": _num(conf.get("ev_battery_kwh"), 0, 250),
              "max_kw": _num(conf.get("ev_max_kw"), 0, 50), "soc_entity": _text(conf.get("ev_soc_entity")) or None}]
    for n in range(2, MAX_CARS + 1):
        name, kwh = _text(conf.get(f"ev{n}_name")), _num(conf.get(f"ev{n}_battery_kwh"), 0, 250)
        soc = _text(conf.get(f"ev{n}_soc_entity")) or None
        if name or kwh > 0 or soc:
            found.append({"index": n - 1, "name": name or f"Bil {n}", "battery_kwh": kwh,
                          "max_kw": _num(conf.get(f"ev{n}_max_kw"), 0, 50), "soc_entity": soc})
    used: set[str] = set()
    for car in found:                                    # samma namn två gånger: gör dem skilda så att de kan väljas
        name, n = car["name"], car["index"] + 1
        while name.casefold() in used:
            name = f"{car['name']} ({n})"
            n += 1
        car["name"] = name
        used.add(name.casefold())
    return found


def pick(found: list[dict[str, Any]], index: int) -> dict[str, Any]:
    """Vald bil, eller bil 1 om valet inte längre finns (t.ex. efter att en bil tagits bort)."""
    for car in found:
        if car["index"] == index:
            return car
    return found[0]


def by_name(found: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    for car in found:
        if car["name"] == name:
            return car
    return None


def duplicate_soc_sensor(conf: dict[str, Any]) -> bool:
    """Två bilar kan inte dela samma nivåsensor: då visar AXOS fel bils nivå."""
    sensors = [c["soc_entity"] for c in cars(conf) if c["soc_entity"]]
    return len(sensors) != len(set(sensors))
