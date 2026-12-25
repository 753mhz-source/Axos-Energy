"""Fart-zoner i planen: batteriet tar mindre effekt nära fullt, och planen räknar med det."""
from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.core import battery_optimizer

T0 = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)


def chg(p):
    return p["battery_power_kw"] if p["action"] == "charge" else 0.0


def data(taper=None, soc=70.0):
    slots = []
    for q in range(24):
        price = 0.2 if q < 12 else 3.0                     # billigt i tre timmar, sedan dyrt
        slots.append({"start": (T0 + timedelta(minutes=15 * q)).isoformat(), "buy_price_sek_kwh": price,
                      "sell_price_sek_kwh": 0.0, "load_kw": 0.5, "solar_kw": 0.0})
    d = {"soc_start_pct": soc, "slot_hours": 0.25, "slots": slots,
         "battery": {"capacity_kwh": 15.6, "soc_min_pct": 10, "soc_max_pct": 100, "max_charge_kw": 9.0,
                     "max_discharge_kw": 9.0, "charge_efficiency": 0.95, "discharge_efficiency": 0.95,
                     "degradation_sek_per_kwh": 0.1}}
    if taper is not None:
        d["charge_taper"] = taper
    return d


def test_without_zones_the_plan_charges_at_full_power_to_the_top():
    plan = battery_optimizer.optimize(data())["plan"]
    assert max(chg(p) for p in plan) > 8.9


def test_with_zones_the_plan_never_asks_for_more_than_the_battery_takes_near_full():
    taper = [(78, 9.0), (84, 4.5), (95, 1.5), (100, 0.5)]
    plan = battery_optimizer.optimize(data(taper))["plan"]
    soc = 70.0
    for p in plan:
        start = soc
        if start >= 84:
            assert chg(p) <= 4.5 + 1e-6, (start, chg(p))
        if start >= 95:
            assert chg(p) <= 1.5 + 1e-6, (start, chg(p))
        soc = p["soc_end_pct"]


def test_zones_spread_the_charge_over_more_cheap_quarters():
    full = battery_optimizer.optimize(data())["plan"]
    zoned = battery_optimizer.optimize(data([(78, 9.0), (84, 4.5), (95, 1.5), (100, 0.5)]))["plan"]
    count = lambda plan: sum(1 for p in plan if chg(p) > 0.05)
    assert count(zoned) >= count(full)


def test_a_bad_curve_never_makes_the_plan_impossible():
    for taper in ([(78, 9.0), (85, 0.0)], [(90, 5.0), (95, -3.0)], [(100, 1.0)], [], [(50, float("nan"))]):
        result = battery_optimizer.optimize(data(taper, soc=96.0))
        assert result["plan"]
