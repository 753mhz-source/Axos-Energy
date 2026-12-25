"""Hela nätter och dygn mot en realistisk anläggning (tests/sim_real.py): förluster, uppstart, Modbus som hackar,
växelriktare som hoppar till Self Use, kyla och enfaslaster. Testerna kontrollerar det som spelar roll i verkligheten."""
from pathlib import Path

import pytest

from tests.sim_real import Hardware, House, run, run_days

DAY = 1440
REAL_AC_CEILING = 8.6 / (7.143 / 7.5)          # batteriets tak räknat som effekt från nätet: ca 9,03 kW


def nights(tmp: Path, days=4, hw=None, house=None, seed=1):
    return run(run_days(days, hw or Hardware(), house or House(seed), seed=seed, tmp=tmp))


def test_a_normal_week_finds_the_real_ceiling_and_never_plans_above_it(tmp_path):
    log = nights(tmp_path, days=5)
    assert abs(log.learned_kw - REAL_AC_CEILING) <= 0.15, log.learned_kw
    assert max(log.planning_kw) <= REAL_AC_CEILING * 1.02, max(log.planning_kw)
    assert min(log.planning_kw) >= 7.5                                   # sjunker aldrig under startvärdet
    assert log.failures_max == 0 and not log.gave_up


def test_the_battery_is_as_full_in_the_morning_as_the_plan_promised(tmp_path):
    """Planen räknar med 95 % in. Verkligheten ger lite mindre (förlust + uppstart). Skillnaden får vara liten."""
    log = nights(tmp_path, days=5)
    pairs = list(zip(log.planned_morning_soc[1:], log.morning_soc[1:]))   # första natten startade mitt i
    assert pairs and all(real >= planned - 6.0 for planned, real in pairs), pairs


def test_the_inverter_flash_is_not_worn_out(tmp_path):
    log = nights(tmp_path, days=5)
    assert log.writes / 5 <= 60, log.writes                              # skrivningar per dygn


def test_modbus_dropouts_never_lower_the_limit_and_axos_takes_control_back(tmp_path):
    """Kort hack (2 min) och långt avbrott (15 min) mitt i nattens laddning."""
    hw = Hardware(dropouts=((DAY + 60, DAY + 75), (DAY + 150, DAY + 152), (2 * DAY + 40, 2 * DAY + 41)))
    log = nights(tmp_path, days=4, hw=hw)
    assert min(log.planning_kw) >= 7.5
    assert not log.gave_up or log.morning_soc[-1] > 40, log.morning_soc    # tog tillbaka styrningen
    assert all(soc > 40 for soc in log.morning_soc[1:]), log.morning_soc  # batteriet laddades ändå varje natt


def test_inverter_jumping_back_to_self_use_by_itself_is_corrected_within_two_minutes(tmp_path):
    hw = Hardware(reverts=(DAY + 50, DAY + 140, 2 * DAY + 70))
    log = nights(tmp_path, days=3, hw=hw)
    assert log.reverts_fixed_within and max(log.reverts_fixed_within) <= 2, log.reverts_fixed_within


def test_cold_nights_lower_the_limit_but_not_below_what_the_cold_battery_takes(tmp_path):
    hw = Hardware(cold_days=(1, 2))
    log = nights(tmp_path, days=4, hw=hw)
    cold_ac = 5.0 / (7.143 / 7.5)
    assert min(log.planning_kw) >= cold_ac * 0.95, min(log.planning_kw)
    assert all(soc > 40 for soc in log.morning_soc[1:]), log.morning_soc


def test_a_battery_weaker_than_the_start_value_is_found_from_above(tmp_path):
    """Startvärdet 7,5 kW men batteriet tar bara 4 kW (DC). Planen ska komma ner till verkligheten."""
    hw = Hardware(battery_dc_max_kw=4.0, cold_dc_max_kw=4.0)
    log = nights(tmp_path, days=3, hw=hw)
    assert abs(log.learned_kw - 4.0 / (7.143 / 7.5)) <= 0.3, log.learned_kw


SAUNA_OVEN_KETTLE = [(DAY + 30, DAY + 90, 0, 2.3), (DAY + 40, DAY + 80, -1, 6.0), (DAY + 35, DAY + 70, 1, 3.0)]


def test_the_main_fuse_is_protected_on_every_phase_with_phase_sensors(tmp_path):
    """Bastu (trefas), ugn och vattenkokare (enfas) samtidigt som nattens laddning. Utan skydd blev det 35 A på en
    fas i en halvtimme. Med strömsensorer per fas sänks laddningen inom en minut, och batteriet hjälper huset när
    ingen laddning ryms. En säkring tål en kort överlast, men aldrig mer än två minuter i följd."""
    log = nights(tmp_path, days=2, house=House(4, extra=SAUNA_OVEN_KETTLE))
    # Det enda som får återstå: huset ensamt (bastu + vattenkokare på samma fas) över säkringen när batteriet redan
    # är på sin lägsta nivå. Det kan ingen batteristyrning ändra på.
    assert log.fuse_avoidable_run <= 2, (log.fuse_avoidable_run, log.fuse_max_run, log.max_phase_a)
    assert log.max_phase_a < 23.0, log.max_phase_a                         # utan skydd: 35 A


def test_without_any_protection_the_same_night_overloads_a_phase(tmp_path):
    """Kontroll av testet ovan: samma natt utan skydd ger den kända överlasten."""
    log = nights(tmp_path, days=2, hw=Hardware(fuse_sensors="none"), house=House(4, extra=SAUNA_OVEN_KETTLE))
    assert log.fuse_max_run >= 10, log.fuse_max_run


