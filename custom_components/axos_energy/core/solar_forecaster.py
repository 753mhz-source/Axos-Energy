#!/usr/bin/env python3
"""Självlärande korrigering av Forecast.Solar för AXOS.

Programmet lagrar högst 365 dygn med prognostiserad och verklig soleffekt,
lägger större vikt vid relevanta och nya observationer och skriver en
korrigerad solprognos som kan skickas direkt till battery_optimizer.py.

Historikfilen skrivs atomiskt. Observationer som gjorts under aktiv
solbegränsning ska märkas med ``curtailed: true`` och används då inte för
inlärning, eftersom den uppmätta produktionen inte visar solpotentialen.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


STATE_VERSION = 1
_LOGGER = logging.getLogger(__name__)
DEFAULT_MAX_HISTORY_DAYS = 365
MIN_FORECAST_KW = 0.10
MIN_FACTOR = 0.25
MAX_FACTOR = 2.50


def parse_time(value: Any) -> datetime:
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("tidsstämplar måste innehålla tidszon")
    return moment


def number(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} måste vara ett tal") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} måste vara ändligt")
    return result


def circular_distance(a: float, b: float, period: float) -> float:
    distance = abs(a - b) % period
    return min(distance, period - distance)


def load_state(path: Path) -> list[dict[str, Any]]:
    """Läs solhistoriken. En trasig eller okänd fil får aldrig stoppa planeringen: den döps om till
    *.trasig (så att den finns kvar att titta på) och solinlärningen börjar om."""
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
            raise ValueError("okänd version på solhistorikfilen")
        observations = payload.get("observations")
        if not isinstance(observations, list):
            raise ValueError("solhistoriken saknar observationslista")
    except (ValueError, OSError) as err:      # json.JSONDecodeError är en ValueError
        _LOGGER.warning("Solhistoriken gick inte att läsa (%s). Den sparas som %s.trasig och inlärningen börjar om.",
                        err, path.name)
        try:
            path.replace(path.with_name(path.name + ".trasig"))
        except OSError:
            pass
        return []
    return observations


def normalize_observation(item: dict[str, Any], index: int) -> dict[str, Any]:
    start = parse_time(item.get("start"))
    forecast = number(item.get("forecast_kw"), f"observations[{index}].forecast_kw")
    actual = number(item.get("actual_kw"), f"observations[{index}].actual_kw")
    if forecast < 0 or actual < 0:
        raise ValueError("prognos och verklig soleffekt får inte vara negativa")
    return {
        "start": start.isoformat(),
        "forecast_kw": forecast,
        "actual_kw": actual,
        "curtailed": bool(item.get("curtailed", False)),
        "valid": bool(item.get("valid", True)),
    }


def merge_and_prune(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    max_days: int,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for index, item in enumerate([*existing, *incoming]):
        if not isinstance(item, dict):
            continue                                  # en trasig punkt kastas, resten används
        try:
            normalized = normalize_observation(item, index)
        except (ValueError, TypeError):
            continue
        try:
            key = parse_time(normalized["start"]).astimezone(timezone.utc).isoformat()
        except (ValueError, TypeError, AttributeError):
            continue
        merged[key] = normalized              # samma ögonblick i olika tidszoner är samma kvart: den senaste gäller
    if not merged:
        return []
    # En punkt långt fram i tiden (fel klocka) får varken styra gallringen eller sparas.
    limit = datetime.now(timezone.utc) + timedelta(days=2)
    merged = {k: v for k, v in merged.items() if parse_time(v["start"]) <= limit}
    if not merged:
        return []
    newest = max(parse_time(item["start"]) for item in merged.values())
    cutoff = newest - timedelta(days=max_days)
    kept = [item for item in merged.values() if parse_time(item["start"]) >= cutoff]
    return sorted(kept, key=lambda item: parse_time(item["start"]))


def save_state(path: Path, observations: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": STATE_VERSION,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "observations": observations,
    }
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def quality_label(samples: int, history_days: int) -> str:
    if samples < 48 or history_days < 3:
        return "very_low"
    if samples < 192 or history_days < 14:
        return "low"
    if samples < 672 or history_days < 42:
        return "medium"
    return "high"


def correction_for(
    target: datetime,
    raw_kw: float,
    observations: list[dict[str, Any]],
) -> tuple[float, int, float]:
    if raw_kw < MIN_FORECAST_KW:
        return 1.0, 0, 0.0

    candidates: list[tuple[float, float, float]] = []
    latest = max((parse_time(item["start"]) for item in observations), default=target)
    target_minute = target.hour * 60 + target.minute

    for item in observations:
        if not item.get("valid", True) or item.get("curtailed", False):
            continue
        forecast = float(item["forecast_kw"])
        actual = float(item["actual_kw"])
        if forecast < MIN_FORECAST_KW:
            continue
        moment = parse_time(item["start"])
        minute = moment.hour * 60 + moment.minute
        time_delta_hours = circular_distance(target_minute, minute, 1440) / 60
        if time_delta_hours > 3:
            continue

        season_delta = circular_distance(
            target.timetuple().tm_yday, moment.timetuple().tm_yday, 365.25
        )
        age_days = max(0.0, (latest - moment).total_seconds() / 86400)
        magnitude_delta = abs(math.log((forecast + 0.10) / (raw_kw + 0.10)))

        weight = (
            math.exp(-time_delta_hours / 1.25)
            * math.exp(-season_delta / 65.0)
            * math.exp(-age_days / 150.0)
            * math.exp(-magnitude_delta / 0.90)
        )
        if weight > 0.003:
            candidates.append((weight, forecast, actual))

    candidates.sort(reverse=True)
    selected = candidates[:160]
    total_weight = sum(weight for weight, _, _ in selected)
    if total_weight <= 0:
        return 1.0, 0, 0.0

    weighted_forecast = sum(weight * forecast for weight, forecast, _ in selected)
    weighted_actual = sum(weight * actual for weight, _, actual in selected)
    raw_factor = weighted_actual / weighted_forecast if weighted_forecast else 1.0

    # Krymp mot 1,0 när underlaget är litet så några molniga kvartar inte
    # omedelbart skriver om hela solprognosen.
    confidence = total_weight / (total_weight + 10.0)
    factor = 1.0 + confidence * (raw_factor - 1.0)
    return min(MAX_FACTOR, max(MIN_FACTOR, factor)), len(selected), confidence


def calibrate(payload: dict[str, Any], state_path: Path) -> dict[str, Any]:
    incoming = payload.get("observations", [])
    future = payload.get("future", [])
    if not isinstance(incoming, list) or not isinstance(future, list):
        raise ValueError("observations och future måste vara listor")

    # Lagringstiden är avsiktligt låst. Ett tillfälligt felvärde från Home
    # Assistant får aldrig kapa den beständiga historiken permanent.
    if "max_history_days" in payload:
        requested_days = int(payload["max_history_days"])
        if requested_days != DEFAULT_MAX_HISTORY_DAYS:
            raise ValueError(
                "max_history_days är låst till 365 för att skydda solhistoriken"
            )
    max_days = DEFAULT_MAX_HISTORY_DAYS

    observations = merge_and_prune(load_state(state_path), incoming, max_days)
    save_state(state_path, observations)

    usable = [item for item in observations
              if item.get("valid", True) and not item.get("curtailed", False)
              and float(item["forecast_kw"]) >= MIN_FORECAST_KW]
    if observations:
        first = parse_time(observations[0]["start"])
        last = parse_time(observations[-1]["start"])
        history_days = max(1, math.ceil((last - first).total_seconds() / 86400))
    else:
        history_days = 0

    corrected = []
    for index, item in enumerate(future):
        if not isinstance(item, dict):
            raise ValueError(f"future[{index}] måste vara ett objekt")
        start = parse_time(item.get("start"))
        raw_kw = number(item.get("forecast_kw"), f"future[{index}].forecast_kw")
        if raw_kw < 0:
            raise ValueError("framtida solprognos får inte vara negativ")
        factor, samples, confidence = correction_for(start, raw_kw, observations)
        corrected.append({
            "start": start.isoformat(),
            "forecast_raw_kw": round(raw_kw, 4),
            "correction_factor": round(factor, 4),
            "solar_kw": round(max(0.0, raw_kw * factor), 4),
            "samples_used": samples,
            "confidence": round(confidence, 4),
        })

    return {
        "status": "ok",
        "history_days_used": history_days,
        "history_samples_stored": len(observations),
        "history_samples_usable": len(usable),
        "forecast_quality": quality_label(len(usable), history_days),
        "max_history_days": max_days,
        "future": corrected,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, help="JSON med observations och future")
    parser.add_argument("--state", type=Path, required=True,
                        help="beständig JSON-fil för högst 365 dygns solhistorik")
    parser.add_argument("--output", type=Path, help="spara resultatet här")
    args = parser.parse_args()
    payload = json.loads(args.input.read_text(encoding="utf-8"))
    result = calibrate(payload, args.state)
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Kort, maskinläsbart fel för Home Assistant. Ingen traceback ska fylla
        # loggen; exitkod 1 talar fortfarande om att körningen misslyckades.
        error = {
            "status": "error",
            "error_type": type(exc).__name__,
            "error": str(exc),
        }
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from None
