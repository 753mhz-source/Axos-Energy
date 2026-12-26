"""Effektavgiften: månadens toppar, planen, realtidsvakten och styrningen.

Del 1: rimliga fall som en vanlig villa möter.
Del 2: tokiga fall: sensorer som försvinner, glapp, omstarter, trasig sparfil, klockan som hoppar, ojämna
minuter och en växelriktare som slutar svara.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core import battery_optimizer
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.core.peak import PeakGuard, PeakRules, PeakTracker, plan_input
from custom_components.axos_energy.drivers.base import Driver

TZ = ZoneInfo("Europe/Stockholm")
# Ellevio-liknande regler: snitt av 3 toppar, en per dygn, vardagar 07-19, november-mars, 81,25 kr/kW.
ELLEVIO = PeakRules(enabled=True, price_high_kw=81.25, high_months=(1, 2, 3, 11, 12), count=3,
                    one_per_day=True, start_h=7, end_h=19, weekdays_only=True)


def at(day: int, hour: int, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=TZ)


def run_hour(tracker: PeakTracker, start: datetime, kw: float, step_s: int = 60, minutes: int = 60) -> None:
    t = start
    while t < start + timedelta(minutes=minutes):
        tracker.record(t, kw)
        t += timedelta(seconds=step_s)


def close(tracker: PeakTracker, when: datetime) -> None:
    """Avsluta perioden genom att mata in nästa periods första minut."""
    tracker.record(when, 0.0)


class Fake(Driver):
    capabilities = frozenset({"limit_discharge"})

    def __init__(self):
        self.calls, self.fail = [], False

    def _rec(self, *c):
        if self.fail:
            raise RuntimeError("modbus nere")
        self.calls.append(c)

    async def grid_charge(self, power_kw): self._rec("grid_charge", round(power_kw, 2))
    async def hold(self, soc_pct): self._rec("hold", soc_pct)
    async def normal(self): self._rec("normal")
    async def limit_discharge(self, amps): self._rec("limit", amps)
    async def feed_in(self, soc_pct): self._rec("feed_in", soc_pct)


def controller() -> tuple[Fake, AxosController]:
    d = Fake()
    return d, AxosController(d, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)


def plan(now: datetime, mode: str, power: float = 0.0) -> dict:
    return {"generated_at": (now - timedelta(seconds=60)).isoformat(),
            "optimizer": {"current_decision": {"axos_mode": mode, "axos_power_kw": power}}}


def optimize(loads: list[float], prices: list[float], start: datetime, peak: dict | None, soc: float = 60.0) -> dict:
    slots = [{"start": (start + timedelta(minutes=15 * i)).isoformat(), "buy_price_sek_kwh": p,
              "sell_price_sek_kwh": 0.2, "solar_kw": 0.0, "load_kw": l} for i, (l, p) in enumerate(zip(loads, prices))]
    return battery_optimizer.optimize({
        "soc_start_pct": soc, "slot_hours": 0.25, "slots": slots, "peak": peak,
        "battery": {"capacity_kwh": 15.6, "soc_min_pct": 10, "soc_max_pct": 100, "max_charge_kw": 8,
                    "max_discharge_kw": 8, "degradation_sek_per_kwh": 0.15},
        "grid": {"main_fuse_a": 25, "phases": 3}})


def hour_avg(result: dict, first: int, count: int = 4) -> float:
    return sum(p["grid_import_kw"] for p in result["plan"][first:first + count]) / count


# ---------------------------------------------------------------- del 1: rimliga fall


def test_three_days_make_the_threshold_and_only_one_peak_per_day_counts():
    t = PeakTracker(ELLEVIO)
    # Måndag: två höga timmar samma dygn, bara den högsta räknas.
    run_hour(t, at(7, 8), 4.0)
    run_hour(t, at(7, 17), 6.0)
    run_hour(t, at(8, 17), 5.0)       # tisdag
    run_hour(t, at(9, 12), 3.0)       # onsdag
    close(t, at(9, 13))
    assert [p["kw"] for p in t.top()] == pytest.approx([6.0, 5.0, 3.0], abs=0.05)
    assert t.threshold_kw() == pytest.approx(3.0, abs=0.05)
    assert t.average_kw() == pytest.approx(14.0 / 3, abs=0.05)
    assert t.fee_so_far(12) == pytest.approx(81.25 * 14.0 / 3, abs=5)
    # En ny dag på 2 kW ligger under tröskeln: kostar inget och ändrar inget.
    run_hour(t, at(10, 9), 2.0)
    close(t, at(10, 10))
    assert t.average_kw() == pytest.approx(14.0 / 3, abs=0.05)


def test_rules_count_only_the_right_hours_days_and_months_and_night_by_half():
    r = ELLEVIO
    assert r.weight(at(7, 7)) == 1.0 and r.weight(at(7, 18)) == 1.0      # måndag 07 och 18
    assert r.weight(at(7, 6)) == 0.0 and r.weight(at(7, 19)) == 0.0      # utanför 07-19
    assert r.weight(at(12, 12)) == 0.0                                    # lördag
    assert r.weight(at(10, 12, month=6)) == 0.0                           # juni: inget pris
    night = PeakRules(enabled=True, price_high_kw=60, high_months=tuple(range(1, 13)), night_factor=0.5)
    assert night.weight(at(7, 23)) == 0.5 and night.weight(at(7, 3)) == 0.5 and night.weight(at(7, 12)) == 1.0
    summer = PeakRules(enabled=True, price_high_kw=81, price_low_kw=41, high_months=(1, 2, 3, 11, 12))
    assert summer.price(6) == 41 and summer.price(12) == 81 and summer.weight(at(10, 12, month=6)) == 1.0


def test_plan_uses_the_battery_to_shave_a_big_afternoon_peak():
    start = at(14, 16)                                       # måndag 16:00
    loads = [1.0] * 4 + [8.0] * 4 + [1.0] * 8                # bastu och ugn 17-18
    prices = [1.0] * 8 + [2.5] * 8                            # kvällen är dyrare: utan effektavgift sparas batteriet dit
    t = PeakTracker(ELLEVIO)
    starts = [start + timedelta(minutes=15 * i) for i in range(16)]
    without = optimize(loads, prices, start, None, soc=40)
    with_peak = optimize(loads, prices, start, plan_input(ELLEVIO, t, starts, start, TZ), soc=40)
    assert hour_avg(without, 4) > 6.0                        # utan effektavgift: nätet tar det mesta
    assert hour_avg(with_peak, 4) < 3.0                      # med: batteriet tar det mesta av toppen
    assert with_peak["peak"]["days"]                         # planen redovisar sin topp


def test_cheap_charging_moves_out_of_counted_hours():
    start = at(14, 6)                                        # måndag 06:00
    loads = [1.0] * 16
    prices = [1.2] * 4 + [0.3] * 8 + [2.0] * 4               # billigast 07-09, då toppar räknas
    t = PeakTracker(ELLEVIO)
    starts = [start + timedelta(minutes=15 * i) for i in range(16)]
    without = optimize(loads, prices, start, None, soc=12)
    with_peak = optimize(loads, prices, start, plan_input(ELLEVIO, t, starts, start, TZ), soc=12)
    peak_hours = range(4, 12)
    assert max(hour_avg(without, i) for i in (4, 8)) > 5.0  # utan: laddar för fullt 07-09
    assert max(hour_avg(with_peak, i) for i in (4, 8)) < max(hour_avg(without, i) for i in (4, 8)) - 2
    assert with_peak["plan"][0]["grid_import_kw"] >= without["plan"][0]["grid_import_kw"]   # mer före 07 i stället
    assert peak_hours  # (läsbarhet)


def test_below_an_already_high_threshold_the_battery_is_not_wasted():
    t = PeakTracker(ELLEVIO)
    for day in (1, 2, 3):                                    # 1-3 dec: tre dagar med 6 kW
        run_hour(t, at(day, 17), 6.0)
    close(t, at(3, 18))
    assert t.threshold_kw() == pytest.approx(6.0, abs=0.05)
    start = at(14, 16)
    loads = [1.0] * 4 + [5.0] * 4 + [1.0] * 8                # 5 kW: under tröskeln, gratis
    starts = [start + timedelta(minutes=15 * i) for i in range(16)]
    res = optimize(loads, [1.0] * 16, start, plan_input(ELLEVIO, t, starts, start, TZ))
    day = res["peak"]["days"][start.date().isoformat()]
    assert day["base_kw"] == pytest.approx(6.0, abs=0.05) and day["extra_cost_sek"] == pytest.approx(0, abs=0.01)


def test_new_month_starts_over_and_the_first_peaks_count_fully():
    t = PeakTracker(ELLEVIO)
    for day in (1, 2, 3):
        run_hour(t, at(day, 17), 6.0)
    close(t, at(3, 18))
    t.record(datetime(2027, 1, 4, 8, 0, tzinfo=TZ), 1.0)     # januari
    assert t.month == "2027-01" and t.peaks == [] and t.threshold_kw() == 0.0
    start = datetime(2026, 12, 31, 23, 0, tzinfo=TZ)
    starts = [start + timedelta(minutes=15 * i) for i in range(48)]
    old = PeakTracker(ELLEVIO)
    for day in (1, 2, 3):
        run_hour(old, at(day, 17), 6.0)
    close(old, at(3, 18))
    data = plan_input(ELLEVIO, old, starts, start, TZ)
    assert data is not None
    assert data["base_kw"].get("2027-01-01", 0.0) == 0.0     # nyårsdagen: ny månad (fast helg, vikt 0 ändå)


def test_guard_trims_grid_charging_and_lets_the_battery_help_when_the_house_alone_goes_over():
    t = PeakTracker(ELLEVIO)
    for day in (1, 2, 3):
        run_hour(t, at(day, 17), 5.0)
    close(t, at(3, 18))
    now = at(14, 10, 30)
    run_hour(t, at(14, 10), 4.0, minutes=30)                 # halva timmen med 4 kW: 2 kWh hittills
    g = PeakGuard()
    cap = g.update(now, ELLEVIO, t, house_import_kw=2.0)
    # Gränsen är 5 kW (minus 0,2). Rymmer 4,8 kWh, 2 kWh använt: 2,8 kWh på 0,5 h = 5,6 kW, huset tar 2 kW.
    assert cap == pytest.approx(3.6, abs=0.15) and not g.over
    assert g.update(now, ELLEVIO, t, house_import_kw=7.0) == 0.0 and g.over


async def test_controller_obeys_the_guard_and_says_why():
    now = at(14, 10, 30)
    d, c = controller()
    c.peak_cap_kw, c.peak_limit_kw = 2.5, 5.0
    r = await c.tick(now, plan(now, "grid_charge", 6.0), soc_pct=40, load_kw=1.0, ev_kw=None)
    assert d.calls[-1] == ("grid_charge", 2.5) and r.peak_limited and "effektavgiften" in r.reason
    c.peak_cap_kw, c.house_over_peak = 0.0, True
    r = await c.tick(now, plan(now, "hold"), soc_pct=40, load_kw=7.0, ev_kw=None)
    assert d.calls[-1] == ("normal",) and r.action == "self_use" and "effektavgiften" in r.reason
    # Huvudsäkringen går före effektavgiften när båda vill begränsa.
    c.fuse_cap_kw, c.peak_cap_kw, c.house_over_peak = 1.5, 3.0, False
    r = await c.tick(now, plan(now, "grid_charge", 6.0), soc_pct=40, load_kw=1.0, ev_kw=None)
    assert d.calls[-1] == ("grid_charge", 1.5) and r.fuse_limited and not r.peak_limited


def test_own_max_level_is_left_alone_and_only_the_excess_is_shaved():
    rules = PeakRules(**{**ELLEVIO.__dict__, "target_kw": 5.0})
    t = PeakTracker(rules)
    now = at(14, 10, 10)
    run_hour(t, at(14, 10), 4.5, minutes=10)
    g = PeakGuard()
    assert g.update(now, rules, t, house_import_kw=4.5) > 0 and not g.over   # under 5 kW: inget behöver göras
    start = at(14, 16)
    loads = [1.0] * 4 + [4.5] * 4 + [1.0] * 8
    starts = [start + timedelta(minutes=15 * i) for i in range(16)]
    res = optimize(loads, [1.0] * 16, start, plan_input(rules, PeakTracker(rules), starts, start, TZ))
    assert res["peak"]["days"][start.date().isoformat()]["extra_cost_sek"] == pytest.approx(0, abs=0.01)


# ---------------------------------------------------------------- del 2: tokiga fall


def test_crazy_sensor_disappears_for_most_of_the_hour_and_nothing_is_invented():
    t = PeakTracker(ELLEVIO)
    run_hour(t, at(14, 10), 9.0, minutes=10)                 # 10 minuter mätt
    for m in range(10, 60):
        t.record(at(14, 10, m), None)                        # sensorn borta resten av timmen
    close(t, at(14, 11))
    assert t.peaks == []                                     # för lite mätt (under en kvart): ingen gissad topp


def test_crazy_restart_gap_is_not_filled_in_with_guesses():
    t = PeakTracker(ELLEVIO)
    run_hour(t, at(14, 10), 3.0, minutes=20)
    # Home Assistant är nere 10:20-10:50 (inga anrop alls), sedan 3 kW igen.
    run_hour(t, at(14, 10, 50), 3.0, minutes=10)
    close(t, at(14, 11))
    assert t.top()[0]["kw"] == pytest.approx(3.0, abs=0.1)   # snittet av det som mättes, glappet hoppas över
    assert t.covered_h == 0.0                                # ny period startad


def test_crazy_restart_mid_hour_continues_from_the_saved_state():
    a, b = PeakTracker(ELLEVIO), PeakTracker(ELLEVIO)
    run_hour(a, at(14, 17), 6.0)
    close(a, at(14, 18))
    run_hour(b, at(14, 17), 6.0, minutes=30)
    saved = json.loads(json.dumps(b.to_dict()))              # sparas som JSON
    c = PeakTracker(ELLEVIO)
    c.load(saved)
    c.record(at(14, 17, 31), 6.0)                            # första minuten efter omstarten
    run_hour(c, at(14, 17, 32), 6.0, minutes=28)
    close(c, at(14, 18))
    assert c.top()[0]["kw"] == pytest.approx(a.top()[0]["kw"], abs=0.15)


@pytest.mark.parametrize("garbage", [None, "trasig", 42, {"month": 5, "peaks": "x"},
                                     {"peaks": [{"key": "a"}]}, {"peaks": [{"key": "a", "kw": "inte ett tal", "at": 1}]}])
def test_crazy_broken_save_file_starts_over_safely(garbage):
    t = PeakTracker(ELLEVIO)
    t.load(garbage)
    assert t.threshold_kw() == 0.0 and t.average_kw() == 0.0
    run_hour(t, at(14, 17), 2.0)
    close(t, at(14, 18))
    assert t.top()[0]["kw"] == pytest.approx(2.0, abs=0.05)


@pytest.mark.parametrize("bad", [-5.0, math.nan, math.inf, 7000.0, "unavailable"])
def test_crazy_values_never_create_fake_peaks(bad):
    t = PeakTracker(ELLEVIO)
    for m in range(60):
        t.record(at(14, 17, m), bad if m % 2 else 2.0)        # varannan minut trasig
    close(t, at(14, 18))
    for p in t.peaks:
        assert 0 <= p["kw"] <= 2.0 + 1e-6


def test_crazy_clock_jumps_back_and_daylight_saving_night_do_not_break_anything():
    rules = PeakRules(enabled=True, price_high_kw=50, high_months=tuple(range(1, 13)), night_factor=0.5)
    t = PeakTracker(rules)
    run_hour(t, at(14, 10), 3.0, minutes=30)
    t.record(at(14, 10, 10), 3.0)                            # klockan hoppar bakåt 20 minuter
    run_hour(t, at(14, 10, 11), 3.0, minutes=10)
    close(t, at(14, 11))
    assert t.top()[0]["kw"] == pytest.approx(3.0, abs=0.1)
    # Sommartid slutar 25 okt 2026: kl 02-03 finns två gånger. Mät hela natten i UTC-steg.
    t2 = PeakTracker(rules)
    moment = datetime(2026, 10, 24, 23, 0, tzinfo=timezone.utc)
    for _ in range(4 * 60):
        t2.record(moment.astimezone(TZ), 2.0)
        moment += timedelta(minutes=1)
    close(t2, moment.astimezone(TZ))
    assert t2.peaks and all(0 < p["kw"] <= 1.0 + 1e-6 for p in t2.peaks)   # natten räknas till hälften


def test_crazy_irregular_and_delayed_minutes_still_give_the_right_hourly_average():
    t = PeakTracker(ELLEVIO)
    moment, start = at(14, 17), at(14, 17)
    steps = [40, 95, 61, 180, 20, 75, 240, 33, 60, 150]      # ojämna anrop (sekunder), som när Modbus är segt
    i = 0
    while moment < start + timedelta(hours=1):
        t.record(moment, 5.0)
        moment += timedelta(seconds=steps[i % len(steps)])
        i += 1
    close(t, at(14, 18))
    assert t.top()[0]["kw"] == pytest.approx(5.0, rel=0.03)


async def test_crazy_inverter_stops_answering_while_shaving_a_peak():
    now = at(14, 17, 10)
    d, c = controller()
    c.peak_cap_kw, c.house_over_peak, c.peak_limit_kw = 0.0, True, 4.0
    d.fail = True
    for k in range(3):
        r = await c.tick(now + timedelta(minutes=k), plan(now, "hold"), soc_pct=40, load_kw=8.0, ev_kw=None)
    assert r.gave_up and r.failures >= 3                     # ger upp snyggt efter tre fel, kraschar inte
    d.fail = False
    r = await c.tick(now + timedelta(minutes=15), plan(now + timedelta(minutes=15), "hold"),
                     soc_pct=40, load_kw=8.0, ev_kw=None)
    assert d.calls                                           # släpper/tar tillbaka när växelriktaren svarar igen


def test_crazy_peak_input_with_mismatched_lengths_and_empty_rules_does_not_crash_the_plan():
    start = at(14, 16)
    off = PeakRules()                                         # avstängd
    assert plan_input(off, PeakTracker(off), [start], start, TZ) is None
    data = plan_input(ELLEVIO, PeakTracker(ELLEVIO), [start + timedelta(minutes=15 * i) for i in range(8)], start, TZ)
    data["weights"] = data["weights"][:3]                     # trasig indata: färre vikter än kvartar
    res = optimize([1.0] * 16, [1.0] * 16, start, data)
    assert res["status"] == "Optimal"
