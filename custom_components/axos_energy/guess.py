"""Gissa rätt sensor åt användaren. Ren logik, utan Home Assistant, så att den går att testa.

En gissning är aldrig bindande: användaren ser den i formuläret och kan ändra.
Principen är att hellre välja en växelriktarsensor (FoxESS) än en kopia eller beräkning,
och aldrig en sensor från EMHASS eller en prognos.
"""
from __future__ import annotations

import re
from typing import Any, Callable

Candidate = tuple[str, dict[str, Any]]  # (entity_id, attributes)

_ALWAYS_EXCLUDE = ("emhass", "forecast", "prognos", "estimated", "_today", "_total",
                   "_daily", "energy", "production_now", "predicted")


def _text(entity_id: str, attrs: dict[str, Any]) -> str:
    return f"{entity_id} {attrs.get('friendly_name', '')}".lower()


def _pick(candidates: list[Candidate], accept: Callable[[str, dict[str, Any], str], bool],
          prefer: Callable[[str], int]) -> str | None:
    best: tuple[int, int, str] | None = None
    for entity_id, attrs in candidates:
        text = _text(entity_id, attrs)
        if any(word in text for word in _ALWAYS_EXCLUDE):
            continue
        if not accept(entity_id, attrs, text):
            continue
        key = (-(prefer(text) + (10 if "foxess" in text else 0)), len(entity_id), entity_id)
        if best is None or key < best:
            best = key
    return best[2] if best else None


def guess_price(candidates: list[Candidate]) -> str | None:
    # Prissensorn känns igen på sina attribut, så "forecast"-ordet ska inte stänga ute den.
    best = None
    for entity_id, attrs in candidates:
        if "raw_today" not in attrs or "emhass" in entity_id.lower():
            continue
        key = (0 if "nord" in entity_id.lower() else 1, len(entity_id), entity_id)
        if best is None or key < best:
            best = key
    return best[2] if best else None


def guess_soc(candidates: list[Candidate]) -> str | None:
    def accept(entity_id, attrs, text):
        if attrs.get("unit_of_measurement") != "%":
            return False
        if any(w in text for w in ("min_soc", "max_soc", "minsoc", "maxsoc", "target", "limit")):
            return False
        if any(w in text for w in CAR_WORDS):
            return False                      # bilens batterinivå är inte husbatteriets
        return "soc" in text or "battery" in text and "level" in text
    return _pick(candidates, accept, lambda t: 5 if "battery" in t else 0)


CAR_WORDS = ("tesla", "volvo", "polestar", "kia", "hyundai", "volkswagen", "vw_", "skoda", "audi", "bmw", "mercedes",
             "renault", "nissan", "leaf", "ford", "mg_", "byd", "peugeot", "cupra", "toyota", "ev_", "_ev", "car_",
             "_car", "vehicle", "bil_", "_bil", "ups", "phone", "telefon", "laptop", "tablet", "watch", "remote",
             "sensor_battery", "zigbee", "lock", "doorbell")


def guess_load(candidates: list[Candidate]) -> str | None:
    def accept(entity_id, attrs, text):
        if attrs.get("device_class") != "power":
            return False
        if any(w in text for w in ("ev_", "charger", "evse", "wallbox", "ct2", "grid", "battery")):
            return False
        return "load" in text or "house" in text
    return _pick(candidates, accept, lambda t: 5 if "load_power" in t or "load power" in t else 0)


def guess_solar(candidates: list[Candidate]) -> str | None:
    def accept(entity_id, attrs, text):
        if attrs.get("device_class") != "power":
            return False
        if re.search(r"pv\s*_?[1-9]", text):  # delsträngar (PV1, PV2 ...) är inte totalen
            return False
        return "pv" in text and "power" in text or "solar" in text and "power" in text
    return _pick(candidates, accept, lambda t: 5 if "pv_power" in t or "pv power" in t else 0)
