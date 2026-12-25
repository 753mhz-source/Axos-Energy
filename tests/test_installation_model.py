from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core.installation_model import (
    CapacityEstimator, EvProfile, WarningPolicy)

T0 = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def cycle(est, true_kwh, start, swings=4, eff=0.95, temp_c=None, spacing_days=2):
    """Simulera hela laddningar och urladdningar för ett batteri med given verklig kapacitet."""
    soc, ch, dis = 10.0, 0.0, 0.0
    t = start
    est.update(soc, ch, dis, t, temp_c)
    for i in range(swings):
        target = 90.0 if i % 2 == 0 else 10.0
        step = target - soc
        energy = abs(step) / 100 * true_kwh
        if step > 0:
            ch += energy / eff
        else:
            dis += energy * eff
        soc = target
        t += timedelta(days=spacing_days)
        est.update(soc, ch, dis, t, temp_c)
    return t


SUMMER = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)
WINTER = datetime(2027, 1, 10, 12, tzinfo=timezone.utc)


def test_normal_aging_is_not_a_warning():
    # garanti 60 % efter 15 år = ca 2,7 % per år: 80 % kvar är helt normalt och ska inte varnas för
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 12.0, SUMMER, swings=8)
    assert abs(est.effective_kwh - 12.0) < 0.3
    assert est.status == "ok" and est.warning is None and est.health_pct == 80.0


def test_a_very_worn_battery_gets_a_warranty_warning():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 9.5, SUMMER, swings=8)          # 63 %
    assert est.status == "slitage" and "garantin" in est.warning


def test_a_far_too_large_entered_value_is_flagged_as_a_wrong_setting():
    est = CapacityEstimator(nominal_kwh=20.0)  # kunden skrev 20, batteriet är 10 kWh
    cycle(est, 10.0, SUMMER, swings=8)
    assert est.status == "fel_inställning" and "Auto" in est.warning


def test_too_small_entered_value_is_flagged():
    est = CapacityEstimator(nominal_kwh=8.0)   # kunden skrev 8, batteriet är 12
    cycle(est, 12.0, SUMMER, swings=8)         # 150 %
    assert est.status == "fel_inställning"


def test_fast_loss_over_months_is_warned_about_but_slow_loss_is_not():
    fast = CapacityEstimator(nominal_kwh=15.0)
    t = datetime(2026, 5, 15, 12, tzinfo=timezone.utc)
    for month, cap in enumerate([15.0, 14.7, 14.3, 14.0, 13.6, 13.3, 13.0, 12.7]):   # ca 4 % per månad
        cycle(fast, cap, t + timedelta(days=30 * month), swings=4)
    assert fast.loss_per_year_pct() > 6.0 and fast.status == "slitage"
    slow = CapacityEstimator(nominal_kwh=15.0)
    for month in range(9):                                       # 2,7 % per år
        cap = 15.0 * (1 - 0.027 * (month / 12))
        cycle(slow, cap, t + timedelta(days=30 * month), swings=4)
    assert slow.status == "ok" and slow.warning is None


def test_cold_winter_lowers_planning_capacity_but_gives_no_wear_warning():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 12.0, WINTER, swings=8)
    assert abs(est.effective_kwh - 12.0) < 0.3     # planeringen följer det aktuella värdet
    assert est.status == "kyla" and est.warning is None
    assert "kyla" in est.note


def test_capacity_recovers_in_spring_and_the_note_goes_away():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 12.0, WINTER, swings=8)
    cycle(est, 14.6, datetime(2027, 6, 1, 12, tzinfo=timezone.utc), swings=8)
    assert abs(est.effective_kwh - 14.6) < 0.3
    assert est.status == "ok" and est.warning is None and est.note is None


def test_real_wear_is_caught_by_next_summer_even_after_a_cold_winter():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 9.0, WINTER, swings=8)           # kall vinter, 60 %
    assert est.warning is None and est.status == "kyla"
    cycle(est, 9.5, datetime(2027, 7, 1, 12, tzinfo=timezone.utc), swings=8)   # fortfarande lågt i varmt väder
    assert est.status == "slitage"


