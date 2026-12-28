"""Fynd från det oberoende 4.0.1-testet (omgång 30–34), rättade i 4.0.4. Ett test per fynd, så att de inte kommer
tillbaka: säkringsskyddet, provladdningens budget, effektavgiften i planen, bakåtställd klocka och laddzonernas
sparade tider. Billaddningens planvalidering testas i Home Assistant i test_audit_401_ev nedan."""
from datetime import datetime, timedelta, timezone

import pytest

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core import battery_optimizer
from custom_components.axos_energy.core.charge_zones import ChargeZones
from custom_components.axos_energy.core.energy_day import EnergyDay
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.core.fuse_guard import FuseGuard
from custom_components.axos_energy.core.peak import PeakRules, PeakTracker
from custom_components.axos_energy.core.power_learn import PowerLimitLearner
from tests.test_controller import Fake, plan

T = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)


def amps_after_charge(phases, room_kw, battery_ac_kw):
    """Den värsta fasen när laddningen ersätter batteriets nuvarande effekt (balanserad trefas, cos φ = 1)."""
    return max(phases) + (room_kw - battery_ac_kw) * 1000 / (3 * 230)


# ------------------------------------------------------------------ säkringsskyddet


def test_a_battery_that_discharges_gives_less_room_not_more():
    g = FuseGuard(main_fuse_a=20, phases=3)
    phases = [14, 12, 10]
    discharging = g.headroom_kw(house_kw=None, phase_amps=phases, battery_ac_kw=-3.0)
    unknown = g.headroom_kw(house_kw=None, phase_amps=phases, battery_ac_kw=0.0)
    assert 0 < discharging < unknown
    # Laddar batteriet med hela marginalen när urladdningen upphör ligger värsta fasen ändå på marginalen.
    assert amps_after_charge(phases, discharging, -3.0) <= 20 * g.margin + 0.01
    # Ingen marginal alls (huset nära gränsen medan batteriet hjälper): ingen nätladdning.
    assert g.headroom_kw(house_kw=None, phase_amps=[18, 15, 12], battery_ac_kw=-3.0) < 0


def test_a_hidden_phase_is_bounded_by_the_load_before_solar():
    g = FuseGuard(main_fuse_a=20, phases=3)
    # Två synliga faser säljer ut (solen), den tredje syns inte och tar husets 5,75 kW.
    room = g.headroom_kw(house_kw=0.0, phase_amps=[-15, -15], battery_ac_kw=0.0, gross_load_kw=5.75)
    assert room <= 0.0
    # Utan sol och utan export: samma beräkning som förut.
    assert g.headroom_kw(house_kw=1.0, phase_amps=[4, 4], battery_ac_kw=0.0, gross_load_kw=1.0) > 3.0


# ------------------------------------------------------------------ provladdningens budget


async def test_zero_from_the_probe_budget_stops_charging_and_never_falls_back_to_the_plan():
    for value in (0.0, 0.05):
        d = Fake()
        c = AxosController(d, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)
        c.power_for_command = lambda _kw, v=value: v
        r = await c.tick(T, plan("grid_charge", 2.0), soc_pct=40, load_kw=1.0, ev_kw=None)
        assert not any(call[0] == "grid_charge" for call in d.calls), (value, d.calls)
        assert r.action == "hold"


async def test_a_broken_callback_still_falls_back_to_the_valid_plan():
    d = Fake()
    c = AxosController(d, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)
    c.power_for_command = lambda _kw: float("nan")
    await c.tick(T, plan("grid_charge", 2.0), soc_pct=40, load_kw=1.0, ev_kw=None)
    assert ("grid_charge", 2.0) in d.calls


def test_a_new_plan_above_the_probe_value_is_debited_at_what_is_actually_asked():
    l = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    end = T + timedelta(minutes=30)
    assert l.probe_window(T, 40, 2.0, 1.0, end)
    asked = []
    for minute in range(1, 15):
        now = T + timedelta(minutes=minute)
        planned = 8.0 if minute >= 3 else 2.0
        on = l.probe_window(now, 40, planned, 1.0, end)
        asked.append(l.command_kw(planned) if on or l._throttle_kw is not None else 0.0)
    # Summan av det som begärdes (en minut per steg) går aldrig över blockets budget, 1 kWh, mer än ett steg.
    assert sum(k / 60 for k in asked) <= 1.0 + 8.0 * 90 / 3600


