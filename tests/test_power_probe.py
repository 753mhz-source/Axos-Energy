"""Provladdningen: AXOS lär sig maxeffekten även när planen aldrig vill ha full effekt."""
from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.power_learn import PowerLimitLearner

T = datetime(2026, 12, 28, 1, 0, tzinfo=timezone.utc)


def test_probe_runs_once_per_day_and_raises_command():
    p = PowerLimitLearner(limit_kw=7.6, hard_max_kw=10.4)
    assert p.command_kw(3.0) == 3.0
    assert p.probe_window(T, 40, 3.0, 6.0)
    assert p.command_kw(3.0) == 7.6
    assert p.probe_window(T + timedelta(minutes=20), 45, 3.0, 4.0)
    assert not p.probe_window(T + timedelta(minutes=31), 50, 3.0, 4.0)     # en halvtimme, sedan slut
    assert p.command_kw(3.0) == 3.0
    assert not p.probe_window(T + timedelta(hours=2), 50, 3.0, 6.0)        # bara en gång per dygn
    assert p.probe_window(T + timedelta(days=1), 40, 3.0, 6.0)


def test_probe_never_buys_more_than_planned_and_respects_limits():
    p = PowerLimitLearner(limit_kw=7.6, hard_max_kw=10.4)
    assert not p.probe_window(T, 40, 3.0, 1.0)          # under tio minuter vid provvärdet: ingen provladdning
    assert not p.probe_window(T, 70, 3.0, 6.0)          # för högt upp: batteriet bromsar själv
    assert not p.probe_window(T, None, 3.0, 6.0)
    assert not p.probe_window(T, 40, 0.0, 6.0)
    assert p.probe_window(T, 40, 3.0, 2.0) and p._probe_until - T == timedelta(minutes=2.0 / 7.6 * 60)


def test_probe_stops_when_plan_stops_charging_and_waits_when_settled():
    p = PowerLimitLearner(limit_kw=7.6, hard_max_kw=10.4)
    assert p.probe_window(T, 40, 3.0, 6.0)
    assert not p.probe_window(T + timedelta(minutes=5), 41, 0.0, 0.0) and p.command_kw(2.0) == 2.0
    q = PowerLimitLearner(limit_kw=8.0, hard_max_kw=10.4, settled=True, _settled_at=T)
    assert not q.probe_window(T + timedelta(days=1), 40, 3.0, 6.0)        # taket är hittat
    assert q.probe_window(T + timedelta(days=8), 40, 3.0, 6.0)            # omprov efter en vecka


def test_probe_steps_up_through_learning():
    p = PowerLimitLearner(limit_kw=7.6, hard_max_kw=10.4)
    t = T
    assert p.probe_window(t, 40, 3.0, 8.0)
    for i in range(30):
        cmd = p.command_kw(3.0)
        p.observe(cmd, cmd, 40, t + timedelta(minutes=i))
    assert p.limit_kw > 7.6


def test_probe_budget_counts_what_was_requested():
    """Provet begär aldrig mer energi än budgeten, även när provvärdet höjs under provet."""
    p = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0, settle_samples=0)
    used = 0.0
    for i in range(30):
        t = T + timedelta(minutes=i)
        if p.probe_window(t, 40, 1.0, 1.5):
            cmd = p.command_kw(1.0)
            used += cmd / 60
            p.observe(cmd, cmd, 40, t)
    assert used <= 1.5 + 1e-9


def test_probe_stops_above_soc_limit_and_when_soc_unknown():
    p = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    assert p.probe_window(T, 50, 1.0, 3.0)
    assert not p.probe_window(T + timedelta(minutes=1), 66, 1.0, 3.0) and p.command_kw(1.0) == 1.0
    q = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    assert q.probe_window(T, 50, 1.0, 3.0)
    assert not q.probe_window(T + timedelta(minutes=1), None, 1.0, 3.0)


def test_narrow_cycling_battery_is_measured():
    """Ett batteri som bara går mellan 40 och 60 % blir ändå uppmätt (små fönster läggs ihop per riktning)."""
    from custom_components.axos_energy.core.installation_model import CapacityEstimator
    c = CapacityEstimator(nominal_kwh=16)
    ch = dis = 0.0
    for i in range(31):
        soc = 40 if i % 2 == 0 else 60
        if i % 2:
            ch += 2 / 0.95
        elif i:
            dis += 2 * 0.95
        c.update(soc, ch, dis, T + timedelta(hours=2 * i))
    assert abs(c.effective_kwh - 10) < 0.5
    one = CapacityEstimator(nominal_kwh=16)
    one.update(30, 0, 0, T)
    assert one.update(59, 4.64 / 0.95, 0, T + timedelta(hours=2)) is None      # ett ensamt 29-fönster räcker inte


def test_block_energy_never_exceeds_plan_before_next_optimization():
    """240 slumpade laddblock: provet plus resten av blocket begär aldrig mer än planen (före nästa omplanering),
    även med ojämna styrintervall och provvärden som höjs under provet."""
    import random
    rng = random.Random(4004)
    bad = []
    for case in range(240):
        limit = rng.uniform(3, 9)
        p = PowerLimitLearner(limit_kw=limit, hard_max_kw=limit * 1.5, settle_samples=0)
        planned = rng.uniform(0.5, limit * 0.9)
        quarters = rng.randint(1, 6)
        start = T + timedelta(minutes=rng.randint(0, 14))
        block_end = T + timedelta(minutes=15 * quarters)
        total = planned * (block_end - start).total_seconds() / 3600
        t, used, last = start, 0.0, None
        while t < block_end:
            ahead = planned * (block_end - t).total_seconds() / 3600
            p.probe_window(t, 40, planned, ahead, block_end)
            cmd = p.command_kw(planned)
            step = timedelta(seconds=rng.choice([45, 60, 60, 60, 75, 90]))
            dt = min(step, block_end - t)
            used += cmd * dt.total_seconds() / 3600
            if rng.random() < 0.5:
                p.observe(cmd, cmd, 40, t)
            t += dt
        if used > total + 1e-6:
            bad.append((case, round(total, 3), round(used, 3)))
    assert not bad, bad[:5]