def test_measured_temperature_beats_the_calendar():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 9.5, WINTER, swings=8, temp_c=18.0)    # uppvärmt förråd mitt i vintern
    assert est.status == "slitage"
    est2 = CapacityEstimator(nominal_kwh=15.0)
    cycle(est2, 12.0, SUMMER, swings=8, temp_c=2.0)   # kallt trots sommar
    assert est2.status == "kyla"


def test_southern_hemisphere_has_summer_in_december():
    est = CapacityEstimator(nominal_kwh=15.0, northern=False)
    cycle(est, 9.5, datetime(2026, 12, 15, 12, tzinfo=timezone.utc), swings=8)
    assert est.status == "slitage"


def test_uses_the_entered_value_until_enough_measurements():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 12.0, SUMMER, swings=2)
    assert est.effective_kwh == 15.0 and est.status == "lär" and est.warning is None


def test_healthy_battery_gives_no_warning():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 14.6, SUMMER, swings=8)
    assert est.status == "ok" and est.warning is None and abs(est.effective_kwh - 14.6) < 0.3


def test_wrong_direction_and_nonsense_are_discarded():
    est = CapacityEstimator(nominal_kwh=15.0)
    est.update(50, 100, 100, SUMMER)
    assert est.update(80, 100.1, 100, SUMMER + timedelta(days=1)) is None   # nivån steg 30, nästan ingen energi
    assert est.effective_kwh == 15.0


def test_counter_reset_restarts_the_window():
    est = CapacityEstimator(nominal_kwh=15.0)
    est.update(20, 500, 400, SUMMER)
    assert est.update(80, 0, 0, SUMMER + timedelta(days=1)) is None


def test_small_swings_are_ignored():
    est = CapacityEstimator(nominal_kwh=15.0)
    est.update(50, 0, 0, SUMMER)
    assert est.update(60, 1.6, 0, SUMMER + timedelta(days=1)) is None


def drive(profile, kw, minutes, start):
    t = start
    for _ in range(minutes):
        profile.observe(kw, t)
        t += timedelta(minutes=1)
    profile.observe(0.0, t)
    return t


def test_ev_profile_default_threshold_before_any_session():
    assert EvProfile().threshold_kw == 1.5 and EvProfile().typical_kw is None


def test_ev_profile_learns_slow_single_phase_charging():
    p = EvProfile()
    drive(p, 1.4, 60, T0)                          # 6 A enfas
    assert p.typical_kw == 1.4
    assert p.threshold_kw == 1.0                   # aldrig under 1 kW, och inte över 1,4: den detekteras


def test_ev_profile_adapts_to_a_new_faster_car():
    p = EvProfile()
    t = T0
    for _ in range(10):
        t = drive(p, 1.4, 30, t) + timedelta(hours=1)
    for _ in range(10):
        t = drive(p, 11.0, 30, t) + timedelta(hours=1)  # ny bil, trefas 16 A
    assert p.typical_kw == 11.0 and p.threshold_kw == 6.6


def test_short_blips_are_not_sessions():
    p = EvProfile()
    drive(p, 3.0, 3, T0)                           # 3 minuter: inte en laddning
    assert p.typical_kw is None


def test_two_cars_are_kept_apart():
    p = EvProfile()
    t = T0
    for _ in range(4):
        t = drive(p, 1.4, 30, t) + timedelta(hours=2)     # bil 1, långsam
        t = drive(p, 11.0, 30, t) + timedelta(hours=2)    # bil 2, trefas
    assert p.profiles == [1.4, 11.0]
    assert p.threshold_kw == 1.0                          # den långsamma bilen detekteras också