# ------------------------------------------------------------------ effektavgiften i planen


def _plan_with_fee(fee_per_kw, scale=1.0):
    slots = [{"start": (T + timedelta(minutes=15 * i)).isoformat(), "buy_price_sek_kwh": 0.2 * scale,
              "sell_price_sek_kwh": 0.0, "solar_kw": 0.0, "load_kw": 4.0} for i in range(4)]
    peak = {"weights": [1.0] * 4, "periods": ["p"] * 4, "groups": ["g"] * 4, "period_h": 0.25,
            "energy_so_far": {}, "price_per_kw": {"g": fee_per_kw * scale}, "base_kw": {"g": 0.0}}
    return battery_optimizer.optimize({
        "soc_start_pct": 10, "slot_hours": 0.25, "slots": slots, "peak": peak,
        "battery": {"capacity_kwh": 10, "soc_min_pct": 10, "soc_max_pct": 100, "max_charge_kw": 5,
                    "max_discharge_kw": 5, "degradation_sek_per_kwh": 0.1},
        "grid": {"main_fuse_a": 20, "phases": 3}})


@pytest.mark.parametrize("fee", [40.0, 300.0])
@pytest.mark.parametrize("scale", [1.0, 10.0])
def test_a_high_demand_fee_never_makes_the_plan_leave_the_house_without_power(fee, scale):
    res = _plan_with_fee(fee, scale)
    assert all(p["shortfall_kw"] == 0 for p in res["plan"]), res["plan"]


# ------------------------------------------------------------------ bakåtställd klocka


def _feed(e, t, kw=3.0):
    e.feed(t, solar_kw=0, load_kw=kw, battery_kw=0, grid_kw=kw, buy_price=0.7)


def test_energy_already_counted_is_never_counted_again_after_the_clock_goes_back():
    e = EnergyDay()
    for s in (0, 60, 0, 60, 120):
        _feed(e, T + timedelta(seconds=s))
    assert e.today["import_kwh"] == pytest.approx(0.1)


def test_a_short_rollback_over_the_new_month_keeps_last_month():
    e = EnergyDay()
    t = datetime(2026, 1, 31, 23, 58, tzinfo=timezone.utc)
    for s in (0, 60, 120, 180):
        _feed(e, t + timedelta(seconds=s))
    before = e.all_months()["2026-01"]["import_kwh"]
    for s in (60, 180, 240):
        _feed(e, t + timedelta(seconds=s))
    assert e.all_months()["2026-01"]["import_kwh"] == pytest.approx(before)


def test_peaks_survive_a_rollback_and_minutes_are_not_counted_twice():
    p = PeakTracker(PeakRules(enabled=True, price_high_kw=100, period_min=15, count=1))
    for s, kw in ((0, 2), (60, 2), (120, 2), (60, 12), (120, 12), (180, 2)):
        p.record(T + timedelta(seconds=s), kw)
    assert p.covered_h <= 3 / 60 + 1e-9
    q = PeakTracker(PeakRules(enabled=True, price_high_kw=100, period_min=15, count=1))
    t = datetime(2026, 2, 1, 0, tzinfo=timezone.utc)
    for s in range(0, 901, 60):
        q.record(t + timedelta(seconds=s), 8)
    top = q.top()
    q.record(t - timedelta(seconds=60), 3)
    q.record(t + timedelta(seconds=960), 3)
    assert q.top() == top


# ------------------------------------------------------------------ laddzonerna


def test_a_saved_time_without_timezone_does_not_break_learning():
    now = datetime.now(timezone.utc)
    z = ChargeZones()
    z.restore({"0": [[(now - timedelta(minutes=2)).replace(tzinfo=None).isoformat(), 2.0]]})
    z.observe(now, 6, 2, 84)                     # gav TypeError (naiv och medveten tid) före 4.0.4


