from datetime import datetime, timedelta

from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector

T0 = datetime(2026, 12, 13, 14, 0)


def at(minutes=0.0):
    return T0 + timedelta(minutes=minutes)


def test_freezes_at_current_level_after_delay_any_time_of_day():
    p = EvProtector()
    assert p.update(at(0), 63.4, 7.5, ev_kw=7.0).kind == "none"          # väntar
    action = p.update(at(1.1), 63.4, 7.5, ev_kw=7.0)
    assert (action.kind, action.soc_target) == ("hold", 64)


def test_short_spike_does_not_trigger():
    p = EvProtector()
    p.update(at(0), 60, 3, ev_kw=3.0)
    p.update(at(0.5), 60, 1, ev_kw=0.0)
    assert p.update(at(2), 60, 1, ev_kw=0.0).kind == "none" and not p.active


def test_releases_only_after_quiet_period():
    p = EvProtector()
    p.update(at(0), 50, 7, ev_kw=7.0)
    p.update(at(1.1), 50, 7, ev_kw=7.0)
    assert p.update(at(3), 50, 0.5, ev_kw=0.0).kind == "none"
    assert p.active
    assert p.update(at(8.2), 50, 0.5, ev_kw=0.0).kind == "release"
    assert not p.active


def test_charging_resumes_before_release_keeps_freeze():
    p = EvProtector()
    p.update(at(0), 50, 7, ev_kw=7.0)
    p.update(at(1.1), 50, 7, ev_kw=7.0)
    p.update(at(3), 50, 0.5, ev_kw=0.0)
    p.update(at(4), 50, 7, ev_kw=7.0)
    assert p.update(at(10), 50, 7, ev_kw=7.0).kind == "none" and p.active


def test_raises_freeze_level_when_solar_charges_battery():
    p = EvProtector()
    p.update(at(0), 50, 7, ev_kw=7.0)
    p.update(at(1.1), 50, 7, ev_kw=7.0)
    action = p.update(at(30), 56, 7, ev_kw=7.0)
    assert (action.kind, action.soc_target) == ("hold", 56)


def test_no_ev_sensor_means_no_guessing_by_default():
    # En ugn eller värmepump är ingen bil: utan laddboxsensor gör skyddet ingenting om inte kunden slagit på gissning.
    p = EvProtector()
    p.update(at(0), 80, 6.0)
    assert p.update(at(1.1), 80, 6.0).kind == "none" and not p.active


def test_load_fallback_can_be_switched_on_by_the_customer():
    p = EvProtector(EvConfig(use_load_fallback=True))
    p.update(at(0), 80, 6.0)
    assert p.update(at(1.1), 80, 6.0).kind == "hold"
    q = EvProtector(EvConfig(use_load_fallback=True))
    q.update(at(0), 80, 1.2)
    assert q.update(at(1.1), 80, 1.2).kind == "none"


def test_never_freezes_below_min_soc():
    p = EvProtector(EvConfig(min_soc_pct=11))
    p.update(at(0), 5, 7, ev_kw=7.0)
    assert p.update(at(1.1), 5, 7, ev_kw=7.0).soc_target == 11


def test_limit_mode_lets_battery_cover_house_but_not_car():
    p = EvProtector(EvConfig(mode="limit", battery_voltage_v=400))
    p.update(at(0), 70, 8.0, ev_kw=7.0)
    action = p.update(at(1.1), 70, 8.0, ev_kw=7.0)   # huset drar 1 kW
    assert action.kind == "limit" and 2.0 <= action.discharge_a <= 3.5


def test_limit_mode_without_voltage_falls_back_to_freeze():
    p = EvProtector(EvConfig(mode="limit"))
    p.update(at(0), 70, 8.0, ev_kw=7.0)
    assert p.update(at(1.1), 70, 8.0, ev_kw=7.0).kind == "hold"


def test_allow_mode_never_blocks_and_releases_if_switched_mid_charge():
    p = EvProtector()
    p.update(at(0), 60, 7, ev_kw=7.0)
    assert p.update(at(1.1), 60, 7, ev_kw=7.0).kind == "hold"
    p.cfg.mode = "allow"
    assert p.update(at(2), 60, 7, ev_kw=7.0).kind == "release"
    assert p.update(at(3), 60, 7, ev_kw=7.0).kind == "none" and not p.active


def _auto(buy, value):
    p = EvProtector(EvConfig(mode="auto"))
    p.update(at(0), 60, 7, ev_kw=7.0, buy_price=buy, battery_value=value)
    return p, p.update(at(1.1), 60, 7, ev_kw=7.0, buy_price=buy, battery_value=value)


def test_auto_allows_when_price_now_exceeds_battery_value():
    assert _auto(4.0, 2.5)[1].kind == "none"


def test_auto_freezes_when_battery_worth_more_later():
    assert _auto(1.5, 3.0)[1].kind == "hold"


def test_auto_freezes_when_data_missing():
    assert _auto(None, None)[1].kind == "hold"


def test_auto_switches_to_allow_when_price_rises():
    p, _ = _auto(1.5, 3.0)
    a = p.update(at(5), 60, 7, ev_kw=7.0, buy_price=4.0, battery_value=3.0)
    assert a.kind == "release"