def test_with_only_total_house_power_a_three_phase_sauna_is_handled(tmp_path):
    """Utan fassensorer ser skyddet husets totala effekt. En trefasig bastu (jämnt fördelad) klarar det."""
    sauna = [(DAY + 30, DAY + 120, -1, 9.0)]
    log = nights(tmp_path, days=2, hw=Hardware(fuse_sensors="total"), house=House(4, extra=sauna))
    assert log.fuse_avoidable_run <= 2, (log.fuse_avoidable_run, log.max_phase_a)


def test_the_fuse_guard_gives_the_charge_back_when_the_sauna_is_off(tmp_path):
    log = nights(tmp_path, days=3, house=House(4, extra=SAUNA_OVEN_KETTLE))
    assert min(log.morning_soc[1:]) >= 40, log.morning_soc                 # laddningen hann ikapp efteråt
    assert log.learned_kw >= 8.0, log.learned_kw                          # sänkningen lärde inte in ett lågt tak


def test_the_same_run_twice_gives_exactly_the_same_result(tmp_path):
    hw = Hardware(dropouts=((DAY + 60, DAY + 75),), reverts=(DAY + 140,), cold_days=(2,))
    a = nights(tmp_path / "a", days=3, hw=hw)
    b = nights(tmp_path / "b", days=3, hw=hw)
    assert a == b


def test_battery_slowing_down_towards_full_is_not_taken_for_a_ceiling(tmp_path):
    """Natten 21-22 dec hos en riktig anläggning: laddning till 100 % i ett kallt förråd. Batteriet började bromsa
    långt under 90 % och HEOS 2.3.9 trodde att taket var 3,9 kW. Inbromsningen mot fullt får inte sänka gränsen."""
    for start in (70.0, 75.0, 80.0, 85.0):
        hw = Hardware(taper_from_pct=start, soc0_pct=20.0)
        log = nights(tmp_path, days=3, hw=hw)
        assert min(log.planning_kw) >= 7.5, (start, log.planning_kw)


def test_battery_slowing_down_on_a_cold_night_is_not_taken_for_a_ceiling(tmp_path):
    hw = Hardware(taper_from_pct=70.0, cold_days=(1,), soc0_pct=20.0)
    log = nights(tmp_path, days=3, hw=hw)
    cold_ac = 5.0 / (7.143 / 7.5)
    assert min(log.planning_kw) >= cold_ac * 0.95, log.planning_kw


def test_charge_zones_make_the_morning_forecast_closer_to_reality(tmp_path):
    """Ett batteri som bromsar från 75 %: med fart-zoner vet planen hur fullt batteriet faktiskt hinner bli."""
    errs, costs = {}, {}
    for learn in (False, True):
        log = nights(tmp_path / str(learn), days=6, hw=Hardware(soc0_pct=20.0, taper_from_pct=75.0, learn_zones=learn),
                     house=House(3), seed=3)
        errs[learn] = sum(abs(p - a) for p, a in zip(log.planned_morning_soc[2:], log.morning_soc[2:]))
        costs[learn] = log.cost_sek
        if learn:
            assert log.zones[0] is not None and log.zones[0] < 8.0, log.zones
    assert errs[True] < errs[False] * 0.85, errs
    assert costs[True] <= costs[False] + 1.0, costs


# --- batteriet får aldrig glida under lägsta nivån (natten 22-23 dec: 10 % -> 5 %) ------------------------------------------
NIGHT_22_DEC = dict(flat_prices=True, standby_kw=0.1, low_soc_below=6.0, low_soc_kw=0.4, soc0_pct=30.0)


def test_the_night_of_22_december_as_it_was(tmp_path):
    """Kontroll av testet nedan: som HEOS 2.3.10 och AXOS 3.1.0 gled batteriet under lägsta nivån."""
    log = nights(tmp_path, days=3, hw=Hardware(**NIGHT_22_DEC, axos_3_1_0=True))
    assert log.min_soc_pct < 8.0, log.min_soc_pct


def test_a_battery_that_draws_power_itself_never_slides_below_the_minimum(tmp_path):
    """Samma nätter med AXOS 3.1.1: planen räknar med egenförbrukningen och fyller på i tid."""
    log = nights(tmp_path, days=4, hw=Hardware(**NIGHT_22_DEC))
    assert log.min_soc_pct >= 9.5, log.min_soc_pct
    assert log.standby_kw is not None and 0.06 <= log.standby_kw <= 0.15, log.standby_kw
    assert not log.gave_up


def test_a_battery_found_at_5_percent_is_charged_back_up(tmp_path):
    hw = Hardware(**{**NIGHT_22_DEC, "soc0_pct": 5.0})
    log = nights(tmp_path, days=2, hw=hw)
    assert log.morning_soc[0] >= 10.0, log.morning_soc
    assert not log.gave_up


def test_the_self_consumption_costs_almost_nothing(tmp_path):
    a = nights(tmp_path / "a", days=4, hw=Hardware(flat_prices=True, soc0_pct=30.0, standby_kw=0.0))
    b = nights(tmp_path / "b", days=4, hw=Hardware(**NIGHT_22_DEC))
    # 0,1 kW i fyra dygn är 9,6 kWh. Det ska kosta ungefär vad den energin kostar, inte mer.
    assert b.cost_sek - a.cost_sek <= 9.6 * 1.7 * 1.3, (a.cost_sek, b.cost_sek)
