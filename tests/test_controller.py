"""Styrningen med en låtsasdrivrutin: vad skrivs, när, och vad händer när något går fel."""
from datetime import datetime, timedelta, timezone

import pytest

from custom_components.axos_energy.controller import AxosController, plan_age_s
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.drivers.base import Driver

NOW = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)


class Fake(Driver):
    capabilities = frozenset({"limit_discharge"})

    def __init__(self):
        self.calls = []
        self.fail = False

    def _rec(self, *c):
        if self.fail:
            raise RuntimeError("modbus nere")
        self.calls.append(c)

    async def grid_charge(self, power_kw): self._rec("grid_charge", round(power_kw, 2))
    async def hold(self, soc_pct): self._rec("hold", soc_pct)
    async def normal(self): self._rec("normal")
    async def limit_discharge(self, amps): self._rec("limit", amps)
    async def feed_in(self, soc_pct): self._rec("feed_in", soc_pct)


def plan(mode="self_use", power=0.0, age=60):
    return {"generated_at": (NOW - timedelta(seconds=age)).isoformat(),
            "optimizer": {"current_decision": {"axos_mode": mode, "axos_power_kw": power}}}


def make(**kw):
    d = Fake()
    return d, AxosController(d, EvProtector(EvConfig(**kw.pop("ev", {}))), soc_min_pct=10, soc_max_pct=100, **kw)


async def tick(c, p, soc=50.0, load=1.0, ev=None, now=NOW):
    return await c.tick(now, p, soc_pct=soc, load_kw=load, ev_kw=ev)


async def test_each_plan_mode_maps_to_the_right_driver_call():
    for mode, power, expected in (("grid_charge", 3.2, ("grid_charge", 3.2)), ("feed_in", 0, ("feed_in", 50)),
                                  ("self_use", 0, ("normal",)), ("hold", 0, ("hold", 50))):
        d, c = make()
        await tick(c, plan(mode, power))
        assert expected in d.calls, (mode, d.calls)


async def test_stale_or_missing_plan_releases_to_normal():
    for p in (None, plan(age=3000), {"generated_at": "skräp", "optimizer": {"current_decision": {}}}, {}):
        d, c = make()
        r = await tick(c, p)
        assert ("normal",) in d.calls and r.action == "normal", p


async def test_missing_or_garbage_soc_touches_nothing():
    for soc in (None, float("nan"), -4.0, 140.0):
        d, c = make()
        await tick(c, plan("grid_charge", 3), soc=soc)
        assert d.calls == [], soc


async def test_grid_charge_below_minimum_power_or_when_full_does_not_force_charge():
    d, c = make()
    await tick(c, plan("grid_charge", 0.4))
    assert d.calls == [("hold", 50)]
    d, c = make()
    await tick(c, plan("grid_charge", 3), soc=99.5)
    assert not [x for x in d.calls if x[0] == "grid_charge"]


async def test_self_use_at_the_floor_holds_instead():
    d, c = make()
    await tick(c, plan("self_use"), soc=9.5)          # strax under lägsta nivån: håll (9 % och lägre: skyddsnätet)
    assert d.calls == [("hold", 10)]


async def test_car_charging_freezes_battery_over_the_plan():
    d, c = make()
    await tick(c, plan("self_use"), soc=63.4, load=8.0, ev=7.0, now=NOW)
    await tick(c, plan("self_use"), soc=63.4, load=8.0, ev=7.0, now=NOW + timedelta(seconds=70))
    assert ("hold", 64) in d.calls
    assert c.report.ev_active and "bilen laddar" in c.report.reason


async def test_car_charging_does_not_block_a_planned_grid_charge():
    d, c = make()
    for i in (0, 70):
        await tick(c, plan("grid_charge", 4), soc=40, load=8, ev=7, now=NOW + timedelta(seconds=i),)
    assert ("grid_charge", 4.0) in d.calls


