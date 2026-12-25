"""Tolv påhittade batterier som beter sig olika: storlek, maxeffekt, inbromsning mot fullt (mjuk eller i trappsteg,
tidig eller sen), kyla, långsam uppstart, brus, släpande eller hoppande batterinivå och begränsning vid låg nivå.
AXOS ska för vart och ett hitta det verkliga taket ungefär, aldrig planera över det och aldrig rasa ner till
inbromsningens värden. Startvärdet är 7,5 kW för alla, så små batterier måste hittas uppifrån."""
import pytest

from tests.sim_real import Hardware, House, run, run_days

CONV = 7.143 / 7.5

BATTERIES = {
    "litet_5kwh_2_5kw":        Hardware(capacity_kwh=5.0, battery_dc_max_kw=2.5, cold_dc_max_kw=2.5, taper_from_pct=85.0),
    "medel_10kwh_5kw_tidig":   Hardware(capacity_kwh=10.0, battery_dc_max_kw=5.0, cold_dc_max_kw=5.0, taper_from_pct=65.0),
    "som_hemma_kallt_100":     Hardware(taper_from_pct=72.0, cold_days=(1,)),
    "trappsteg_vid_80":        Hardware(taper_from_pct=80.0, taper_kind="step"),
    "trappsteg_vid_70":        Hardware(taper_from_pct=70.0, taper_kind="step", battery_dc_max_kw=6.0, cold_dc_max_kw=6.0),
    "sen_inbromsning_95":      Hardware(taper_from_pct=95.0),
    "stort_20kwh_starkt":      Hardware(capacity_kwh=20.0, battery_dc_max_kw=9.5, cold_dc_max_kw=9.5, taper_from_pct=80.0),
    "langsam_uppstart":        Hardware(ramp_kw_per_min=0.8, taper_from_pct=75.0),
    "brusigt_5_procent":       Hardware(noise_pct=5.0, taper_from_pct=75.0),
    "nivan_slapar_5_min":      Hardware(soc_lag_min=5, taper_from_pct=70.0),
    "nivan_hoppar_vid_85":     Hardware(soc_jump_at=85.0, taper_from_pct=75.0),
    "trog_under_15_procent":   Hardware(low_soc_below=15.0, low_soc_kw=2.0, soc0_pct=10.0, taper_from_pct=80.0),
}


def real_ceiling_ac(hw: Hardware) -> float:
    return min(hw.inverter_ac_max_kw, hw.battery_dc_max_kw / CONV)


@pytest.mark.parametrize("name", sorted(BATTERIES))
def test_unknown_battery(name, tmp_path):
    hw = BATTERIES[name]
    if hw.soc0_pct == 30.0:
        hw.soc0_pct = 20.0
    log = run(run_days(6, hw, House(3), seed=3, tmp=tmp_path))
    real = real_ceiling_ac(hw)
    lowest_ok = (hw.cold_dc_max_kw / CONV if hw.cold_days else real) * 0.85
    measured = log.planning_kw[3:]                       # de första timmarna gäller startvärdet (7,5 kW för alla)
    assert max(measured) <= real * 1.03, (name, real, max(measured))                     # aldrig över verkligheten
    assert log.learned_kw >= real * 0.85, (name, real, log.learned_kw)                   # hittar taket ungefär
    after_first = log.planning_kw[24:]
    assert min(after_first) >= min(lowest_ok, 7.5 * 0.85) or min(after_first) >= lowest_ok, (name, min(after_first))
    assert not log.gave_up and log.failures_max < 3, name


@pytest.mark.parametrize("name", sorted(BATTERIES))
def test_unknown_battery_capacity_is_measured_about_right(name, tmp_path):
    import dataclasses
    hw = dataclasses.replace(BATTERIES[name], soc0_pct=20.0 if BATTERIES[name].soc0_pct == 30.0 else BATTERIES[name].soc0_pct)
    log = run(run_days(6, hw, House(3), seed=3, tmp=tmp_path))
    # Laddning och urladdning vägs ihop så att förlustantagandet tar ut sig självt, och ett mätfönster avslutas bara
    # efter en snabb laddning (så att en släpande batterinivå hunnit ikapp): inom 3 % (förut ca +5 %). Med en nivå som
    # släpar hela fem minuter: inom 5 % (förut 6–11 %).
    limit = 0.05 if hw.soc_lag_min else 0.03
    assert abs(log.capacity_kwh / hw.capacity_kwh - 1) <= limit, (name, log.capacity_kwh)


def test_restarts_and_jumping_counters_do_not_ruin_the_capacity(tmp_path):
    """Som 22 dec: Home Assistant startas om (säkerhetsuppdatering) och batteriets laddräknare har hoppat medan HA var
    nere. Hoppen får inte påverka någon mätning alls, och kapaciteten ska ändå bli rätt."""
    import dataclasses
    calm = dataclasses.replace(BATTERIES["som_hemma_kallt_100"], soc0_pct=20.0)
    jumps = tuple((m, 12.0) for m in range(200, 8400, 397))          # ungefär var sjunde timme, olika klockslag
    restarts = dataclasses.replace(calm, restarts=tuple(m for m, _ in jumps))
    rough = dataclasses.replace(restarts, counter_jumps=jumps)           # hoppet sker medan HA är nere
    a = run(run_days(6, restarts, House(3), seed=3, tmp=tmp_path))
    b = run(run_days(6, rough, House(3), seed=3, tmp=tmp_path))
    assert b.capacity_estimates == a.capacity_estimates
    assert abs(b.capacity_kwh / calm.capacity_kwh - 1) <= 0.10, b.capacity_kwh


def test_entered_capacity_far_too_high_is_corrected_by_measurements(tmp_path):
    import dataclasses
    hw = dataclasses.replace(BATTERIES["medel_10kwh_5kw_tidig"], soc0_pct=20.0)
    log = run(run_days(6, hw, House(3), seed=3, tmp=tmp_path, nominal_kwh=16.0))   # skrev 16, batteriet är 10
    assert abs(log.capacity_kwh / 10.0 - 1) <= 0.10, log.capacity_kwh


@pytest.mark.parametrize("name", sorted(BATTERIES))
def test_unknown_battery_never_gets_a_false_not_charging_alarm(name, tmp_path):
    import dataclasses
    hw = dataclasses.replace(BATTERIES[name], soc0_pct=20.0 if BATTERIES[name].soc0_pct == 30.0 else BATTERIES[name].soc0_pct)
    log = run(run_days(4, hw, House(3), seed=3, tmp=tmp_path))
    assert "laddar_inte" not in [a for _, a in log.charge_alerts], (name, log.charge_alerts)
