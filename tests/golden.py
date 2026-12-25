"""Facit: exakta siffror från hela systemet i simulering, för att bevisa att en omskrivning inte ändrar beteendet.

Att alla tester går igenom visar att AXOS håller sina gränser. Den här filen visar mer: att varje simulerat dygn ger
exakt samma kostnad, samma laddning och samma lägen som före ändringen.

    python -m tests.golden write facit.json     # spara facit
    python -m tests.golden check facit.json     # jämför med facit, skriver ut varje avvikelse

Körs inte av pytest (filnamnet börjar inte med test_).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from dataclasses import asdict
from pathlib import Path

os.environ["TZ"] = "Europe/Stockholm"
time.tzset()

from tests.sim_house import make_world, run, run_day  # noqa: E402

SCENARIOS: list[tuple[str, dict, dict]] = []
for seed in (1, 2, 3):
    for season in ("winter", "spring", "summer"):
        for prices in ("swedish", "flat", "negative_midday", "spiky", "rising"):
            SCENARIOS.append((f"{seed}-{season}-{prices}", dict(seed=seed, season=season, prices=prices), {}))
        for weather in ("overcast", "zero", "erratic", "forecast_too_gloomy", "slightly_over", "slightly_under"):
            SCENARIOS.append((f"{seed}-{season}-{weather}", dict(seed=seed, season=season, weather=weather), {}))
for load in ("tiny", "high"):
    SCENARIOS.append((f"last-{load}", dict(seed=4, season="winter", load=load), {}))
for soc0 in (5.0, 100.0):
    SCENARIOS.append((f"start-{int(soc0)}", dict(seed=6, season="winter"), dict(soc0=soc0)))
SCENARIOS.append(("planering-dor", dict(seed=5, season="winter"), dict(fail_plan_after=20)))
SCENARIOS.append(("priser-sent", dict(seed=5, season="winter"), dict(tomorrow_from_q=52)))
SCENARIOS.append(("priser-aldrig", dict(seed=5, season="winter"), dict(tomorrow_from_q=999)))
SCENARIOS.append(("vaxelriktare-tyst", dict(seed=5, season="winter"), dict(driver_fail=(20, 22))))
for window in ((0, 24), (30, 70)):
    SCENARIOS.append((f"ha-nere-{window[0]}-{window[1]}", dict(seed=5, season="winter"), dict(outage=window)))


def _round(value):
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: _round(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_round(v) for v in value]
    return value


def snapshot() -> dict:
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name, world, extra in SCENARIOS:
            seed = world.pop("seed")
            r = run(run_day(make_world(seed, **world), tmp=Path(tmp), **extra))
            world["seed"] = seed
            row = asdict(r)
            row["adjusted"], row["adjusted_baseline"] = r.adjusted, r.adjusted_baseline
            out[name] = _round(row)
    return out


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("write", "check"):
        print(__doc__)
        return 2
    path = Path(sys.argv[2])
    now = snapshot()
    if sys.argv[1] == "write":
        path.write_text(json.dumps(now, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"Facit sparat: {len(now)} dygn i {path}")
        return 0
    facit = json.loads(path.read_text(encoding="utf-8"))
    errors = []
    for name in sorted(set(facit) | set(now)):
        if name not in now or name not in facit:
            errors.append(f"{name}: finns bara i {'facit' if name in facit else 'nu'}")
            continue
        for key in sorted(set(facit[name]) | set(now[name])):
            if facit[name].get(key) != now[name].get(key):
                errors.append(f"{name}.{key}: facit {facit[name].get(key)!r}, nu {now[name].get(key)!r}")
    if errors:
        print(f"{len(errors)} avvikelser:")
        print("\n".join(errors))
        return 1
    print(f"Identiskt: alla {len(now)} dygn ger exakt samma siffror som facit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
