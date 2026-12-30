from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.connection_watch import BACK, LOST, ConnectionWatch, Source

T0 = datetime(2026, 12, 30, 13, 0, tzinfo=timezone.utc)


def src(ok=True, last=T0, label="batterinivån", integ="FoxESS - Modbus", stale=30):
    return Source("sensor.soc", label, integ, ok, last, timedelta(minutes=stale))


def test_a_short_blip_is_not_reported():
    w = ConnectionWatch()
    assert w.observe(T0 + timedelta(minutes=1), [src(ok=False, last=T0)]) is None
    assert w.observe(T0 + timedelta(minutes=3), [src(ok=True, last=T0 + timedelta(minutes=3))]) is None


def test_lost_contact_names_what_and_where_then_comes_back():
    # 30 dec 2026: värdena från FoxESS Modbus stannade, och dashboarden visade 0,00 kW utan förklaring.
    w = ConnectionWatch()
    events = [w.observe(T0 + timedelta(minutes=m), [src(ok=False, last=T0)]) for m in range(1, 8)]
    assert events.count(LOST) == 1
    assert w.integrations == ["FoxESS - Modbus"] and "otillgänglig" in w.problems[0]
    back = T0 + timedelta(minutes=9)
    assert w.observe(back, [src(ok=True, last=back)]) == BACK


def test_a_sensor_that_stops_reporting_counts_as_lost():
    w = ConnectionWatch()
    now = T0 + timedelta(minutes=40)
    assert w.observe(now, [src(ok=True, last=T0)]) == LOST          # 40 min utan rapport, gränsen är 30
    assert "har inte uppdaterats sedan" in w.problems[0]