async def test_car_released_returns_to_the_plan():
    d, c = make()
    for s in (0, 70):
        await tick(c, plan("self_use"), soc=50, load=8, ev=7, now=NOW + timedelta(seconds=s))
    for s in (100, 200, 400):
        await tick(c, plan("self_use"), soc=50, load=1, ev=0.0, now=NOW + timedelta(seconds=s))
    assert not c.ev.active and d.calls[-1] == ("normal",)


async def test_driver_failures_are_survived_and_three_in_a_row_gives_up():
    d, c = make()
    d.fail = True
    for _ in range(2):
        r = await tick(c, plan("grid_charge", 3))
        assert r.action == "fel" and not r.gave_up
    r = await tick(c, plan("grid_charge", 3))
    assert r.gave_up
    d.fail = False
    d.calls.clear()
    await tick(c, plan("grid_charge", 3))
    assert d.calls == []          # har gett upp: rör inget förrän någon slår på den igen


async def test_a_success_resets_the_failure_counter():
    d, c = make()
    d.fail = True
    await tick(c, plan())
    await tick(c, plan())
    d.fail = False
    await tick(c, plan())
    d.fail = True
    await tick(c, plan())
    assert not c.report.gave_up


async def test_release_goes_to_normal_and_clears_ev_state():
    d, c = make()
    for s in (0, 70):
        await tick(c, plan(), soc=50, load=8, ev=7, now=NOW + timedelta(seconds=s))
    await c.release()
    assert ("normal",) in d.calls and ("limit", None) in d.calls and not c.ev.active


async def test_plan_age_handles_naive_and_garbage_timestamps():
    assert plan_age_s("2026-12-16T21:59:00", NOW) == pytest.approx(60)
    assert plan_age_s(None, NOW) is None and plan_age_s("x", NOW) is None


def fresh(t):
    """En färsk plan som vill nätladda, gjord vid tidpunkten t."""
    return {"generated_at": t.isoformat(), "optimizer": {"current_decision": {"axos_mode": "grid_charge", "axos_power_kw": 3}}}


async def test_takes_control_back_by_itself_with_growing_waits():
    """Ett kort avbrott ska inte stänga av AXOS för gott. Väntan: 10, 20, 40, sedan högst 60 minuter."""
    from custom_components.axos_energy.controller import RESUME_FIRST_MIN
    d, c = make()
    t = NOW
    waits = []
    for _ in range(5):
        d.fail = True
        while not c.report.gave_up:
            await tick(c, fresh(t), now=t)
            t += timedelta(minutes=1)
        waits.append(round((c.report.resume_at - t + timedelta(minutes=1)).total_seconds() / 60))
        d.fail = False
        await tick(c, fresh(c.report.resume_at), now=c.report.resume_at - timedelta(minutes=1))
        assert c.report.gave_up                                          # inte förrän väntan är slut
        t = c.report.resume_at
        await tick(c, fresh(t), now=t)
        assert not c.report.gave_up and d.calls[-1][0] == "grid_charge"  # tillbaka och laddar
        t += timedelta(minutes=1)
    assert waits == [RESUME_FIRST_MIN, 20, 40, 60, 60], waits


async def test_one_failure_right_after_taking_back_control_gives_up_again_at_once():
    """Och så länge växelriktaren inte ens kan släppas tar AXOS inte tillbaka styrningen."""
    d, c = make()
    d.fail = True
    for i in range(3):
        await tick(c, fresh(NOW + timedelta(minutes=i)), now=NOW + timedelta(minutes=i))
    first = c.report.resume_at
    assert c.report.gave_up and c.release_pending
    d.fail = False
    t = NOW + timedelta(minutes=8)
    await tick(c, fresh(t), now=t)                            # släppet lyckas, men väntan är inte slut
    assert c.report.gave_up and not c.release_pending and d.calls[-1] == ("normal",)
    d.fail = True
    await tick(c, fresh(first), now=first)                    # första försöket att ta tillbaka misslyckas
    assert c.report.gave_up and c.report.resume_at > first + timedelta(minutes=10)   # ger upp direkt, längre väntan


