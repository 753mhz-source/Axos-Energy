from custom_components.axos_energy.core.power_learn import PowerLimitLearner


from datetime import datetime, timedelta, timezone

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def run(learner, real_max, rounds=40, start=T0, step_minutes=1):
    t = start
    for _ in range(rounds):
        for _ in range(learner.window):
            cmd = learner.limit_kw
            learner.observe(cmd, min(cmd, real_max), soc_pct=50, now=t)
            t += timedelta(minutes=step_minutes)
    return learner


def test_finds_a_ceiling_above_the_users_guess():
    # kunden skrev 6,0 men batteriet klarar 6,3
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0), real_max=6.3)
    assert l.settled and abs(l.limit_kw - 6.3) <= 0.1


def test_lowers_an_overoptimistic_guess():
    l = run(PowerLimitLearner(limit_kw=8.0, hard_max_kw=10.0), real_max=6.3)
    assert l.settled and abs(l.limit_kw - 6.3) <= 0.1


def test_never_exceeds_hard_max():
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=7.0), real_max=12.0)
    assert l.limit_kw == 7.0 and l.settled


def test_ignores_samples_when_battery_nearly_full():
    l = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    for _ in range(50):
        l.observe(6.0, 2.0, soc_pct=97)   # avtagande effekt nära full
    assert l.limit_kw == 6.0


def test_ignores_samples_when_not_commanding_the_limit():
    l = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    for _ in range(50):
        l.observe(3.0, 3.0, soc_pct=50)   # begärde bara 3 kW: säger inget om taket
    assert l.limit_kw == 6.0


def test_stops_probing_once_the_ceiling_is_found():
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0), real_max=6.3)
    found = l.limit_kw
    run(l, real_max=6.3, rounds=20)
    assert l.limit_kw == found and l.settled


def test_reset_starts_learning_again():
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0), real_max=6.3)
    l.reset()
    run(l, real_max=7.5)
    assert abs(l.limit_kw - 7.5) <= 0.1


def test_an_average_over_the_window_decides_not_a_single_sample():
    l = PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0)
    for actual in (6.0, 6.0, 5.9, 6.0, 6.0):   # 5,98 kW: inom 3 %, klarade det
        l.observe(6.0, actual, 50)
    assert l.limit_kw > 6.0


from custom_components.axos_energy.core.power_learn import resolve_start_kw


def test_manual_value_is_used_as_start():
    assert resolve_start_kw(6.0, 8.0) == 6.0


def test_zero_means_auto_and_uses_detected_value():
    assert resolve_start_kw(0, 7.5) == 7.5
    assert resolve_start_kw(None, 7.5) == 7.5


def test_zero_without_detection_starts_cautiously():
    assert resolve_start_kw(0, None) == 3.0


def test_a_degrading_battery_lowers_the_limit_even_after_it_settled():
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0), real_max=6.3)
    assert l.settled and abs(l.limit_kw - 6.3) <= 0.1
    run(l, real_max=5.2, start=T0 + timedelta(days=400), rounds=5)   # efter några år levererar det mindre
    assert abs(l.limit_kw - 5.2) <= 0.1


def test_an_upgraded_battery_is_found_again_after_the_reprobe_interval():
    l = run(PowerLimitLearner(limit_kw=6.0, hard_max_kw=10.0), real_max=6.3)
    found = l.limit_kw
    run(l, real_max=9.0, start=T0 + timedelta(days=5), rounds=10)    # för tidigt: ingen ny provning
    assert l.limit_kw == found
    run(l, real_max=9.0, start=T0 + timedelta(days=8), rounds=40)    # efter en vecka provar den igen
    assert abs(l.limit_kw - 9.0) <= 0.2


def test_works_slowly_for_drift_over_years():
    l = PowerLimitLearner(limit_kw=6.0, hard_max_kw=12.0)
    real = 6.3
    t = T0
    for year in range(6):
        for month in range(12):
            run(l, real_max=real, start=t, rounds=12)
            t += timedelta(days=31)
        real -= 0.3                                                  # batteriet tappar effekt varje år
    assert abs(l.limit_kw - 4.8) <= 0.2     # det batteriet levererade under sista året


# --- omprov: nästa dygn efter en sänkning, annars varje vecka -------------------------------------------------------
def test_reprobes_after_a_week_when_nothing_dropped():
    l = run(PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0), real_max=8.6)
    assert l.settled and abs(l.limit_kw - 8.6) <= 0.1 and l.next_reprobe_days == 7
    run(l, real_max=9.5, start=T0 + timedelta(days=6), rounds=10)    # sex dygn: för tidigt
    assert abs(l.limit_kw - 8.6) <= 0.1
    run(l, real_max=9.5, start=T0 + timedelta(days=7, hours=1), rounds=40)
    assert abs(l.limit_kw - 9.5) <= 0.2


