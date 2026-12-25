"""Tester för AXOS-planeraren (core). Kör med: python -m pytest tests"""
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.axos_energy.core import planner  # noqa: E402

TZ = ZoneInfo("Europe/Stockholm")
START = datetime(2026, 12, 12, 22, 0, tzinfo=TZ)
NOW = datetime(2026, 12, 12, 22, 7, tzinfo=TZ)
CFG = {"battery_capacity_kwh": 15.0, "grid_transfer_ex_vat_sek_kwh": 0.2}


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


def make_live(soc=50.0, load=1.0):
    rows = []
    for i in range(96):
        t = START + timedelta(minutes=15 * i)
        price = 0.3 if t.hour < 6 else (3.0 if 17 <= t.hour < 21 else 1.0)
        rows.append({"start": t.isoformat(), "value": price})
    return {
        "mode": "simulation", "control_writes_enabled": False,
        "generated_at": NOW.isoformat(),
        "measurements": {"soc_pct": soc, "load_kw": load},
        "prices": {"today": rows[:8], "tomorrow": rows[8:]},
        "solar_forecast": {"watts": {}},
    }


def run(tmp_path, **extra):
    return planner.build_simulation(
        make_live(), [], [], tmp_path / "solar.json", NOW, {**CFG, **extra})


def is_night(slot):
    h = datetime.fromisoformat(slot["start"]).astimezone(TZ).hour
    return h >= 22 or h < 6


def test_plan_covers_all_price_slots(tmp_path):
    plan = run(tmp_path)["optimizer"]["plan"]
    assert len(plan) == 96
    assert {s["axos_mode"] for s in plan} <= {"grid_charge", "self_use", "hold", "feed_in"}


def test_charges_from_grid_in_cheap_hours(tmp_path):
    plan = run(tmp_path)["optimizer"]["plan"]
    cheap = [s for s in plan if s["axos_mode"] == "grid_charge"
             and datetime.fromisoformat(s["start"]).astimezone(TZ).hour < 6]
    assert cheap, "planen borde ladda från nätet under de billigaste timmarna"


def test_night_lock_blocks_discharge(tmp_path):
    free = run(tmp_path, night_lock=0)["optimizer"]["plan"]
    locked = run(tmp_path, night_lock=1)["optimizer"]["plan"]
    assert any(s["action"] == "discharge" for s in free if is_night(s))
    assert not any(s["action"] == "discharge" for s in locked if is_night(s))


def test_refuses_input_not_marked_as_simulation(tmp_path):
    live = make_live()
    live["mode"] = "live"
    with pytest.raises(RuntimeError):
        planner.build_simulation(live, [], [], tmp_path / "s.json", NOW, CFG)


def test_buy_price_includes_vat_fees_and_tax():
    cfg = {**planner.DEFAULTS, "grid_transfer_ex_vat_sek_kwh": 0.2,
           "buy_trade_fee_sek_kwh": 0.05, "energy_tax_inc_vat_sek_kwh": 0.45}
    # spot 1,25 inkl. moms = 1,00 exkl. -> (1,00+0,05)*1,25 + 0,2*1,25 + 0,45
    assert planner.buy_price(1.25, cfg) == pytest.approx(2.0125)


def test_sell_price_can_go_negative():
    cfg = {**planner.DEFAULTS, "sell_deduction_sek_kwh": 0.12, "sell_grid_benefit_sek_kwh": 0.03}
    assert planner.sell_price(-0.5, cfg) < 0


def test_current_quarter():
    assert planner.current_quarter(datetime(2026, 1, 1, 13, 37, 12, tzinfo=TZ)).minute == 30


def test_smooth_modes_removes_short_flip():
    assert planner.smooth_modes(["hold", "hold", "self_use", "hold", "hold"], 2) == ["hold"] * 5


def test_smooth_modes_keeps_grid_charge():
    modes = ["hold", "grid_charge", "hold"]
    assert planner.smooth_modes(modes, 2) == modes


def test_classify_low_power_charge_becomes_hold():
    slot = {"action": "charge", "battery_power_kw": 0.4, "grid_import_kw": 0.4}
    assert planner.classify(slot, planner.DEFAULTS) == ("hold", 0.0)
