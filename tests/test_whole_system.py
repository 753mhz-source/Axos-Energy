"""Hela AXOS i simulering: väder som inte stämmer, prischocker, avbrott, trasig växelriktare.

Det här är riktig planerare, riktig styrning och riktigt billaddningsskydd mot ett simulerat hus (tests/sim_house.py).
Jämförelsen är alltid mot ett hus utan AXOS (växelriktaren i vanligt Self Use). Negativt tal = AXOS sparar pengar.
"""
import os
import random
import time

import pytest

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.core.planner import smooth_modes, valuable_discharge
from tests.sim_house import SimDriver, make_world, run, run_day


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


FULL = bool(os.environ.get("AXOS_FULL"))     # AXOS_FULL=1 kör hela svepet (ca 4 minuter); annars ett snabbt urval (ca 30 s)
SEEDS = range(1, 5) if FULL else range(1, 2)
SEASONS = ("winter", "spring", "summer") if FULL else ("winter",)


def diff(r):
    return r.adjusted - r.adjusted_baseline


# --- väder och priser ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("season", ["winter", "spring", "summer"])
def test_perfect_forecast_never_costs_more_than_doing_nothing(tmp_path, season):
    worst = max(diff(run(run_day(make_world(seed, season=season), tmp=tmp_path))) for seed in SEEDS)
    assert worst <= 1.0, worst


@pytest.mark.parametrize("weather", ["overcast", "zero", "erratic", "forecast_too_gloomy", "slightly_over", "slightly_under"])
def test_a_wrong_weather_forecast_costs_a_little_but_never_a_disaster(tmp_path, weather):
    results = [diff(run(run_day(make_world(seed, weather=weather, season=season), tmp=tmp_path)))
               for seed in range(1, 4 if FULL else 2) for season in SEASONS]
    assert max(results) <= 6.0, results                      # sämsta dygnet: några kronor
    assert sum(results) / len(results) <= 1.0, results       # i snitt sparar AXOS ändå (eller kostar högst en krona)


def test_a_single_quarter_price_spike_is_used_not_smoothed_away(tmp_path):
    """Regression: ett pristopp på en enda kvart jämnades ut till 'hold' och batteriet laddades aldrig ur just då."""
    r = run(run_day(make_world(1, prices="spiky", weather="perfect", season="winter", load="high"), tmp=tmp_path))
    assert diff(r) < -10.0, diff(r)
    assert r.modes.get("self_use", 0) >= 2


def test_smoothing_keeps_valuable_single_quarters_and_still_smooths_the_rest():
    modes = ["hold", "self_use", "hold", "hold", "self_use", "hold"]
    assert smooth_modes(modes, 2, None) == ["hold"] * 6
    assert smooth_modes(modes, 2, None, [False, True, False, False, False, False]) == ["hold", "self_use", "hold", "hold", "hold", "hold"]
    plan = [{"action": "discharge", "battery_power_kw": 1.7, "buy_price_sek_kwh": 13.0}] + \
           [{"action": "idle", "battery_power_kw": 0.0, "buy_price_sek_kwh": 1.5}] * 9 + \
           [{"action": "discharge", "battery_power_kw": 0.2, "buy_price_sek_kwh": 1.6}]
    assert valuable_discharge(plan) == [True] + [False] * 10                    # småplock är inte värt att låsa
    assert valuable_discharge([]) == []


@pytest.mark.parametrize("prices", ["flat", "negative_midday", "spiky", "rising"])
@pytest.mark.parametrize("season", ["winter", "summer"])
def test_odd_price_shapes(tmp_path, prices, season):
    r = run(run_day(make_world(4, prices=prices, season=season), tmp=tmp_path))
    assert diff(r) <= 2.5, diff(r)
    assert r.failures == 0 and not r.gave_up and r.writes <= 45
    if prices == "flat":
        assert r.grid_charged_kwh == 0.0                                   # inget skäl att köpa el och lagra den


def test_negative_prices_make_axos_better_not_worse(tmp_path):
    r = run(run_day(make_world(2, prices="negative_midday", season="winter"), tmp=tmp_path))
    assert diff(r) < -5.0


@pytest.mark.parametrize("load", ["tiny", "high"])
@pytest.mark.parametrize("cap,kw", [(5.0, 3.0), (25.0, 8.0)])
def test_small_and_big_houses_and_batteries(tmp_path, load, cap, kw):
    r = run(run_day(make_world(3, load=load, season="spring"), cfg={"battery_capacity_kwh": cap, "max_battery_power_kw": kw}, tmp=tmp_path))
    assert diff(r) <= 2.0 and r.failures == 0