# ------------------------------------------------------------------ billaddningen följer bara en giltig plan


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")
async def test_audit_401_ev_only_a_valid_current_plan_may_pause_the_charger(hass):
    from pytest_homeassistant_custom_component.common import async_mock_service

    from custom_components.axos_energy.const import DOMAIN
    from tests.test_control_switch import setup
    from tests.test_ev_charge import CHARGER, fake_plan
    from tests.test_integration import DATA

    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    off = async_mock_service(hass, "switch", "turn_off")
    async_mock_service(hass, "switch", "turn_on")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 10.0
    t = datetime.now().astimezone()
    home = str(hass.config.currency).upper()

    wrong_currency = fake_plan(0.0, at=t)
    wrong_currency["currency"] = "EUR" if home != "EUR" else "SEK"
    future = fake_plan(0.0, at=t + timedelta(minutes=10))
    old_quarter = fake_plan(0.0, at=t)
    old_quarter["optimizer"]["plan"] = [
        {"start": (t - timedelta(minutes=15)).isoformat(), "ev_kw": 0.0},
        {"start": t.isoformat(), "ev_kw": 6.0}]
    for bad in (wrong_currency, future, old_quarter):
        c.data = bad
        await c._ev_tick(t, None)
        assert not off, bad
    # En giltig plan för just nu som vill vänta får fortfarande pausa.
    good = fake_plan(0.0, at=t)
    good["currency"] = home
    c.data = good
    await c._ev_tick(t, None)
    assert len(off) == 1


# ------------------------------------------------------------------ fler fynd ur den äldre testbanken


def test_a_replaced_battery_sensor_with_opposite_sign_is_relearned_quickly():
    from custom_components.axos_energy.core.energy_day import BatterySign
    s = BatterySign.from_dict({"charge_positive": True, "votes": 3})
    base = T.timestamp()
    for j in range(4):                      # fyra fönster: negativ effekt medan nivån stiger (minus = laddar)
        for i in range(11):
            s.feed(base + 660 * j + i * 60, -2, 50 + i * 0.2)
    assert s.signed_discharge(-2) == -2


def test_the_other_system_battery_does_not_stand_still_while_its_data_is_missing():
    from custom_components.axos_energy.core.comparison import ComparisonEngine
    from tests.test_comparison import P
    e = ComparisonEngine()
    kw = dict(solar_kw=0.0, sell=0.1, mode="self_use", power_kw=0.0, plan_age_s=10.0, real_soc=50.0, p=P)
    e.tick(T, load_kw=1.0, buy=0.2, other_kw=1.0, other_on=True, **kw)
    for i in range(1, 61):                  # en timme utan värde från det andra systemet
        e.tick(T + timedelta(minutes=i), load_kw=8.0, buy=0.2, other_kw=None, other_on=True, **kw)
    assert abs(e.state["soc"]["other"] - e.state["soc"]["self_use"]) < 0.01


async def test_a_probe_start_is_saved_at_once_so_a_restart_cannot_give_a_second_one():
    from custom_components.axos_energy.model_runtime import ModelRuntime
    saved = {}

    class Mem:
        async def async_save(self, data):
            saved.clear()
            saved.update(data)

    m = ModelRuntime.__new__(ModelRuntime)
    m._store, m._dirty, m._last_save = Mem(), True, None
    from custom_components.axos_energy.core.charge_zones import ChargeZones
    from custom_components.axos_energy.core.installation_model import (CapacityEstimator, EfficiencyEstimator,
                                                                       EvProfile, WarningPolicy)
    from custom_components.axos_energy.core.standby import StandbyLearner
    m.capacity, m.efficiency, m.ev, m.zones = CapacityEstimator(16), EfficiencyEstimator(), EvProfile(), ChargeZones()
    m.standby, m.warnings, m._saved_power = StandbyLearner(), WarningPolicy(), None
    m.missing_idx, m.thanked, m.type_noted, m.first_seen = -1, False, False, None
    m.power = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    await m.async_save(T, force=True)
    assert m.power.probe_window(T + timedelta(minutes=1), 40, 1.0, 3.0)
    await m.async_save(T + timedelta(minutes=1))          # inom tio minuter: sparas ändå, eftersom provet startade
    assert saved["power_probe_day"] == (T + timedelta(minutes=1)).date().isoformat()