def test_similar_sessions_count_as_one_car():
    p = EvProfile()
    t = T0
    for kw in (10.8, 11.0, 11.2, 10.9):
        t = drive(p, kw, 30, t) + timedelta(hours=2)
    assert len(p.profiles) == 1


def test_wear_below_threshold_needs_two_weeks_of_warm_measurements():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 9.5, SUMMER, swings=4, spacing_days=2)      # 8 dagar: för kort tid
    assert est.status == "ok" and est.warning is None      # ännu ingen slitagevarning
    cycle(est, 9.5, SUMMER + timedelta(days=10), swings=8, spacing_days=2)
    assert est.status == "slitage"


def test_wrong_setting_text_points_to_datasheet_and_auto():
    est = CapacityEstimator(nominal_kwh=20.0)
    cycle(est, 10.0, SUMMER, swings=4)
    assert est.status == "fel_inställning"
    assert "Auto" in est.warning and "datablad" in est.warning


def test_a_warning_is_sent_once_per_season():
    p = WarningPolicy()
    assert p.should_notify("slitage", SUMMER) is True
    assert p.should_notify("slitage", SUMMER + timedelta(days=10)) is False
    assert p.should_notify("fel_inställning", SUMMER + timedelta(days=10)) is True   # annan sort
    assert p.should_notify("slitage", SUMMER + timedelta(days=130)) is True


def test_warning_policy_survives_a_restart():
    p = WarningPolicy()
    p.should_notify("slitage", SUMMER)
    q = WarningPolicy.from_state(p.state())
    assert q.should_notify("slitage", SUMMER + timedelta(days=5)) is False


# --- avvikande kapacitetsmätningar (natten 22 dec: 30,53 kWh för ett 16 kWh-batteri) --------------------------------------
def feed(est, values, start=SUMMER):
    """Mata in färdiga mätvärden (kWh) genom riktiga laddfönster på 80 enhetspoäng."""
    soc, ch, dis, t = 10.0, 0.0, 0.0, start
    est.update(soc, ch, dis, t)
    for i, kwh in enumerate(values):
        t += timedelta(hours=6)
        if soc < 50:
            ch += 0.8 * kwh / est.charge_efficiency
            soc = 90.0
        else:
            dis += 0.8 * kwh * est.discharge_efficiency
            soc = 10.0
        est.update(soc, ch, dis, t)
    return est


def test_one_absurd_measurement_is_thrown_away():
    est = feed(CapacityEstimator(nominal_kwh=16.0), [16.4, 16.7, 16.5, 30.53, 16.6])
    assert all(v < 20 for v in est._values()) and est.rejected == 1


def test_one_low_measurement_is_thrown_away():
    est = feed(CapacityEstimator(nominal_kwh=16.0), [16.4, 16.7, 16.5, 11.47, 16.6])
    assert min(est._values()) > 15 and est.rejected == 1


def test_three_agreeing_measurements_are_followed_even_if_far_off():
    # Gammalt batteri som plötsligt mäts mycket lägre (t.ex. en cell har gått sönder): tre i rad som är överens följs.
    est = feed(CapacityEstimator(nominal_kwh=16.0), [16.0, 16.1, 15.9, 10.0, 10.1, 9.9, 10.0, 10.05])
    assert abs(est.effective_kwh - 10.0) < 0.2


def test_scattered_outliers_are_not_followed():
    est = feed(CapacityEstimator(nominal_kwh=16.0), [16.0, 16.1, 15.9, 10.0, 30.0, 8.0, 16.0])
    assert abs(est.effective_kwh - 16.0) < 0.2


def test_a_very_old_battery_is_still_measured_correctly():
    est = CapacityEstimator(nominal_kwh=16.0)       # inskrivet nyvärde, batteriet har 45 % kvar
    cycle(est, 7.2, SUMMER, swings=8)
    assert abs(est.effective_kwh - 7.2) < 0.2


