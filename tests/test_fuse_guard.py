from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.fuse_guard import FuseGuard

T0 = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)


def amps(kw_per_phase):
    return [kw * 1000 / 230 for kw in kw_per_phase]


def test_quiet_night_leaves_plenty_of_room():
    g = FuseGuard(main_fuse_a=20)
    cap = g.update(T0, house_kw=None, phase_amps=amps([0.5 + 2.5, 0.4 + 2.5, 0.3 + 2.5]), battery_ac_kw=7.5)
    assert cap > 9 and not g.house_over


def test_one_heavy_phase_decides():
    g = FuseGuard(main_fuse_a=20)                         # ugn 1,5 kW + bastu på L1, batteriet laddar 7,5 kW
    cap = g.update(T0, house_kw=None, phase_amps=amps([0.3 + 2.0 + 1.5 + 2.5, 2.3 + 2.5, 2.3 + 2.5]), battery_ac_kw=7.5)
    worst_house_a = (0.3 + 2.0 + 1.5) * 1000 / 230
    assert abs(cap - (20 * 0.95 - worst_house_a) * 3 * 0.23) < 0.05
    assert cap < 7.5


def test_house_alone_over_the_fuse_asks_the_battery_to_help():
    g = FuseGuard(main_fuse_a=20)
    cap = g.update(T0, house_kw=None, phase_amps=amps([5.2, 2.0, 2.0]), battery_ac_kw=0.0)
    assert cap == 0.0 and g.house_over


def test_total_power_without_phase_sensors():
    g = FuseGuard(main_fuse_a=20)
    cap = g.update(T0, house_kw=9.0)
    assert abs(cap - (3 * 230 * 20 * 0.95 / 1000 - 9.0)) < 0.05


def test_cap_goes_down_at_once_and_up_slowly():
    g = FuseGuard(main_fuse_a=20)
    g.update(T0, house_kw=10.0)                            # tak ca 3,1 kW
    low = g.cap_kw
    caps = [g.update(T0 + timedelta(minutes=m), house_kw=1.0) for m in range(1, 8)]
    assert caps[0] == low and caps[1] == low               # två lugna minuter först
    assert all(b - a <= 1.0 + 1e-9 for a, b in zip(caps, caps[1:]))
    assert caps[-1] > low


def test_no_measurements_keeps_the_cap_until_they_return():
    g = FuseGuard(main_fuse_a=20)
    g.update(T0, house_kw=10.0)
    cap = g.cap_kw
    assert g.update(T0 + timedelta(minutes=5), house_kw=None) == cap        # behåller
    assert g.update(T0 + timedelta(minutes=11), house_kw=None) == cap       # fortfarande försiktigt (stresstest 3.2.1)
    assert not g.house_over
    assert not g.lost(T0 + timedelta(minutes=59))
    assert g.update(T0 + timedelta(minutes=61), house_kw=None) == cap       # 3.2.3: taket ligger kvar (notis)
    assert g.lost(T0 + timedelta(minutes=61))
    assert g.update(T0 + timedelta(hours=30), house_kw=None) == cap         # även efter ett dygn
    g.update(T0 + timedelta(hours=30, minutes=1), house_kw=1.0)
    assert not g.lost(T0 + timedelta(hours=30, minutes=1))                  # givarna tillbaka: allt som vanligt


def test_one_phase_visible_without_total_means_no_grid_charging():
    g = FuseGuard(main_fuse_a=20)
    assert g.update(T0, house_kw=None, phase_amps=[2.0]) == 0.0      # även vid uppstart: inte 11,7 kW
    assert g.partial and not g.house_over
    g.update(T0 + timedelta(minutes=1), house_kw=None, phase_amps=[2.0, 3.0, 2.5])
    assert not g.partial


def test_single_phase_grid():
    g = FuseGuard(main_fuse_a=25, phases=1)
    cap = g.update(T0, house_kw=3.0)
    assert abs(cap - (230 * 25 * 0.95 / 1000 - 3.0)) < 0.05