def test_climbing_to_the_ceiling_is_not_counted_as_a_drop():
    # 8,3 -> 8,7 klarar sig (8,6 är inom 3 %), 9,1 gör det inte: landar på 8,6. Det är ingen sänkning.
    l = run(PowerLimitLearner(limit_kw=8.3, hard_max_kw=12.0), real_max=8.6)
    assert l.settled and abs(l.limit_kw - 8.6) <= 0.1
    assert l.next_reprobe_days == 7


def test_a_cold_night_is_retried_the_next_day():
    l = run(PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0), real_max=8.6)
    cold = T0 + timedelta(days=2)
    run(l, real_max=5.0, start=cold, rounds=4)                       # -30: batteriet orkar bara 5 kW (två fönster bekräftar)
    assert abs(l.limit_kw - 5.0) <= 0.1 and l.settled and l.next_reprobe_days == 1
    run(l, real_max=8.6, start=cold + timedelta(hours=12), rounds=10)   # samma dygn: ingen ny provning
    assert abs(l.limit_kw - 5.0) <= 0.1
    run(l, real_max=8.6, start=cold + timedelta(days=1, hours=1), rounds=40)  # varmt igen nästa dag
    assert abs(l.limit_kw - 8.6) <= 0.1 and l.next_reprobe_days == 7


def test_still_cold_the_next_day_waits_a_week():
    l = run(PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0), real_max=8.6)
    cold = T0 + timedelta(days=2)
    run(l, real_max=5.0, start=cold, rounds=4)
    assert l.next_reprobe_days == 1
    run(l, real_max=5.0, start=cold + timedelta(days=1, hours=1), rounds=40)   # fortfarande trögt
    assert abs(l.limit_kw - 5.0) <= 0.1 and l.settled and l.next_reprobe_days == 7
    run(l, real_max=8.6, start=cold + timedelta(days=4), rounds=10)    # tre dygn senare: väntar fortfarande
    assert abs(l.limit_kw - 5.0) <= 0.1
    run(l, real_max=8.6, start=cold + timedelta(days=8, hours=2), rounds=40)
    assert abs(l.limit_kw - 8.6) <= 0.1


def test_reset_forgets_the_drop_rule():
    l = run(PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0), real_max=8.6)
    run(l, real_max=5.0, start=T0 + timedelta(days=2), rounds=4)
    assert l.next_reprobe_days == 1
    l.reset()
    assert l.next_reprobe_days == 7 and not l.settled


# --- planen räknar aldrig med ett provvärde ----------------------------------------------------------------------------
def test_the_plan_never_counts_on_an_untested_probe_value():
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0)
    assert l.planning_kw == 7.5                       # inget uppmätt än: startvärdet
    for _ in range(l.window):
        l.observe(7.5, 7.5, 50)                       # 7,5 klarades: provar 7,88
    assert l.limit_kw > 7.5
    assert l.planning_kw == 7.5                       # planen räknar fortfarande bara med det bevisade
    assert l.command_kw(7.5) == l.limit_kw            # men vid full effekt ber AXOS om provvärdet
    assert l.command_kw(4.0) == 4.0                   # och mindre än full effekt ber den om precis det planen vill


def test_a_failed_probe_never_reaches_the_plan():
    l = run(PowerLimitLearner(limit_kw=8.3, hard_max_kw=12.0), real_max=8.6)
    plans = []
    l2 = PowerLimitLearner(limit_kw=8.3, hard_max_kw=12.0)
    t = T0
    for _ in range(40):
        plans.append(l2.planning_kw)
        for _ in range(l2.window):
            cmd = l2.command_kw(l2.planning_kw)
            l2.observe(cmd, min(cmd, 8.6), soc_pct=50, now=t)
            t += timedelta(minutes=1)
    assert max(plans) <= 8.6 + 1e-9                   # planen räknade aldrig med mer än batteriet faktiskt gav
    assert abs(l2.limit_kw - 8.6) <= 0.1 and abs(l2.planning_kw - 8.6) <= 0.1 and l2.settled
    assert abs(l.limit_kw - l2.limit_kw) <= 0.1


def test_weekly_reprobe_keeps_the_plan_on_the_proven_value():
    l = run(PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0), real_max=8.6)
    proven = l.planning_kw
    t = T0 + timedelta(days=8)
    for _ in range(l.window):                         # veckoprovet: klarar fortfarande 8,6
        cmd = l.command_kw(l.planning_kw)
        l.observe(cmd, min(cmd, 8.6), soc_pct=50, now=t)
        t += timedelta(minutes=1)
    assert l.planning_kw == proven                    # provar uppåt, men planen räknar med det bevisade


