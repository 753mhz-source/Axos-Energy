from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.drivers.guard import WriteGuard

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def test_skips_when_value_already_right():
    g = WriteGuard()
    assert g.decide("a", 10, 10, T0) == (False, "redan rätt")
    assert g.decide("a", "Self Use", "Self Use", T0) == (False, "redan rätt")


def test_tolerance_counts_as_right():
    g = WriteGuard()
    assert g.decide("a", 10.0, 10.4, T0, tolerance=0.5)[0] is False
    assert g.decide("a", 10.0, 11.0, T0, tolerance=0.5)[0] is True


def test_min_interval_blocks_quick_rewrite_but_not_other_keys():
    g = WriteGuard(min_interval_s=60)
    g.record("a", T0)
    assert g.decide("a", 1, 2, T0 + timedelta(seconds=30))[1] == "för snart efter förra skrivningen"
    assert g.decide("b", 1, 2, T0 + timedelta(seconds=30))[0] is True
    assert g.decide("a", 1, 2, T0 + timedelta(seconds=61))[0] is True


def test_force_skips_interval_but_not_budget():
    g = WriteGuard(min_interval_s=60, daily_budget=1)
    g.record("a", T0)
    assert g.decide("a", 1, 2, T0 + timedelta(seconds=5), force=True) == (False, "dagsbudgeten är slut")
    g2 = WriteGuard(min_interval_s=60)
    g2.record("a", T0)
    assert g2.decide("a", 1, 2, T0 + timedelta(seconds=5), force=True)[0] is True


def test_budget_resets_next_day():
    g = WriteGuard(daily_budget=2)
    g.record("a", T0)
    g.record("b", T0)
    assert g.decide("c", 1, 2, T0 + timedelta(minutes=5))[0] is False
    assert g.decide("c", 1, 2, T0 + timedelta(days=1))[0] is True
    assert g.writes_today == 0


# --- någon annan ändrar växelriktaren (appen, molnet eller ett annat system) ----------------------------------------------
def fight(g, minutes, every):
    """AXOS vill ha Force Charge, något annat sätter Self Use var `every` minut. Returnerar antal skrivningar."""
    current, writes = "Force Charge", 0
    for m in range(minutes):
        now = T0 + timedelta(minutes=m)
        if m and m % every == 0:
            current = "Self Use"
        ok, _ = g.decide("work_mode", current, "Force Charge", now)
        if ok:
            g.record("work_mode", now, "Force Charge")
            current = "Force Charge"
            writes += 1
    return writes


def test_a_tug_of_war_is_noticed_and_axos_backs_off():
    g = WriteGuard(min_interval_s=60)
    g.record("work_mode", T0, "Force Charge")
    writes = fight(g, 6 * 60, every=5)                     # sex timmar, ändras var femte minut
    assert g.conflict(T0 + timedelta(hours=6))
    assert writes <= 6 * 4 + 3                             # högst var femtonde minut efter de första
    assert writes < 6 * 60 / 5                             # i stället för en gång per ändring (72)


def test_one_change_from_the_app_is_not_a_conflict():
    g = WriteGuard(min_interval_s=60)
    g.record("work_mode", T0, "Force Charge")
    assert g.decide("work_mode", "Self Use", "Force Charge", T0 + timedelta(minutes=5))[0] is True
    assert not g.conflict(T0 + timedelta(minutes=5))


def test_conflict_goes_away_after_an_hour_of_peace():
    g = WriteGuard(min_interval_s=60)
    g.record("work_mode", T0, "Force Charge")
    fight(g, 60, every=5)
    assert g.conflict(T0 + timedelta(minutes=60))
    assert not g.conflict(T0 + timedelta(minutes=125))


def test_axos_own_changes_are_not_counted_as_someone_else():
    g = WriteGuard(min_interval_s=60)
    t = T0
    for mode in ("Force Charge", "Self Use", "Force Charge", "Self Use", "Force Charge"):
        current = "Self Use" if mode == "Force Charge" else "Force Charge"
        t += timedelta(minutes=15)
        ok, _ = g.decide("work_mode", current, mode, t)
        assert ok
        g.record("work_mode", t, mode)
    assert g.overrides_last_hour(t) == 0
