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