async def test_an_hour_without_errors_resets_the_wait_to_ten_minutes():
    d, c = make()
    t = NOW
    for _ in range(2):                                                  # två avbrott: väntan har vuxit till 40
        d.fail = True
        while not c.report.gave_up:
            await tick(c, fresh(t), now=t); t += timedelta(minutes=1)
        d.fail = False
        t = c.report.resume_at
        await tick(c, fresh(t), now=t)
    for m in range(61):
        await tick(c, fresh(t + timedelta(minutes=m)), now=t + timedelta(minutes=m))
    t += timedelta(minutes=62)
    d.fail = True
    while not c.report.gave_up:
        await tick(c, fresh(t), now=t); t += timedelta(minutes=1)
    assert round((c.report.resume_at - t + timedelta(minutes=1)).total_seconds() / 60) == 10


# --- belastningsskyddet ----------------------------------------------------------------------------------------------------
async def test_fuse_cap_lowers_the_charge_power():
    d, c = make()
    c.fuse_cap_kw = 3.2
    r = await tick(c, plan("grid_charge", 7.5))
    assert ("grid_charge", 3.2) in d.calls and r.fuse_limited and "huvudsäkringen" in r.reason


async def test_no_room_at_all_lets_the_battery_help_the_house():
    d, c = make()
    c.fuse_cap_kw = 0.4
    r = await tick(c, plan("grid_charge", 7.5))
    assert d.calls[-1] == ("normal",) and r.action == "self_use" and r.fuse_limited


async def test_house_over_the_fuse_overrides_a_hold():
    d, c = make()
    c.fuse_cap_kw, c.house_over_fuse = 0.0, True
    r = await tick(c, plan("hold"))
    assert d.calls[-1] == ("normal",) and r.fuse_limited


async def test_house_over_the_fuse_overrides_the_ev_freeze():
    d, c = make()
    c.fuse_cap_kw, c.house_over_fuse = 0.0, True
    r = await tick(c, plan("hold"), load=12.0, ev=7.0)
    assert d.calls[-1] == ("normal",) and r.fuse_limited


async def test_empty_battery_cannot_help_and_is_left_alone():
    d, c = make()
    c.fuse_cap_kw, c.house_over_fuse = 0.0, True
    r = await tick(c, plan("hold"), soc=10.0)
    assert r.action == "hold" and not r.fuse_limited


async def test_a_cap_above_the_plan_changes_nothing():
    d, c = make()
    c.fuse_cap_kw = 11.0
    r = await tick(c, plan("grid_charge", 7.5))
    assert ("grid_charge", 7.5) in d.calls and not r.fuse_limited


# --- skyddsnätet under lägsta nivån (natten 22-23 dec: batteriet gled ner till 5 %) ----------------------------------------
async def test_battery_below_the_minimum_is_charged_up_whatever_the_plan_says():
    d, c = make()
    r = await tick(c, plan("hold"), soc=6.0)
    assert d.calls[-1][0] == "grid_charge" and r.rescue and "skyddsnät" in r.reason


async def test_rescue_goes_on_until_two_points_above_the_minimum():
    d, c = make()
    await tick(c, plan("hold"), soc=8.0)
    r = await tick(c, plan("hold"), soc=11.0)              # över lägsta men inte över marginalen: fortsätter
    assert r.rescue
    r = await tick(c, plan("hold"), soc=12.0)              # framme: planen tar över igen
    assert not r.rescue and r.action == "hold"


async def test_just_at_the_minimum_is_not_a_rescue():
    d, c = make()
    r = await tick(c, plan("hold"), soc=10.0)
    assert not r.rescue and r.action == "hold"


async def test_rescue_works_without_a_plan_too():
    d, c = make()
    r = await tick(c, None, soc=5.0)
    assert r.rescue and d.calls[-1][0] == "grid_charge"


async def test_rescue_respects_the_main_fuse():
    d, c = make()
    c.fuse_cap_kw = 2.0
    r = await tick(c, plan("hold"), soc=5.0)
    assert ("grid_charge", 2.0) in d.calls and r.rescue
