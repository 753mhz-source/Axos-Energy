#!/usr/bin/env python3
"""Prognostisera husets last från historik, kalender och utetemperatur.

Fristående från Home Assistant: läser JSON och skriver JSON. Tanken är att HA
senare levererar upp till 365 dagars historik och framtida SMHI-temperaturer.
"""
from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def circular_distance(a: float, b: float, period: float) -> float:
    distance = abs(a - b) % period
    return min(distance, period - distance)


def day_type(moment: datetime) -> str:
    return "weekend" if moment.weekday() >= 5 else "weekday"


def slot_of_day(moment: datetime, slot_minutes: int) -> int:
    return (moment.hour * 60 + moment.minute) // slot_minutes


def quality_label(history_days: int) -> str:
    if history_days < 14:
        return "very_low"
    if history_days < 28:
        return "low"
    if history_days < 84:
        return "medium"
    return "high"


def forecast(payload: dict[str, Any]) -> dict[str, Any]:
    history = payload.get("history", [])
    future = payload.get("future", [])
    if not history or not future:
        raise ValueError("history och future måste innehålla värden")

    slot_minutes = int(payload.get("slot_minutes", 15))
    max_days = min(365, max(1, int(payload.get("max_history_days", 365))))
    if slot_minutes <= 0 or 1440 % slot_minutes:
        raise ValueError("slot_minutes måste dela ett dygn jämnt")

    rows: list[tuple[datetime, float, float | None]] = []
    for index, item in enumerate(history):
        try:
            moment = parse_time(str(item["start"]))
            load_kw = float(item["load_kw"])
            temperature = (None if item.get("temperature_c") is None
                           else float(item["temperature_c"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue                       # en trasig rad hoppas över; resten av historiken används
        if moment.tzinfo is None:
            continue                       # tid utan tidszon går inte att jämföra med resten
        if temperature is not None and not math.isfinite(temperature):
            temperature = None
        if load_kw >= 0 and math.isfinite(load_kw):
            rows.append((moment, load_kw, temperature))
    # Samma ögonblick flera gånger (upprepade anrop) räknas en gång: den senaste raden gäller.
    rows = list({row[0].timestamp(): row for row in rows}.values())
    # Historik efter prognosens början (fel klocka) får inte bli "senast" och tränga undan allt annat.
    starts = []
    for item in future:
        try:
            st = parse_time(str(item["start"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if st.tzinfo is not None:
            starts.append(st)
    if starts:
        limit = min(starts) + timedelta(days=1)    # nuvarande mätning får ligga i prognosens början
        rows = [row for row in rows if row[0] <= limit]
    if not rows:
        raise ValueError("Ingen användbar historik")

    newest = max(row[0] for row in rows)
    rows = [row for row in rows
            if 0 <= (newest - row[0]).total_seconds() / 86400 <= max_days]
    oldest = min(row[0] for row in rows)
    history_days = max(1, math.ceil((newest - oldest).total_seconds() / 86400))
    fallback = median(row[1] for row in rows)
    predictions = []

    for item in future:
        target = parse_time(str(item["start"]))
        target_temp = (None if item.get("temperature_c") is None
                       else float(item["temperature_c"]))
        candidates: list[tuple[float, float]] = []

        for moment, load_kw, temperature in rows:
            # Närliggande klockslag tillåts för att fungera även med kort historik.
            time_delta = circular_distance(
                slot_of_day(target, slot_minutes),
                slot_of_day(moment, slot_minutes),
                1440 / slot_minutes,
            )
            if time_delta > 4:  # högst en timme bort vid 15-minutersdata
                continue
            time_weight = math.exp(-0.65 * time_delta)

            # Med kort historik grupperas vardagar respektive helger. När mer
            # data finns premieras exakt veckodag.
            if history_days < 28:
                calendar_weight = 1.0 if day_type(target) == day_type(moment) else 0.45
            else:
                calendar_weight = 1.0 if target.weekday() == moment.weekday() else (
                    0.55 if day_type(target) == day_type(moment) else 0.18)

            season_delta = circular_distance(
                target.timetuple().tm_yday,
                moment.timetuple().tm_yday,
                365.25,
            )
            season_weight = math.exp(-season_delta / 75.0)
            age_days = max(0.0, (newest - moment).total_seconds() / 86400)
            recency_weight = math.exp(-age_days / 150.0)

            if (target_temp is not None and temperature is not None
                    and math.isfinite(temperature)):
                # Stor betydelse eftersom huset har värmepump och elelement.
                temperature_weight = math.exp(-abs(target_temp - temperature) / 4.0)
            else:
                temperature_weight = 0.7

            weight = (time_weight * calendar_weight * season_weight
                      * recency_weight * temperature_weight)
            if weight > 0.002:
                candidates.append((weight, load_kw))

        candidates.sort(reverse=True)
        selected = candidates[:80]
        total_weight = sum(weight for weight, _ in selected)
        predicted_kw = (sum(weight * load for weight, load in selected) / total_weight
                        if total_weight else fallback)
        predictions.append({
            "start": item["start"],
            "temperature_c": target_temp,
            "load_kw": round(max(0.0, predicted_kw), 3),
            "samples_used": len(selected),
        })

    return {
        "history_days_used": history_days,
        "history_samples_used": len(rows),
        "forecast_quality": quality_label(history_days),
        "method": "temperature_calendar_weighted_neighbors",
        "future": predictions,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, help="JSON med history och future")
    parser.add_argument("--output", type=Path, help="spara prognosen här")
    args = parser.parse_args()
    result = forecast(json.loads(args.input.read_text(encoding="utf-8")))
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