def test_a_wrong_entered_value_is_still_found():
    est = CapacityEstimator(nominal_kwh=8.0)        # kunden skrev 8, batteriet är 16
    cycle(est, 16.0, SUMMER, swings=8)
    assert abs(est.effective_kwh - 16.0) < 0.2 and est.status == "fel_inställning"


def test_old_outliers_are_cleaned_once_after_update_and_the_window_restarts():
    old = CapacityEstimator(nominal_kwh=16.0)
    t = SUMMER
    for v in (13.98, 16.41, 17.02, 15.27, 15.54, 16.74, 11.47, 30.53, 16.84, 16.54):   # som sparat hos en riktig anläggning
        old._estimates.append((t, v, True)); t += timedelta(hours=8)
    old._anchor = (40.0, 100.0, 80.0)
    new = CapacityEstimator(nominal_kwh=16.0)
    new._now = t
    new.restore(old.to_state())
    vals = new._values()
    assert 30.53 not in vals and 11.47 not in vals and 13.98 in vals and new._anchor is None
    # efter omstarten börjar fönstret om från de nya värdena, inte från det som sparades före
    assert new.update(60.0, 140.0, 80.0, t) is None and new._anchor == (60.0, 140.0, 80.0)


def test_cold_winter_drop_is_still_followed():
    est = CapacityEstimator(nominal_kwh=15.0)
    cycle(est, 15.0, SUMMER, swings=6)
    cycle(est, 11.0, WINTER, swings=8)              # -27 %: tre överens i rad följs
    assert abs(est.effective_kwh - 11.0) < 0.3


def test_charge_and_discharge_errors_cancel_out():
    """Förlustantagandet gör att laddning visar lite för lite och urladdning lite för mycket. Vägs de ihop blir det rätt."""
    est = CapacityEstimator(nominal_kwh=16.0)
    feed(est, [15.1, 16.4, 15.0, 16.5, 15.2, 16.3])       # laddning, urladdning, ...
    assert abs(est.effective_kwh - 15.7) < 0.15


def test_direction_survives_a_restart():
    est = CapacityEstimator(nominal_kwh=16.0)
    feed(est, [15.1, 16.4, 15.0, 16.5, 15.2, 16.3])
    again = CapacityEstimator(nominal_kwh=16.0)
    again._now = est._now
    again.restore(est.to_state())
    assert again.effective_kwh == est.effective_kwh


def test_old_saved_measurements_without_direction_still_work():
    est = CapacityEstimator(nominal_kwh=16.0)
    est._now = SUMMER
    est.restore({"estimates": [[SUMMER.isoformat(), 16.4, True], [SUMMER.isoformat(), 16.5, True],
                               [SUMMER.isoformat(), 16.6, True]], "anchor": None})
    assert est.effective_kwh == 16.5


def test_a_window_only_closes_when_the_battery_has_rested():
    """En batterinivå som släpar: mätfönstret avslutas först när batteriet vilat, så att nivån hunnit ikapp."""
    est = CapacityEstimator(nominal_kwh=16.0)
    t = SUMMER
    est.update(10.0, 0.0, 0.0, t, power_kw=0.0)                                # lugnt: fönstret börjar här
    assert est._anchor is not None
    got = est.update(40.0, 5.0, 0.0, t + timedelta(minutes=40), power_kw=7.0)   # mitt i laddningen: inget avslut
    assert got is None
    assert est.update(42.0, 5.3, 0.0, t + timedelta(minutes=44), power_kw=0.1) is None   # bara fyra minuter efter
    got = est.update(42.0, 5.3, 0.0, t + timedelta(minutes=47), power_kw=0.1)  # sju minuter efter laddningen
    assert got is not None and abs(got - 5.3 * 0.95 / 0.32) < 0.01


def test_without_a_power_sensor_windows_close_as_before():
    est = CapacityEstimator(nominal_kwh=16.0)
    est.update(10.0, 0.0, 0.0, SUMMER)
    assert est.update(40.0, 5.0, 0.0, SUMMER + timedelta(hours=1)) is not None
