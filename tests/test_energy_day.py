"""3.7.0: husets energi idag och per månad, och batteriets tecken."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.axos_energy.core.energy_day import BatterySign, EnergyDay

T0 = datetime(2027, 1, 31, 22, 0, tzinfo=ZoneInfo("Europe/Stockholm"))


def test_grid_is_derived_from_the_energy_balance_and_money_is_counted():
    e = EnergyDay()
    for m in range(61):
        # huset 2 kW, solen 0, batteriet laddar 3 kW (−3 = laddning) → köper 5 kW
        e.feed(T0 + timedelta(minutes=m), solar_kw=0.0, load_kw=2.0, battery_kw=-3.0, buy_price=1.0, sell_price=0.5)
    assert round(e.grid_kw, 2) == 5.0
    assert round(e.today["import_kwh"], 2) == 5.0 and round(e.today["charge_kwh"], 2) == 3.0
    assert round(e.today["buy_sek"], 2) == 5.0 and round(e.average_buy_price(), 2) == 1.0


def test_export_and_own_solar():
    e = EnergyDay()
    for m in range(61):
        e.feed(T0 + timedelta(minutes=m), solar_kw=5.0, load_kw=1.0, battery_kw=0.0, sell_price=0.5)
    assert round(e.today["export_kwh"], 2) == 4.0 and round(e.today["self_solar_kwh"], 2) == 1.0
    assert round(e.today["sell_sek"], 2) == 2.0


def test_midnight_and_month_rollover_keep_the_old_month():
    e = EnergyDay()
    for m in range(0, 180, 5):                             # 22:00 → 01:00 över månadsskiftet
        e.feed(T0 + timedelta(minutes=m), solar_kw=0.0, load_kw=1.2, battery_kw=0.0, buy_price=2.0)
    assert e.day == "2027-02-01" and e.month == "2027-02"
    assert "2027-01" in e.months and round(e.months["2027-01"]["load_kwh"], 1) == 2.4
    assert round(e.today["load_kwh"], 1) == 1.1            # 00:00–00:55
    assert set(e.all_months()) == {"2027-01", "2027-02"}
    again = EnergyDay.from_dict(e.to_dict())
    assert again.months == e.months and again.today == e.today


def test_gaps_and_nonsense_are_not_counted():
    e = EnergyDay()
    e.feed(T0, solar_kw=0.0, load_kw=1.0, battery_kw=0.0)
    e.feed(T0 + timedelta(hours=2), solar_kw=0.0, load_kw=1.0, battery_kw=0.0)        # omstart: två timmar saknas
    assert e.today["load_kwh"] == 0.0
    e.feed(T0 + timedelta(hours=2, minutes=1), solar_kw=0.0, load_kw=float("nan"), battery_kw=0.0)
    assert e.today["load_kwh"] == 0.0


def test_battery_sign_is_learned_from_the_battery_level():
    s = BatterySign()
    t = 0.0
    for obs in range(3):                                   # positivt värde medan nivån stiger = laddning
        for i in range(11):
            s.feed(t, 3.0, 50 + obs * 5 + i * 0.2)
            t += 60
        t += 600
        s.feed(t, 0.0, 60)
    assert s.charge_positive is True and s.signed_discharge(3.0) == -3.0
    assert BatterySign.from_dict(s.to_dict()).charge_positive is True
    assert BatterySign().signed_discharge(3.0) is None    # okänt tecken: ingen gissning


# --- 3.8.1: rättningar efter fristående test -------------------------------------------------------------------
from datetime import datetime as _dt, timedelta as _td, timezone as _tz


def _feed(e, t, **kw):
    d = dict(solar_kw=0.0, load_kw=4.0, battery_kw=0.0, buy_price=2.0, sell_price=0.5)
    d.update(kw)
    e.feed(t, **d)


def test_interval_over_midnight_is_split_between_the_months():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay()
    t = _dt(2026, 6, 30, 23, 59, tzinfo=_tz.utc)
    _feed(e, t, load_kw=6)
    _feed(e, t + _td(minutes=2), load_kw=6)
    assert abs(e.months["2026-06"]["import_kwh"] - 0.1) < 1e-9 and abs(e.this_month["import_kwh"] - 0.1) < 1e-9


def test_part_before_a_quarter_change_costs_the_old_price():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay()
    t = _dt(2026, 6, 1, 12, 14, 30, tzinfo=_tz.utc)
    _feed(e, t, load_kw=6, buy_price=1)
    _feed(e, t + _td(minutes=1), load_kw=6, buy_price=3)
    assert abs(e.today["buy_sek"] - 0.2) < 1e-9


def test_unknown_price_does_not_lower_the_average_and_coverage_is_reported():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay()
    t = _dt(2026, 6, 1, 12, tzinfo=_tz.utc)
    _feed(e, t, load_kw=6)
    _feed(e, t + _td(minutes=1), load_kw=6)
    _feed(e, t + _td(minutes=2), load_kw=6, buy_price=None)
    assert abs(e.average_buy_price() - 2) < 1e-9 and abs(e.price_coverage() - 0.5) < 1e-9


def test_impossible_power_is_not_booked():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay()
    t = _dt(2026, 6, 1, 12, tzinfo=_tz.utc)
    _feed(e, t)
    _feed(e, t + _td(minutes=1), load_kw=1500)
    assert e.today["load_kwh"] == 0.0


def test_grid_is_not_guessed_when_solar_is_missing():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay()
    t = _dt(2026, 6, 1, 12, tzinfo=_tz.utc)
    _feed(e, t, solar_kw=None, infer_grid=False)
    _feed(e, t + _td(minutes=1), solar_kw=None, infer_grid=False)
    assert e.grid_kw is None and e.today["import_kwh"] == 0.0


def test_battery_sign_needs_three_continuous_observations():
    from custom_components.axos_energy.core.energy_day import BatterySign
    s = BatterySign()
    for i in range(11):
        s.feed(1000 + i * 60, 2, 50 + i * 0.2)
    assert s.votes == 1 and s.signed_discharge(2) is None         # en observation räcker inte
    gap = BatterySign()
    gap.feed(1000, 2, 50)
    gap.feed(1600, 2, 52)                                          # tio minuters glapp: ingen observation
    assert gap.votes == 0
    for k in range(1, 3):
        for i in range(11):
            s.feed(1000 + k * 660 + i * 60, 2, 50 + i * 0.2)
    assert s.votes == 3 and s.signed_discharge(2) == -2


def test_old_charge_zones_expire_and_zero_readings_are_not_a_taper():
    from custom_components.axos_energy.core.charge_zones import ChargeZones
    t = _dt(2026, 6, 1, 12, tzinfo=_tz.utc)
    z = ChargeZones()
    for i in range(12):
        z.observe(t + _td(minutes=i), 7.6, 0.0, 84)
    assert z.zone_kw(0) is None
    for i in range(12):
        z.observe(t + _td(minutes=i), 7.6, 4.2 * 0.95, 84)
    assert z.zone_kw(0) is not None
    z.observe(t + _td(days=20), 7.6, 7.6 * 0.95, 50)
    assert z.zone_kw(0) is None


def test_selected_day_and_today_show_the_same_adjusted_cost():
    from custom_components.axos_energy.core.comparison import ComparisonEngine, KEYS
    t = _dt(2026, 6, 1, 12, tzinfo=_tz.utc)
    row = dict.fromkeys(KEYS, 0.0)
    row.update(buy_sek=10.0, dsoc_pct=25.0)
    e = ComparisonEngine()
    e.state["days"] = {t.strftime("%Y-%m-%d"): {"h": 1.0, "buy_h": 2.0, "hp": 0.0, "buy_hp": 0.0,
                                                "t": {k: dict(row) for k in ("no_battery", "self_use", "axos")}, "tp": {}}}
    s = e.summary(t, {"capacity_kwh": 16, "discharge_eff": 0.95}, False)
    assert abs(s["days"][t.strftime("%Y-%m-%d")]["axos"][3] - s["windows"]["today"]["systems"]["axos"]["adjusted_net_cost_sek"]) < 0.01