# --- riktiga förluster: begärd effekt (från nätet) är inte vad batteriet får ------------------------------------------
def run_lossy(learner, ac_max, ratio, rounds=40, start=T0):
    """Växelriktaren tar högst ac_max kW från nätet och batteriet får ratio av det (omvandlingsförlust)."""
    t = start
    seen_plans = []
    for _ in range(rounds):
        seen_plans.append(learner.planning_kw)
        for _ in range(learner.window):
            cmd = learner.command_kw(learner.planning_kw)
            learner.observe(cmd, min(cmd, ac_max) * ratio, soc_pct=50, now=t)
            t += timedelta(minutes=1)
    return seen_plans


def test_real_night_7_5_kw_gives_7_14_kw_in_the_battery_and_must_not_spiral_down():
    """Verkligt fall 2026-12-21: AXOS bad om 7,5 kW, batteriet fick 7,143 kW. Gränsen får inte sjunka."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    plans = run_lossy(l, ac_max=10.0, ratio=7.143 / 7.5, rounds=60)
    assert min(plans) >= 7.5                                   # aldrig under startvärdet
    assert l.limit_kw >= 9.5                                   # klättrar mot växelriktarens 10 kW


def test_old_behaviour_would_have_spiralled_this_is_the_regression():
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0)     # efficiency 1.0: som före rättningen
    plans = run_lossy(l, ac_max=10.0, ratio=0.952, rounds=20)
    assert min(plans) >= 7.0                                   # spärren stoppar spiralen även med fel antagande
    assert abs(l.efficiency - 0.952) < 0.01                    # och lär sig förlusten


def test_loss_bigger_than_assumed_is_learned_not_taken_as_a_ceiling():
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    plans = run_lossy(l, ac_max=10.0, ratio=0.88, rounds=40)
    assert min(plans) >= 6.9                                   # högst ett felsteg innan förlusten känns igen
    assert abs(l.efficiency - 0.88) < 0.01
    assert l.limit_kw >= 7.0


def test_a_real_battery_ceiling_is_still_found_with_losses():
    # batteriet tar högst 6,0 kW (DC); förlust 5 %: motsvarar 6,3 kW från nätet
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    t = T0
    for _ in range(40):
        for _ in range(l.window):
            cmd = l.command_kw(l.planning_kw)
            l.observe(cmd, min(cmd * 0.95, 6.0), soc_pct=50, now=t)
            t += timedelta(minutes=1)
    assert l.settled and abs(l.limit_kw - 6.3) <= 0.15, l.limit_kw


def test_a_ceiling_found_with_losses_climbs_back_when_the_battery_recovers():
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    t = T0
    for real_dc in (5.0, 5.0, 5.0):                            # kall natt
        for _ in range(l.window * 4):
            cmd = l.command_kw(l.planning_kw)
            l.observe(cmd, min(cmd * 0.95, real_dc), soc_pct=50, now=t)
            t += timedelta(minutes=1)
    low = l.limit_kw
    assert low < 6.0
    run_lossy(l, ac_max=9.0, ratio=0.95, rounds=60, start=t + timedelta(days=8))   # veckoprovet
    assert l.limit_kw >= 8.5 and l.limit_kw > low


# --- sänk inte för snabbt (natten 21-22 dec) -----------------------------------------------------------------------------
def test_one_bad_window_never_lowers_the_limit():
    l = PowerLimitLearner(limit_kw=7.9, hard_max_kw=12.0, efficiency=0.95)
    for _ in range(l.window):
        l.observe(7.9, 3.7, soc_pct=60)
    assert l.limit_kw == 7.9


def test_two_windows_showing_the_same_ceiling_lower_it():
    l = PowerLimitLearner(limit_kw=7.9, hard_max_kw=12.0, efficiency=0.95)
    for _ in range(2 * l.window):
        l.observe(7.9, 5.7, soc_pct=60)
    assert abs(l.limit_kw - 6.0) <= 0.05


def test_power_falling_during_the_window_is_a_battery_slowing_down_not_a_ceiling():
    l = PowerLimitLearner(limit_kw=7.9, hard_max_kw=12.0, efficiency=0.95)
    kw = 7.0
    for _ in range(4 * l.window):
        l.observe(7.9, kw, soc_pct=70)
        kw -= 0.25
    assert l.limit_kw == 7.9 and l.tapered_windows >= 1


def test_above_78_percent_nothing_is_learned():
    l = PowerLimitLearner(limit_kw=7.9, hard_max_kw=12.0, efficiency=0.95)
    for _ in range(4 * l.window):
        l.observe(7.9, 3.0, soc_pct=79)
    assert l.limit_kw == 7.9
