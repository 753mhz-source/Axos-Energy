"""Konstiga växelriktare och tröga batterier. Varje fall körs i den realistiska simuleringen (minut för minut, flera
dygn). AXOS får aldrig ge upp för gott, aldrig skriva till växelriktaren i en loop, aldrig planera med mer effekt än
batteriet klarar och aldrig rasa ner till en gräns som bara beror på ett tillfälligt fel."""
import dataclasses

import pytest

from tests.sim_real import Hardware, House, run, run_days

CONV = 7.143 / 7.5
HOME = Hardware(soc0_pct=20.0, taper_from_pct=75.0)          # som hemma: 15,6 kWh, 8,6 kW DC, bromsar mot fullt
REAL_AC = HOME.battery_dc_max_kw / CONV                       # ca 9,0 kW från nätet


def sim(days=4, **changes):
    return run(run_days(days, dataclasses.replace(HOME, **changes), House(3), seed=3, tmp=_tmp()))


def _tmp():
    import tempfile
    from pathlib import Path
    return Path(tempfile.mkdtemp())


def healthy(log, *, max_writes_per_day=200):
    assert not log.gave_up or log.failures_max < 99
    assert log.writes <= max_writes_per_day * (log.minutes / 1440), log.writes
    assert max(log.planning_kw[3:]) <= REAL_AC * 1.03, max(log.planning_kw[3:])


def test_commands_through_a_slow_cloud_two_minutes_late():
    log = sim(cmd_delay_min=2)
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw


def test_commands_through_a_very_slow_cloud_five_minutes_late():
    log = sim(cmd_delay_min=5)
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.75, log.learned_kw


def test_inverter_rejects_one_write_in_five():
    log = sim(write_fail_rate=0.2)
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw
    assert not log.gave_up or log.failures_max >= 3


def test_battery_that_sleeps_and_wakes_up_slowly():
    log = sim(wake_delay_min=4)
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw


def test_battery_that_refuses_to_charge_on_a_freezing_night_is_not_given_a_tiny_limit_for_ever():
    log = sim(days=5, cold_refuse_days=(1,))
    healthy(log)
    assert min(log.planning_kw[3:]) >= 3.5, min(log.planning_kw[3:])     # ingen gräns nära noll
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw              # tillbaka när det blivit varmare


def test_battery_power_sensor_that_freezes_for_hours():
    log = sim(frozen_power=((180, 420), (1620, 1860)))
    healthy(log)
    assert min(log.planning_kw[3:]) >= REAL_AC * 0.75, min(log.planning_kw[3:])


def test_battery_level_that_freezes_for_hours():
    log = sim(frozen_soc=((120, 400), (1560, 1800)))
    healthy(log)
    assert min(log.planning_kw[3:]) >= REAL_AC * 0.75, min(log.planning_kw[3:])


def test_power_sensor_with_the_opposite_sign_works_like_any_other():
    log = sim(power_sign_flipped=True)                     # AXOS läser beloppet, så tecknet spelar ingen roll
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw


def test_inverter_that_takes_the_command_but_never_charges():
    log = sim(ignores_charge=True)
    healthy(log)
    assert min(log.planning_kw) >= 7.5 * 0.99, min(log.planning_kw)     # noll leverans är inget tak


def test_hybrid_inverter_with_a_5_kw_ac_limit_and_a_strong_battery():
    log = sim(inverter_ac_max_kw=5.0)
    assert not log.gave_up
    assert max(log.planning_kw[3:]) <= 5.0 * 1.03, max(log.planning_kw[3:])
    assert log.learned_kw >= 5.0 * 0.85, log.learned_kw


def test_everything_at_once():
    log = sim(days=5, cmd_delay_min=3, write_fail_rate=0.1, wake_delay_min=3, noise_pct=4.0, soc_lag_min=3,
              dropouts=((300, 330), (2000, 2090)), reverts=(250, 1700), frozen_power=((3000, 3200),),
              restarts=(1500, 4000), counter_jumps=((1500, 10.0),))
    healthy(log)
    assert log.learned_kw >= REAL_AC * 0.7, log.learned_kw
    assert abs(log.capacity_kwh / HOME.capacity_kwh - 1) <= 0.12, log.capacity_kwh


# --- laddvakten: säger till när batteriet inte laddar, och aldrig annars ---------------------------------------------------
def test_watch_warns_when_the_inverter_never_charges():
    log = sim(days=2, ignores_charge=True)
    assert ("laddar_inte" in [a for _, a in log.charge_alerts]), log.charge_alerts
    assert log.charge_alerts[0][0] == 0                     # redan första natten


def test_watch_warns_on_a_freezing_night_and_clears_when_it_works_again():
    log = sim(days=4, cold_refuse_days=(1,))
    seq = [a for _, a in log.charge_alerts]
    assert "laddar_inte" in seq and seq.index("laddar_inte") < len(seq) - 1 and seq[-1] == "ok", log.charge_alerts
    assert all(d == 1 for d, a in log.charge_alerts if a == "laddar_inte")


def test_watch_is_happy_with_a_power_sensor_with_the_opposite_sign():
    log = sim(days=2, power_sign_flipped=True)
    assert [a for _, a in log.charge_alerts] == ["ok"], log.charge_alerts


@pytest.mark.parametrize("changes", [
    {}, {"cmd_delay_min": 5}, {"wake_delay_min": 4}, {"write_fail_rate": 0.2}, {"noise_pct": 5.0},
    {"soc_lag_min": 5}, {"taper_from_pct": 60.0}, {"taper_kind": "step", "taper_from_pct": 70.0},
    {"inverter_ac_max_kw": 3.0}, {"cold_days": (0, 1)}, {"frozen_power": ((100, 600),)},
    {"dropouts": ((200, 260),), "reverts": (300,)},
])
def test_watch_never_cries_wolf(changes):
    log = sim(days=3, **changes)
    assert "laddar_inte" not in [a for _, a in log.charge_alerts], (changes, log.charge_alerts)


# --- natten när klockan ställs om (23 och 25 timmar långa dygn) ------------------------------------------------------------
@pytest.mark.parametrize("start", ["2026-03-27", "2026-10-23"], ids=["till_sommartid", "till_vintertid"])
def test_the_night_the_clocks_change(start):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    t0 = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo("Europe/Stockholm"))
    log = run(run_days(4, HOME, House(3), seed=3, tmp=_tmp(), start=t0))
    healthy(log)
    assert not log.gave_up and log.failures_max == 0
    assert len(log.morning_soc) == 4 and min(log.morning_soc[1:]) >= 40, log.morning_soc
    assert log.learned_kw >= REAL_AC * 0.85, log.learned_kw
    assert "laddar_inte" not in [a for _, a in log.charge_alerts]
