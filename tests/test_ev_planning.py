"""Billaddning i planen: billigaste kvartarna, klar i tid, husbatteriet töms aldrig i bilen, skeva fall."""
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.axos_energy.core import planner
from tests.test_households import NOW, START, live

TZ = ZoneInfo("Europe/Stockholm")
BASE = {"battery_capacity_kwh": 10.0, "max_battery_power_kw": 5.0, "grid_transfer_ex_vat_sek_kwh": 0.2}


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


def run(tmp_path, ev, soc=50.0, cfg=None, prof=None):
    data = live(prof or {}, soc)
    data["ev"] = ev
    return planner.build_simulation(data, [], [], Path(tmp_path) / "s.json", NOW, {**BASE, **(cfg or {})})["optimizer"]


def ev_req(need, hours=30, kw=7.0):
    return {"need_kwh": need, "max_kw": kw, "ready_by": (NOW + timedelta(hours=hours)).isoformat()}


def test_car_gets_its_energy_before_deadline_on_cheap_hours(tmp_path):
    opt = run(tmp_path, ev_req(30, hours=10))             # klar 10:07 samma dag
    assert opt["ev"]["unmet_kwh"] == 0 and abs(opt["ev"]["planned_kwh"] - 30) < 0.1
    assert opt["ev_status"] == "planerad"
    for s in opt["plan"]:
        if s["ev_kw"] > 0.01:
            assert s["start"] < (NOW + timedelta(hours=10)).isoformat()
            assert s["buy_price_sek_kwh"] <= 1.0 * 1.25 + 1.0, s    # inte under kvällstoppen
    night = [s for s in opt["plan"][:24] if s["ev_kw"] > 0.01]
    assert night, "bilen borde laddas på natten (billigt)"


def test_battery_never_discharges_more_than_house_load_while_car_charges(tmp_path):
    opt = run(tmp_path, ev_req(40, hours=30), soc=100.0, prof={"_load": 0.5})
    for s in opt["plan"]:
        if s["ev_kw"] > 0.01 and s["action"] == "discharge":
            assert s["battery_power_kw"] <= 0.5 + 0.01, s


def test_impossible_demand_reports_unmet_and_never_exceeds_charger_power(tmp_path):
    opt = run(tmp_path, ev_req(100, hours=2, kw=3.7))     # 2 h * 3,7 kW = max 7,4 kWh
    assert opt["ev"]["unmet_kwh"] > 90
    assert all(s["ev_kw"] <= 3.7 + 0.01 for s in opt["plan"])


def test_fuse_is_respected_with_a_fast_car(tmp_path):
    opt = run(tmp_path, ev_req(60, hours=12, kw=22.0), cfg={"main_fuse_a": 16, "grid_phases": 1})
    limit = 16 * 230 / 1000
    assert all(s["grid_import_kw"] <= limit + 0.02 for s in opt["plan"])


@pytest.mark.parametrize("kw", [1.4, 3.7, 7.4, 11, 22, 50])
def test_borrowed_chargers_of_any_size(tmp_path, kw):
    opt = run(tmp_path, ev_req(20, hours=14, kw=kw))
    assert all(s["ev_kw"] <= kw + 0.01 for s in opt["plan"])
    assert opt["ev"]["planned_kwh"] + opt["ev"]["unmet_kwh"] == pytest.approx(20, abs=0.1)


@pytest.mark.parametrize("bad", [None, {}, {"need_kwh": 0}, {"need_kwh": -5, "max_kw": 7, "ready_by": "2026-06-20T08:00:00+02:00"},
                                 {"need_kwh": float("nan"), "max_kw": 7, "ready_by": "x"},
                                 {"need_kwh": 10, "max_kw": 0, "ready_by": "2026-06-20T08:00:00+02:00"},
                                 {"need_kwh": 10, "max_kw": 500, "ready_by": "2026-06-20T08:00:00+02:00"},
                                 {"need_kwh": 1e9, "max_kw": 7, "ready_by": "2026-06-20T08:00:00+02:00"},
                                 {"need_kwh": 10, "max_kw": 7, "ready_by": "inte-ett-datum"},
                                 "skräp", 5])
def test_garbage_ev_requests_are_ignored_and_the_plan_still_works(tmp_path, bad):
    opt = run(tmp_path, bad)
    assert opt["ev"] is None and len(opt["plan"]) == 96


def test_deadline_in_the_past_or_beyond_known_prices_does_not_force_charging(tmp_path):
    past = {"need_kwh": 10, "max_kw": 7, "ready_by": (NOW - timedelta(hours=1)).isoformat()}
    assert run(tmp_path, past)["ev_status"] == "klar-tiden har passerat"
    far = ev_req(10, hours=100)
    opt = run(tmp_path, far)
    assert opt["ev_status"] == "väntar på morgondagens priser" and opt["ev"] is None


def test_without_a_car_the_plan_is_unchanged(tmp_path):
    a = run(tmp_path, None)
    b = run(tmp_path, {"need_kwh": 0, "max_kw": 7, "ready_by": (NOW + timedelta(hours=9)).isoformat()})
    assert [s["action"] for s in a["plan"]] == [s["action"] for s in b["plan"]]
    assert all(s["ev_kw"] == 0 for s in b["plan"])


def test_ev_grid_import_is_not_mistaken_for_grid_charging_the_battery(tmp_path):
    opt = run(tmp_path, ev_req(10, hours=14), soc=100.0, prof={"_flat": 1.0})
    # Batteriet är fullt och priset platt: inget skäl att nätladda batteriet, bara bilen drar från nätet.
    assert not [s for s in opt["plan"] if s["axos_mode"] == "grid_charge"]
