from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.standby import StandbyLearner

T0 = datetime(2026, 12, 22, 22, 0, tzinfo=timezone.utc)


def idle_night(s, start, soc0, soc1, hours, cap=15.6):
    steps = int(hours * 4)
    for k in range(steps + 1):
        soc = round(soc0 - (soc0 - soc1) * k / steps)       # nivån visas i hela procent
        s.observe(start + timedelta(minutes=15 * k), soc, 0.0, cap)


def test_a_night_standing_still_gives_the_self_consumption():
    s = StandbyLearner()
    idle_night(s, T0, 10, 5, 8)                                # som natten 22-23 dec
    idle_night(s, T0 + timedelta(days=1), 10, 5, 8)
    assert s.kw is not None and 0.08 <= s.kw <= 0.12           # ca 0,1 kW


def test_nothing_is_learned_while_the_battery_works():
    s = StandbyLearner()
    for k in range(40):
        s.observe(T0 + timedelta(minutes=15 * k), 60 - k, 1.2, 15.6)   # laddar ur till huset
    assert s.kw is None


def test_one_measurement_is_not_enough():
    s = StandbyLearner()
    idle_night(s, T0, 10, 8, 3)                                # en enda sänkning på 2 procentenheter
    assert s.kw is None and len(s._values) == 1


def test_implausibly_large_drain_is_ignored():
    s = StandbyLearner()
    idle_night(s, T0, 50, 20, 2)                               # 2,3 kW utan effekt: sensorfel
    idle_night(s, T0 + timedelta(days=1), 50, 20, 2)
    assert s.kw is None


def test_saved_and_restored():
    s = StandbyLearner()
    idle_night(s, T0, 10, 5, 8)
    idle_night(s, T0 + timedelta(days=1), 10, 5, 8)
    again = StandbyLearner()
    again.restore(s.to_state())
    assert again.kw == s.kw
    broken = StandbyLearner()
    broken.restore({"values": [["x", "y"]]})
    assert broken.kw is None