@pytest.mark.parametrize("soc0", [0.0, 10.0, 100.0])
def test_starting_empty_or_full(tmp_path, soc0):
    r = run(run_day(make_world(6, season="winter"), soc0=soc0, tmp=tmp_path))
    assert r.min_soc_kwh >= 12.0 * 0.10 - 1e-6 or soc0 == 0.0
    assert r.max_soc_kwh <= 12.0 + 1e-6 and r.failures == 0


def test_random_worlds_across_everything(tmp_path):
    rnd = random.Random(20261217)
    results, writes = [], []
    for _ in range(18 if FULL else 6):
        kw = dict(prices=rnd.choice(["swedish", "flat", "negative_midday", "spiky", "rising"]),
                  weather=rnd.choice(["perfect", "overcast", "forecast_too_gloomy", "zero", "erratic", "slightly_over", "slightly_under"]),
                  season=rnd.choice(["summer", "spring", "winter", "none"]), load=rnd.choice(["normal", "high", "tiny"]))
        cfg = dict(battery_capacity_kwh=rnd.choice([5.0, 10.0, 15.0, 25.0]), max_battery_power_kw=rnd.choice([3.0, 5.0, 8.0]),
                   soc_min_pct=rnd.choice([10.0, 20.0]), soc_max_pct=rnd.choice([90.0, 100.0]))
        r = run(run_day(make_world(rnd.randrange(1000), **kw), cfg=cfg, soc0=rnd.choice([10.0, 50.0, 95.0]), tmp=tmp_path))
        results.append(diff(r))
        writes.append(r.writes)
        assert r.failures == 0 and not r.gave_up, (kw, cfg)
    assert max(results) <= 6.0 and sum(results) / len(results) < 0, results
    assert max(writes) <= 45                                              # sparar växelriktarens flashminne


# --- avbrott och fel -------------------------------------------------------------------------------------------------
def test_planning_dies_mid_day_inverter_goes_back_to_normal(tmp_path):
    r = run(run_day(make_world(5, season="winter"), fail_plan_after=20, tmp=tmp_path))
    assert r.final_mode == "self_use" and r.failures == 0                    # gammal plan = växelriktaren sköter sig själv
    assert diff(r) <= 1.0


def test_price_feed_missing_tomorrow_until_13_and_forever(tmp_path):
    base = run(run_day(make_world(5, season="winter"), tmp=tmp_path))
    late = run(run_day(make_world(5, season="winter"), tmp=tmp_path, tomorrow_from_q=52))
    never = run(run_day(make_world(5, season="winter"), tmp=tmp_path, tomorrow_from_q=999))
    for r in (late, never):
        assert r.failures == 0 and diff(r) <= 1.0
    assert diff(never) >= diff(base) - 1.0 or diff(never) < 0                # utan morgondagens priser blir det inte bättre än med


def test_inverter_stops_answering_for_hours_then_comes_back_and_axos_takes_control_again(tmp_path):
    """Tio timmar utan svar: AXOS ger upp, släpper, och tar tillbaka styrningen av sig själv när växelriktaren svarar."""
    r = run(run_day(make_world(5, season="winter"), driver_fail=(20, 60), tmp=tmp_path))
    assert not r.gave_up and r.failures == 0                               # styr igen i slutet av dygnet
    assert diff(r) <= 2.0


def test_a_short_inverter_hiccup_does_not_make_axos_give_up(tmp_path):
    r = run(run_day(make_world(5, season="winter"), driver_fail=(20, 22), tmp=tmp_path))
    assert not r.gave_up and r.failures == 0


@pytest.mark.parametrize("window", [(0, 24), (8, 56), (30, 70), (60, 90)])
def test_home_assistant_down_for_hours_is_survivable(tmp_path, window):
    """HA ligger nere: växelriktaren behåller sitt senaste läge tills HA kommer tillbaka. Det får kosta lite, aldrig mer än inget."""
    r = run(run_day(make_world(5, season="winter"), outage=window, tmp=tmp_path))
    assert r.final_mode in ("self_use", "hold", "grid_charge", "feed_in") and r.failures == 0
    assert diff(r) <= 3.0, diff(r)


