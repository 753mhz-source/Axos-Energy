from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.charge_watch import NOT_CHARGING, OK, ChargeWatch

T0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)


def feed(w, minutes, soc_step, kw, soc0=30.0, start=T0, cmd=7.5):
    soc, out = soc0, []
    for m in range(minutes):
        r = w.observe(start + timedelta(minutes=m), True, cmd, kw, soc)
        if r:
            out.append(r)
        soc += soc_step
    return out, soc


def test_level_standing_still_while_charging_is_reported():
    w = ChargeWatch()
    out, _ = feed(w, 40, 0.0, 0.0)
    assert out == [NOT_CHARGING] and w.level_pct == 30.0


def test_normal_charging_is_ok():
    w = ChargeWatch()
    out, _ = feed(w, 40, 0.8, 7.1)
    assert out == [OK]


def test_negative_power_with_rising_level_is_charging_too():
    w = ChargeWatch()                                       # sensorer med omvänt tecken: beloppet räknas
    out, _ = feed(w, 40, 0.8, -7.1)
    assert out == [OK]


def test_scattered_quarters_are_added_up():
    w = ChargeWatch()
    out = []
    for q in range(3):                                     # tre kvartar med en timme emellan
        o, _ = feed(w, 15, 0.0, 0.0, start=T0 + timedelta(hours=q))
        out += o
    assert out == [NOT_CHARGING]


def test_nearly_full_says_nothing():
    w = ChargeWatch()
    out, _ = feed(w, 60, 0.0, 0.0, soc0=96.0)
    assert out == []


def test_reported_once_per_episode_and_cleared_when_it_works():
    w = ChargeWatch()
    a, _ = feed(w, 40, 0.0, 0.0)
    b, _ = feed(w, 40, 0.0, 0.0, start=T0 + timedelta(hours=13))      # nästa natt, fortfarande trasigt: tyst
    c, _ = feed(w, 40, 0.8, 7.0, start=T0 + timedelta(hours=26))      # fungerar igen
    d, _ = feed(w, 40, 0.0, 0.0, start=T0 + timedelta(hours=39))      # trasigt igen: säg till igen
    assert (a, b, c, d) == ([NOT_CHARGING], [], [OK], [NOT_CHARGING])


def test_unclear_cases_wait_for_more_minutes():
    w = ChargeWatch()
    out, _ = feed(w, 40, 0.025, 0.0)                       # +1 % på 40 minuter: varken stilla eller tydligt
    assert out == []
