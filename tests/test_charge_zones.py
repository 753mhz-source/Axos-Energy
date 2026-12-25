from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.charge_zones import ChargeZones

T0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)


def feed(z, n, soc, cmd, dc, start=T0):
    for m in range(n):
        z.observe(start + timedelta(minutes=m), cmd, dc, soc)


def test_nothing_known_means_no_curve():
    assert ChargeZones().points(9.0) == []


def test_battery_slowing_down_near_full_is_measured_per_zone():
    z = ChargeZones()
    feed(z, 12, 85.0, 9.0, 4.0 * 0.95)                    # tar 4 kW (nätsidan) vid 85 %
    feed(z, 12, 95.0, 9.0, 1.5 * 0.95)
    assert z.zone_kw(0) == 4.0 and z.zone_kw(1) == 1.5
    assert z.points(9.0) == [(78.0, 9.0), (84.0, 4.0), (95.0, 1.5)]


def test_taking_everything_asked_teaches_nothing_at_first():
    z = ChargeZones()
    feed(z, 30, 85.0, 4.0, 4.0 * 0.95)
    assert z.zone_kw(0) is None


def test_a_zone_can_rise_again_when_it_gets_warmer():
    z = ChargeZones()
    feed(z, 12, 85.0, 9.0, 3.0 * 0.95)                    # kallt: 3 kW
    assert z.zone_kw(0) == 3.0
    feed(z, 40, 85.0, 5.0, 5.0 * 0.95, start=T0 + timedelta(days=3))   # varmt: tar allt AXOS ber om (5 kW)
    assert z.zone_kw(0) > 3.0


def test_curve_never_rises_with_level():
    z = ChargeZones()
    feed(z, 12, 85.0, 9.0, 2.0 * 0.95)
    feed(z, 12, 95.0, 9.0, 3.0 * 0.95)                    # mätbrus: högre i den övre zonen
    pts = z.points(9.0)
    assert all(b[1] <= a[1] for a, b in zip(pts, pts[1:]))


def test_old_measurements_are_forgotten_after_two_weeks():
    z = ChargeZones()
    feed(z, 12, 85.0, 9.0, 3.0 * 0.95)
    feed(z, 1, 50.0, 9.0, 9.0, start=T0 + timedelta(days=15))          # en mätning långt senare (annan zon)
    z.observe(T0 + timedelta(days=15), 9.0, 2.0, 86.0)
    assert z.zone_kw(0) is None


def test_saved_and_restored():
    z = ChargeZones()
    feed(z, 12, 85.0, 9.0, 4.0 * 0.95)
    again = ChargeZones()
    again.restore(z.to_state())
    assert again.zone_kw(0) == 4.0
    broken = ChargeZones()
    broken.restore({"0": [["inte ett datum", "x"]]})
    assert broken.zone_kw(0) is None
