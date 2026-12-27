"""Skeva bilfall: lånade laddare, märkliga bilar, trasiga mätvärden, fladdrande signaler.

Skyddet får aldrig krascha, aldrig hålla fast batteriet i onödan och aldrig missa en bil som laddar.
"""
import math
import random
from datetime import datetime, timedelta

import pytest

from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector

T0 = datetime(2026, 12, 13, 14, 0)
KINDS = {"none", "hold", "limit", "release"}


def drive(p, kw, minutes, start=0.0, soc=50.0, step=0.25, load=None):
    """Kör protectorn med konstant effekt. Returnerar alla actions som inte är 'none'."""
    out, t = [], start
    while t <= start + minutes:
        a = p.update(T0 + timedelta(minutes=t), soc, load if load is not None else kw + 0.8, ev_kw=kw)
        if a.kind != "none":
            out.append((t, a))
        t += step
    return out


@pytest.mark.parametrize("kw", [1.38, 1.4, 2.3, 3.7, 7.4, 11.0, 22.0, 50.0, 150.0])
def test_every_real_world_charging_power_is_detected(kw):
    # 1,38 kW = 6 A på en fas (billig laddare, lånad kinesisk bil), 22 kW = trefas 32 A, 50+ = snabbladdare
    p = EvProtector()
    acts = drive(p, kw, 3)
    assert any(a.kind == "hold" for _, a in acts), kw
    assert p.active


@pytest.mark.parametrize("kw", [0.0, 0.1, 0.3, 0.9])
def test_standby_and_trickle_is_not_a_charging_car(kw):
    p = EvProtector()
    assert drive(p, kw, 30) == [] and not p.active


def test_a_charger_that_pauses_a_few_minutes_does_not_flap():
    # Smart laddning pausar ofta några minuter: skyddet ska inte släppa och återta hela tiden.
    p = EvProtector()
    acts = []
    t = 0.0
    for _ in range(6):
        acts += drive(p, 7.0, 10, start=t)
        t += 10.25
        acts += drive(p, 0.0, 3, start=t)     # paus kortare än off_delay (5 min)
        t += 3.25
    kinds = [a.kind for _, a in acts]
    assert "release" not in kinds
    assert kinds.count("hold") <= 3           # inte ett hold per paus


def test_signal_flapping_around_the_threshold_does_not_spam():
    p = EvProtector()
    acts = []
    for i in range(240):                       # 2 timmar, växlar var 30:e sekund
        kw = 1.2 if i % 2 else 0.8
        a = p.update(T0 + timedelta(seconds=30 * i), 50, 2.0, ev_kw=kw)
        if a.kind != "none":
            acts.append(a)
    assert len(acts) <= 4


def test_borrowed_charger_then_back_to_no_car():
    # Laddaren lånas ut till en annan bil, sedan till en med snabb bil, sedan ingen bil alls.
    p = EvProtector()
    drive(p, 1.4, 60)
    assert p.active
    drive(p, 0.0, 10, start=61)
    assert not p.active
    acts = drive(p, 22.0, 5, start=72)
    assert any(a.kind == "hold" for _, a in acts)
    drive(p, 0.0, 10, start=78)
    assert not p.active


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -5.0, 1e12])
def test_garbage_ev_values_never_crash_or_trigger_by_themselves(bad):
    p = EvProtector()
    try:
        for i in range(10):
            a = p.update(T0 + timedelta(minutes=i), 50, 1.0, ev_kw=bad)
            assert a.kind in KINDS
    except Exception as err:   # noqa: BLE001
        pytest.fail(f"kraschade på {bad}: {err}")


def test_time_going_backwards_or_standing_still_is_survived():
    p = EvProtector()
    for minutes in (10, 10, 5, 5, 20, 1, 30):
        assert p.update(T0 + timedelta(minutes=minutes), 50, 8.0, ev_kw=7.0).kind in KINDS


@pytest.mark.parametrize("soc", [0, 5, 9.9, 10, 99.9, 100])
def test_hold_target_is_always_a_valid_level(soc):
    p = EvProtector()
    acts = drive(p, 7.0, 3, soc=soc)
    for _, a in acts:
        if a.kind == "hold":
            assert 10 <= a.soc_target <= 100


def test_random_sequences_never_break_the_invariants():
    rng = random.Random(1234)
    for _ in range(300):
        p = EvProtector(EvConfig(mode=rng.choice(["freeze", "limit", "allow", "auto"]),
                                 battery_voltage_v=rng.choice([None, 48.0, 180.0, 400.0])))
        t = 0.0
        for _ in range(60):
            t += rng.choice([0.0, 0.1, 0.5, 1, 5, 30])
            ev = rng.choice([None, 0.0, 0.5, 1.2, 1.4, 3.0, 7.0, 11.0, 22.0, math.nan, -1.0, 1e9])
            soc = rng.choice([0, 3, 10, 50, 99, 100])
            load = rng.choice([0.0, 1.0, 5.0, 30.0])
            a = p.update(T0 + timedelta(minutes=t), soc, load, ev_kw=ev,
                         buy_price=rng.choice([None, 0.5, 3.0]), battery_value=rng.choice([None, 1.0, 5.0]))
            assert a.kind in KINDS
            if a.kind == "hold":
                assert a.soc_target is not None and 0 <= a.soc_target <= 100
            if a.kind == "limit":
                # 0 A när huset inte drar något utöver bilen (3.8.4: batteriet laddar aldrig bilen), annars minst 1 A
                assert a.discharge_a is not None and (a.discharge_a == 0.0 or a.discharge_a >= 1.0)
