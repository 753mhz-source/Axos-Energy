"""VIKTIGAST: bilen ska alltid hinna bli klar. Slumpade och handgjorda scenarier mot säkerhetslagret."""
import random
from datetime import datetime, timedelta

import pytest

from custom_components.axos_energy.ev_charge import (DEADLINE_MARGIN_MIN, MAX_PAUSE_H, MIN_SLACK_H, POWER_FACTOR,
                                                     decide, required_hours, slack_hours)

T = datetime(2026, 12, 16, 22, 0)


def d(now=T, need=30.0, kw=7.0, hours=9.0, ok=True, wants=False, paused=None):
    return decide(now, need_kwh=need, max_kw=kw, ready_by=now + timedelta(hours=hours) if hours is not None else None,
                  plan_ok=ok, plan_wants_charge=wants, paused_since=paused)


def test_plenty_of_time_and_plan_waits_means_pause():
    assert d(need=30, kw=7, hours=12)[0] == "pause"


def test_not_enough_time_forces_charging_even_when_plan_says_wait():
    # 40 kWh med 7 kW (x0,85) tar ca 7,1 h; klar om 7 h: måste ladda NU
    assert d(need=40, kw=7, hours=7, wants=False)[0] == "on"


def test_deadline_passed_or_no_time_left_charges():
    assert d(need=10, hours=0.2)[0] == "on" and d(need=10, hours=-1)[0] == "on"


def test_stale_plan_never_pauses():
    assert d(ok=False)[0] == "release"


@pytest.mark.parametrize("need", [0, 0.01, -3, float("nan")])
def test_no_valid_need_never_pauses(need):
    assert d(need=need)[0] == "release"


def test_missing_deadline_never_pauses():
    assert d(hours=None)[0] == "release"


@pytest.mark.parametrize("kw", [0, -1, float("nan")])
def test_broken_charger_power_never_pauses(kw):
    assert d(kw=kw)[0] == "release"


def test_pause_is_capped_in_duration():
    assert d(need=5, kw=11, hours=40, paused=T - timedelta(hours=MAX_PAUSE_H + 0.1))[0] == "on"
    assert d(need=5, kw=11, hours=40, paused=T - timedelta(hours=2))[0] == "pause"


def test_tight_slack_charges():
    # precis lite över kravet men under MIN_SLACK_H: ladda
    need, kw = 20.0, 7.0
    req = required_hours(need, kw)
    hours = req + DEADLINE_MARGIN_MIN / 60 + MIN_SLACK_H * 0.5
    assert d(need=need, kw=kw, hours=hours)[0] == "on"
    assert d(need=need, kw=kw, hours=hours + 2)[0] == "pause"


def test_borrowed_slow_charger_gets_started_early_enough():
    # En lånad 1,4 kW-laddare: 20 kWh tar ~17,6 h. Med 12 h kvar måste den gå direkt.
    assert d(need=20, kw=1.4, hours=12)[0] == "on"


def test_simulated_nights_always_end_with_a_full_car_even_if_the_plan_never_wants_charging():
    """Värsta fallet: planen vill aldrig ladda (bugg, gammal prisdata). Säkerhetslagret måste ändå fylla bilen i tid."""
    rng = random.Random(42)
    for _ in range(800):
        kw = rng.choice([1.4, 2.3, 3.7, 7.4, 11.0, 22.0])
        need = rng.uniform(1, 60)
        hours = rng.uniform(1, 20)
        now = T
        end = T + timedelta(hours=hours)
        delivered, paused_since = 0.0, None
        step = timedelta(minutes=rng.choice([1, 5, 15]))
        while now < end and delivered < need:
            action, _ = decide(now, need_kwh=need - delivered, max_kw=kw, ready_by=end, plan_ok=rng.random() > 0.2,
                               plan_wants_charge=False, paused_since=paused_since)
            if action == "pause":
                paused_since = paused_since or now
            else:
                paused_since = None
                delivered += kw * POWER_FACTOR * step.total_seconds() / 3600     # bilen tar bara 85 % av maxeffekten
            now += step
        # Hann den? Fysiskt omöjliga fall (behov större än vad som alls går att ladda från start) undantas.
        possible = kw * POWER_FACTOR * (hours - DEADLINE_MARGIN_MIN / 60) >= need * 1.05 * 1.001
        if possible:
            assert delivered >= need - 1e-6, (kw, need, hours, delivered)


def test_pause_never_happens_unless_all_conditions_hold_random():
    rng = random.Random(7)
    for _ in range(5000):
        need = rng.choice([0, 0.04, 1, 10, 40, 80, float("nan")])
        kw = rng.choice([0, 1.4, 7, 22, float("nan")])
        hours = rng.choice([None, -2, 0.1, 1, 5, 10, 30])
        ok = rng.random() > 0.3
        wants = rng.random() > 0.5
        paused = None if rng.random() > 0.5 else T - timedelta(hours=rng.uniform(0, 14))
        action, _ = d(need=need, kw=kw, hours=hours, ok=ok, wants=wants, paused=paused)
        if action == "pause":
            assert need == need and kw == kw and need > 0.05 and kw > 0 and hours is not None and ok and not wants
            assert slack_hours(T, T + timedelta(hours=hours), need, kw) >= MIN_SLACK_H
            assert paused is None or (T - paused).total_seconds() / 3600 < MAX_PAUSE_H
