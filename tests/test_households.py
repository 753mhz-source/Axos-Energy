"""Testmatris: planen ska vara rimlig för ALLA typer av hushåll, inte bara för ett.

Varje profil är ett påhittat hushåll (litet/stort batteri, svag/stark växelriktare, andra
nivågränser, hög/låg last, med/utan sol, platt pris, negativa priser). För alla gäller samma
regler: batterinivån håller sig inom kundens gränser, effekten överskrider aldrig maxeffekten
och planen täcker hela dygnet. Hittas ett fel här är det ett fel som en riktig kund hade fått.
"""
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.axos_energy.core import planner

TZ = ZoneInfo("Europe/Stockholm")
START = datetime(2026, 6, 20, 0, 0, tzinfo=TZ)
NOW = datetime(2026, 6, 20, 0, 7, tzinfo=TZ)

PROFILES = {
    "litet_batteri": {"battery_capacity_kwh": 5.0, "max_battery_power_kw": 2.5},
    "stort_batteri": {"battery_capacity_kwh": 30.0, "max_battery_power_kw": 12.0},
    "svag_vaxelriktare": {"battery_capacity_kwh": 15.0, "max_battery_power_kw": 1.5},
    "egna_nivagranser": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0,
                         "soc_min_pct": 25.0, "soc_max_pct": 85.0},
    "hog_last": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_load": 6.0},
    "lag_last": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_load": 0.2},
    "stor_solanlaggning": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_solar_w": 12000},
    "ingen_sol": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_solar_w": 0},
    "platta_priser": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_flat": 1.0},
    "negativa_priser": {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "_negative": True},
}


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


def live(profile, soc):
    rows = []
    for i in range(96):
        t = START + timedelta(minutes=15 * i)
        if "_flat" in profile:
            price = profile["_flat"]
        elif profile.get("_negative"):
            price = -0.4 if 11 <= t.hour < 15 else 1.2
        else:
            price = 0.3 if t.hour < 6 else (3.0 if 17 <= t.hour < 21 else 1.0)
        rows.append({"start": t.isoformat(), "value": price})
    watts = {}
    peak = profile.get("_solar_w", 3000)
    for i in range(96):
        t = START + timedelta(minutes=15 * i)
        hour = t.hour + t.minute / 60
        if 5 <= hour <= 21 and peak:
            watts[t.isoformat()] = round(peak * max(0.0, 1 - ((hour - 13) / 8) ** 2))
    return {
        "mode": "simulation", "control_writes_enabled": False, "generated_at": NOW.isoformat(),
        "measurements": {"soc_pct": soc, "load_kw": profile.get("_load", 1.0)},
        "prices": {"today": rows[:48], "tomorrow": rows[48:]},
        "solar_forecast": {"watts": watts},
    }


def plan_for(profile, soc, tmp_path):
    cfg = {"grid_transfer_ex_vat_sek_kwh": 0.2,
           **{k: v for k, v in profile.items() if not k.startswith("_")}}
    return planner.build_simulation(live(profile, soc), [], [], Path(tmp_path) / "s.json", NOW, cfg)


@pytest.mark.parametrize("name", PROFILES)
@pytest.mark.parametrize("soc", [5.0, 50.0, 100.0])
def test_plan_respects_the_customers_limits(name, soc, tmp_path):
    profile = PROFILES[name]
    result = plan_for(profile, soc, tmp_path)
    plan = result["optimizer"]["plan"]
    lo = profile.get("soc_min_pct", 10.0)
    hi = profile.get("soc_max_pct", 100.0)
    limit = profile["max_battery_power_kw"]
    assert len(plan) == 96
    for slot in plan:
        # Startnivån kan ligga utanför gränserna (t.ex. 5 %): då får planen aldrig gå längre utåt.
        assert slot["soc_end_pct"] <= max(hi, soc) + 0.6, (name, slot)
        assert slot["soc_end_pct"] >= min(lo, soc) - 0.6, (name, slot)
        assert abs(slot["battery_power_kw"]) <= limit + 0.01, (name, slot)
        assert slot["axos_power_kw"] <= limit + 0.01, (name, slot)


def test_flat_prices_never_trigger_grid_charging(tmp_path):
    plan = plan_for(PROFILES["platta_priser"], 50.0, tmp_path)["optimizer"]["plan"]
    assert not [s for s in plan if s["axos_mode"] == "grid_charge"]


def test_a_weak_inverter_gets_a_plan_that_is_not_faster_than_it_can_go(tmp_path):
    plan = plan_for(PROFILES["svag_vaxelriktare"], 20.0, tmp_path)["optimizer"]["plan"]
    assert max(s["axos_power_kw"] for s in plan) <= 1.5 + 0.01