# ------------------------------------------------------------------ priserna


def _generic(hass, unit, rows, currency="EUR", extra=None):
    from custom_components.axos_energy.data import build_live_input
    from tests.test_stress_data import CONF
    hass.config.currency = currency
    hass.states.async_set("sensor.price", "1", {"raw_today": rows, "raw_tomorrow": [], "unit_of_measurement": unit,
                                                **(extra or {})})
    hass.states.async_set("sensor.soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.load", "1.0", {"unit_of_measurement": "kW"})
    return build_live_input(hass, CONF)["prices"]["today"]


def _row(v, start=T):
    return {"start": start.isoformat(), "end": (start + timedelta(minutes=15)).isoformat(), "value": v}


@pytest.mark.parametrize("unit", ["kr/kWh", "$/kWh", "øre/kWh"])
async def test_an_ambiguous_currency_sign_is_not_taken_as_euro(hass, unit):
    with pytest.raises(ValueError):
        _generic(hass, unit, [_row(0.2)])
    assert _generic(hass, "kr/kWh", [_row(0.2)], currency="SEK")          # kr i ett hem med kronor fungerar


async def test_duplicate_quarters_give_the_same_price_in_any_order(hass):
    a = _generic(hass, "EUR/kWh", [_row(0.2), _row(0.9)])
    b = _generic(hass, "EUR/kWh", [_row(0.9), _row(0.2)])
    assert a[0]["value"] == b[0]["value"] == 0.9


async def test_an_unreadable_end_time_is_not_turned_into_a_quarter(hass):
    from custom_components.axos_energy import prices
    day = T.date()
    s, _e, _n = prices.market_day_quarters(day, "SE3")
    key = ("entry", "SE3", "EUR", day)
    c = prices.CorePriceSource(hass)
    c._merge(key, day, "SE3", [{"start": s.isoformat(), "end": "not-a-date", "value": 0.2}])
    assert not c._days.get(key)


# ------------------------------------------------------------------ säkringsskyddet, slumpade hus


def test_random_houses_charging_never_pushes_a_phase_over_the_fuse():
    """30 000 slumpade hus: alla faser synliga eller en dold, sol på en fas eller jämnt, batteriet laddar eller inte
    (riktningen okänd för skyddet). Laddningen som skyddet tillåter får aldrig ta en fas över gränsen."""
    import random
    rng, volt = random.Random(4041), 230
    for _ in range(30000):
        g = FuseGuard(main_fuse_a=rng.choice([16, 20, 25, 35]), phases=3)
        house = [rng.uniform(0, 30) for _ in range(3)]
        pv = [0.0, 0.0, 0.0]
        if rng.random() < 0.5:
            pv[rng.randrange(3)] = rng.uniform(0, 32)
        else:
            pv = [rng.uniform(0, 12)] * 3
        batt = rng.uniform(0, 8) if rng.random() < 0.5 else 0.0
        meas = [h - p + batt * 1000 / (3 * volt) for h, p in zip(house, pv)]
        hidden = rng.randrange(4)                       # 3 = alla faser syns
        vis = [m for j, m in enumerate(meas) if j != hidden]
        gross = sum(house) * volt / 1000
        net = max(0.0, gross - sum(pv) * volt / 1000)
        room = g.headroom_kw(house_kw=net, phase_amps=vis, battery_ac_kw=0.0, gross_load_kw=gross,
                             battery_max_ac_kw=batt)
        cmd = max(0.0, room or 0.0)
        lim = g.fuse_a() * g.margin
        before = [h - p for h, p in zip(house, pv)]
        after = [b + cmd * 1000 / (3 * volt) for b in before]
        assert not any(abs(a) > lim + 1e-6 and abs(a) > abs(b) + 1e-9 for a, b in zip(after, before)), \
            (house, pv, batt, hidden, room)