async def test_controller_never_grid_charges_a_full_battery_or_below_minimum_power():
    from datetime import datetime, timezone
    now = datetime(2026, 6, 20, 3, 0, tzinfo=timezone.utc)
    driver = SimDriver()
    c = AxosController(driver, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)
    plan = lambda p: {"generated_at": now.isoformat(), "optimizer": {"current_decision": {"axos_mode": "grid_charge", "axos_power_kw": p}}}
    await c.tick(now, plan(5.0), soc_pct=99.5, load_kw=1.0, ev_kw=None)
    assert driver.mode != "grid_charge"
    await c.tick(now, plan(0.4), soc_pct=40.0, load_kw=1.0, ev_kw=None)
    assert driver.mode != "grid_charge"
    await c.tick(now, plan(5.0), soc_pct=40.0, load_kw=1.0, ev_kw=None)
    assert driver.mode == "grid_charge"


async def test_release_retries_after_giving_up_and_stops_when_it_works():
    from datetime import datetime, timedelta, timezone
    now = datetime(2026, 6, 20, 3, 0, tzinfo=timezone.utc)
    driver = SimDriver()
    c = AxosController(driver, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)
    plan = {"generated_at": now.isoformat(), "optimizer": {"current_decision": {"axos_mode": "hold", "axos_power_kw": 0.0}}}
    await c.tick(now, plan, soc_pct=50.0, load_kw=1.0, ev_kw=None)
    assert driver.mode == "hold"
    driver.fail = True
    for i in range(3):
        await c.tick(now + timedelta(seconds=60 * (i + 1)), plan, soc_pct=50.0, load_kw=1.0, ev_kw=None)
    assert c.report.gave_up and driver.mode == "hold"
    await c.tick(now + timedelta(minutes=6), plan, soc_pct=50.0, load_kw=1.0, ev_kw=None)      # fortfarande trasig: ingen ändring
    assert driver.mode == "hold"
    driver.fail = False
    await c.tick(now + timedelta(minutes=7), plan, soc_pct=50.0, load_kw=1.0, ev_kw=None)      # för tidigt (mindre än 5 min sedan försök)
    assert driver.mode == "hold"
    await c.tick(now + timedelta(minutes=12), plan, soc_pct=50.0, load_kw=1.0, ev_kw=None)
    assert driver.mode == "self_use" and c.report.action == "släppt"


async def test_home_assistant_keeps_trying_to_release_and_then_takes_control_back_by_itself(hass):
    """Efter tre fel i rad: växelriktaren släpps (försöks igen tills det går), och när den svarar igen tar AXOS
    tillbaka styrningen av sig själv. Förr krävdes att någon slog av och på Styr batteriet, så ett kort
    Modbus-avbrott kunde kosta en hel natts laddning (hittat i den realistiska simuleringen, tests/sim_real.py)."""
    from datetime import datetime, timedelta
    from custom_components.axos_energy.const import DOMAIN
    from tests.test_control_switch import setup
    from tests.test_integration import DATA
    entry = await setup(hass, data=DATA)
    c = hass.data[DOMAIN][entry.entry_id]
    driver = SimDriver()
    c.controller = AxosController(driver, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=100)
    c.async_update_listeners = lambda: None
    now = datetime.now().astimezone()
    c.data = {"generated_at": now.isoformat(), "optimizer": {"current_decision": {"axos_mode": "hold", "axos_power_kw": 0.0}}}
    await c.async_control_tick()
    assert driver.mode == "hold"
    driver.fail = True
    for _ in range(3):
        c.data["generated_at"] = datetime.now().astimezone().isoformat()
        await c.async_control_tick()
    ctrl = c.controller
    assert ctrl is not None and ctrl.report.gave_up and ctrl.release_pending and driver.mode == "hold"
    assert c._gave_up_alerted
    ctrl._last_release_try = now - timedelta(minutes=10)
    await c.async_control_tick()                                       # fortfarande trasig
    assert ctrl.release_pending and driver.mode == "hold"
    driver.fail = False
    ctrl._last_release_try = now - timedelta(minutes=10)
    await c.async_control_tick()
    assert driver.mode == "self_use" and not ctrl.release_pending and ctrl.report.gave_up
    ctrl.report.resume_at = datetime.now().astimezone() - timedelta(seconds=1)
    c.data["generated_at"] = datetime.now().astimezone().isoformat()
    await c.async_control_tick()
    assert not ctrl.report.gave_up and driver.mode == "hold" and not c._gave_up_alerted
