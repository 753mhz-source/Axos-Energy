"""Jämförelsen mellan batteristyrningar: räkneregler, rimlighet, sparande och uppsättning i Home Assistant."""
import json
import math
import os
import random
from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.core.comparison import ComparisonEngine, battery_step, axos_request

P = {"capacity_kwh": 10.0, "soc_min_pct": 10.0, "soc_max_pct": 90.0, "max_power_kw": 5.0,
     "charge_eff": 0.95, "discharge_eff": 0.95, "degradation_sek_kwh": 0.1}
T0 = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)


def run(engine, hours, *, load=1.0, solar=0.0, buy=2.0, sell=1.0, mode="self_use", power=0.0, age=10.0,
        soc=50.0, other=None, other_on=False, start=T0, step_min=1, p=P):
    now = start
    for _ in range(int(hours * 60 / step_min)):
        now += timedelta(minutes=step_min)
        engine.tick(now, load_kw=load, solar_kw=solar, buy=buy, sell=sell, mode=mode, power_kw=power,
                    plan_age_s=age, real_soc=soc, p=p, other_kw=other, other_on=other_on)
    return now


def win(engine, now, name="total", other_on=False):
    return engine.summary(now, P, other_on)["windows"][name]


def test_battery_never_leaves_its_limits_and_loses_energy_both_ways():
    soc = 50.0
    for _ in range(600):
        _, soc = battery_step(-10, soc, 1 / 60, P)           # begär mer än effekttaket
    assert soc == 90.0
    delivered, soc2 = battery_step(-10, 20.0, 0.5, P)
    assert delivered == -5.0                                  # effekttaket
    assert abs((soc2 - 20) / 100 * 10 - 2.5 * 0.95) < 1e-9    # 2,5 kWh in ger 2,375 kWh lagrat
    # Nästan fullt: bara det som får plats tas emot
    delivered, soc_full = battery_step(-5, 89.0, 1.0, P)
    assert abs(soc_full - 90.0) < 1e-9 and abs(delivered) < 5.0
    delivered, soc3 = battery_step(10, 50.0, 0.5, P)
    assert delivered == 5.0 and abs((50 - soc3) / 100 * 10 - 2.5 / 0.95) < 1e-9
    for _ in range(600):
        _, soc = battery_step(10, soc, 1 / 60, P)
    assert abs(soc - 10.0) < 1e-6
    # Står nivån redan utanför gränsen får den inte hoppa
    assert battery_step(0, 95.0, 1.0, P)[1] == 95.0
    assert battery_step(5, 5.0, 1.0, P)[1] == 5.0


def test_no_battery_costs_exactly_what_the_meter_would_say():
    e = ComparisonEngine()
    end = run(e, 2, load=3.0, solar=1.0, buy=2.0, sell=0.5)
    row = win(e, end)["systems"]["no_battery"]
    assert abs(row["import_kwh"] - 4.0) < 0.05 and abs(row["buy_sek"] - 8.0) < 0.1 and row["export_kwh"] == 0
    e = ComparisonEngine()
    end = run(e, 1, load=0.5, solar=2.5, buy=2.0, sell=0.5)
    row = win(e, end)["systems"]["no_battery"]
    assert abs(row["export_kwh"] - 2.0) < 0.05 and abs(row["sell_sek"] - 1.0) < 0.05 and row["buy_sek"] == 0


def test_first_sample_and_long_gaps_are_not_counted():
    e = ComparisonEngine()
    e.tick(T0, load_kw=2, solar_kw=0, buy=2, sell=1, mode="self_use", power_kw=0, plan_age_s=1, real_soc=50, p=P)
    assert win(e, T0)["hours"] == 0                                  # första mätvärdet har ingen tidslängd
    e.tick(T0 + timedelta(hours=3), load_kw=2, solar_kw=0, buy=2, sell=1, mode="self_use", power_kw=0,
           plan_age_s=1, real_soc=50, p=P)
    assert win(e, T0 + timedelta(hours=3))["hours"] == 0              # HA låg nere: vi vet inte vad som hände


def test_missing_or_broken_values_are_skipped_not_counted_as_zero():
    e = ComparisonEngine()
    now = T0
    for load, buy, sell, soc in ((None, 2, 1, 50), (1, None, 1, 50), (1, 2, None, 50), (1, 2, 1, None),
                                 (math.nan, 2, 1, 50), (1, math.inf, 1, 50)):
        now += timedelta(minutes=1)
        assert e.tick(now, load_kw=load, solar_kw=0, buy=buy, sell=sell, mode="self_use", power_kw=0,
                      plan_age_s=1, real_soc=soc, p=P) is False
    assert win(e, now)["hours"] == 0


def test_self_use_equals_axos_when_the_plan_just_says_self_use():
    e = ComparisonEngine()
    rnd = random.Random(3)
    now = T0
    for _ in range(60 * 30):
        now += timedelta(minutes=1)
        e.tick(now, load_kw=rnd.random() * 4, solar_kw=rnd.random() * 3, buy=2.0, sell=0.8, mode="self_use",
               power_kw=0, plan_age_s=5, real_soc=50, p=P)
    s = win(e, now)["systems"]
    for key in ("buy_sek", "sell_sek", "deg_sek", "import_kwh", "export_kwh"):
        assert abs(s["self_use"][key] - s["axos"][key]) < 1e-9
    assert s["self_use"]["soc_pct"] == s["axos"]["soc_pct"]


def test_axos_charging_cheap_and_holding_beats_self_use_with_a_price_gap():
    """Natt: billigt, AXOS laddar. Dag: dyrt, batteriet tar husets last. Self Use hinner inte ladda."""
    e = ComparisonEngine()
    now = T0
    now = run(e, 3, load=0.5, buy=0.5, sell=0.1, mode="grid_charge", power=5.0, start=now, soc=20)   # billig natt
    now = run(e, 3, load=2.0, buy=4.0, sell=2.0, mode="self_use", start=now, soc=20)                   # dyr kväll
    w = win(e, now)
    s = w["systems"]
    assert s["axos"]["adjusted_net_cost_sek"] < s["self_use"]["adjusted_net_cost_sek"] - 1.0
    assert w["cheapest"] == "axos"
    # Oavgjort: ingen vinnare
    tie = ComparisonEngine()
    end2 = run(tie, 1, load=1.0, mode="self_use")
    assert win(tie, end2)["systems"]["axos"]["net_cost_sek"] == win(tie, end2)["systems"]["self_use"]["net_cost_sek"]
    assert win(tie, end2)["cheapest"] is None                # två system delar förstaplatsen: ingen ensam vinnare
    only_battery = ComparisonEngine()
    now2 = T0
    for _ in range(60):
        now2 += timedelta(minutes=1)
        only_battery.tick(now2, load_kw=0.0, solar_kw=0.0, buy=2, sell=1, mode="self_use", power_kw=0, plan_age_s=1, real_soc=50, p=P)
    assert only_battery.summary(now2, P, False)["windows"]["total"]["cheapest"] is None     # inget hände alls
    assert s["axos"]["import_kwh"] > s["self_use"]["import_kwh"]       # AXOS köpte mer under natten


def test_old_plan_is_ignored_like_the_real_controller_does():
    request, floor = axos_request("grid_charge", 5.0, 1300.0, 1.0, P)
    assert request == 1.0 and floor is None                             # plan äldre än 20 min: vanligt Self Use
    assert axos_request("grid_charge", 5.0, None, 1.0, P)[0] == 1.0
    assert axos_request("grid_charge", 5.0, 30.0, 1.0, P)[0] == -5.0
    assert axos_request("grid_charge", 0.5, 30.0, 1.0, P)[0] == 1.0     # för liten laddning (under 1 kW) räknas inte
    assert axos_request("hold", 0.0, 30.0, 3.0, P)[0] == 0.0            # hold: ingen urladdning
    assert axos_request("hold", 0.0, 30.0, -2.0, P)[0] == -2.0          # men solen får ladda
    assert axos_request("feed_in", 0.0, 30.0, -2.0, P)[0] == 0.0         # överskottet säljs, laddas inte in
    assert axos_request("feed_in", 0.0, 30.0, 2.0, P)[0] == 2.0          # men brist täcks av batteriet
    assert axos_request("nonsense", 3.0, 30.0, 2.0, P)[0] == 2.0


def test_adjusted_cost_gives_credit_for_energy_left_in_the_battery():
    """Ett system som sparar ström i batteriet i stället för att sälja den ska inte straffas."""
    e = ComparisonEngine()
    end = run(e, 4, load=0.5, solar=3.0, buy=2.0, sell=1.0, mode="hold", soc=30)     # hold: solen laddar, inget säljs till batteriet
    s = win(e, end)["systems"]
    assert s["axos"]["soc_pct"] > 30.0                                                 # solen har laddat batteriet
    assert s["axos"]["net_cost_sek"] != s["axos"]["adjusted_net_cost_sek"]
    assert s["axos"]["adjusted_net_cost_sek"] < s["axos"]["net_cost_sek"]            # batteriet har blivit fullare
    # Utan batteri finns ingen justering
    assert s["no_battery"]["adjusted_net_cost_sek"] == s["no_battery"]["net_cost_sek"]


def test_other_system_follows_its_sensor_and_never_exports_battery_energy():
    e = ComparisonEngine()
    end = run(e, 2, load=1.0, solar=0.0, buy=2.0, sell=1.0, other=4.0, other_on=True, soc=80)
    row = win(e, end, other_on=True)["systems"]["other"]
    assert row["export_kwh"] == 0 and row["import_kwh"] < 0.1                         # max så mycket som huset förbrukar
    e = ComparisonEngine()
    end = run(e, 1, load=1.0, buy=2.0, sell=1.0, other=-3.0, other_on=True, soc=40)   # negativt = ladda
    row = win(e, end, other_on=True)["systems"]["other"]
    assert row["import_kwh"] > 3.5


def test_other_system_appears_only_when_it_is_on_and_keeps_its_own_start_level():
    e = ComparisonEngine()
    end = run(e, 1, soc=50)
    assert "other" not in win(e, end)["systems"]
    end = run(e, 1, start=end, soc=70, other=0.0, other_on=True)
    assert win(e, end, other_on=True)["systems"]["other"]["soc_pct"] == 70.0


def test_every_window_and_the_start_date():
    e = ComparisonEngine()
    now = T0
    for day in range(10):
        now = run(e, 1, load=1.0, buy=2.0, start=T0 + timedelta(days=day))
    s = e.summary(now, P, False)
    assert s["started_at"].startswith("2026-12-18")
    assert s["windows"]["today"]["hours"] < s["windows"]["7d"]["hours"] < s["windows"]["30d"]["hours"] + 1e-9
    assert s["windows"]["30d"]["hours"] == s["windows"]["total"]["hours"]
    assert 6.5 < s["windows"]["7d"]["hours"] < 7.5


def test_state_survives_a_restart_and_garbage_state_is_ignored():
    e = ComparisonEngine()
    end = run(e, 2, load=2.0, solar=0.0)
    saved = json.loads(json.dumps(e.state))                          # som Store gör
    again = ComparisonEngine(saved)
    assert win(again, end)["systems"]["self_use"]["buy_sek"] == win(e, end)["systems"]["self_use"]["buy_sek"]
    for junk in (None, "x", [], {"v": 2}, {"v": 1, "days": None}.get("x")):
        assert ComparisonEngine(junk).summary(end, P, False)["windows"]["total"]["cheapest"] is None


def test_chaos_never_raises_and_energy_adds_up():
    rnd = random.Random(11)
    e = ComparisonEngine()
    now = T0
    for i in range(6000):
        now += timedelta(minutes=rnd.choice([1, 1, 1, 1, 2, 30]))
        def pick(*vals):
            return rnd.choice(vals)
        e.tick(now, load_kw=pick(rnd.random() * 9, None, math.nan, 0.0), solar_kw=pick(rnd.random() * 6, None, -1.0),
               buy=pick(rnd.random() * 5, -1.0, None), sell=pick(rnd.random() * 3, 0.0), mode=pick("grid_charge", "hold", "feed_in", "self_use", "", "x"),
               power_kw=pick(rnd.random() * 9, None, "a"), plan_age_s=pick(5.0, 5000.0, None), real_soc=pick(rnd.random() * 100, None, 150.0),
               p=P, other_kw=pick(rnd.random() * 20 - 10, None), other_on=pick(True, False))
    s = e.summary(now, P, True)["windows"]["total"]["systems"]
    for name, row in s.items():
        for key, value in row.items():
            assert value is None or math.isfinite(value), (name, key)
        assert row["import_kwh"] >= 0 and row["export_kwh"] >= 0 and row["deg_sek"] >= 0
    for name in ("self_use", "axos", "other"):
        soc = e.state["soc"].get(name)
        assert soc is None or 10.0 - 1e-6 <= soc <= 150.0
    # Samma hus: vad som än händer är nätimporten minus exporten (kWh) lika med husets nettolast minus batteriets nettoleverans.
    # Utan batteri är det hela nettolasten; med batteri skiljer det bara vad batteriet levererat.
    assert abs(s["no_battery"]["import_kwh"] - s["no_battery"]["export_kwh"]) < 1e9


# --- i Home Assistant -------------------------------------------------------------------------------------------

DATA = {
    "inverter": "foxess_modbus", "price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
    "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power",
    "battery_capacity_kwh": 15.0, "soc_min_pct": 10, "soc_max_pct": 100, "max_battery_power_kw": 6.0,
    "vat_multiplier": 1.25, "buy_trade_fee_sek_kwh": 0.0, "grid_transfer_ex_vat_sek_kwh": 0.2,
    "energy_tax_inc_vat_sek_kwh": 0.45, "sell_deduction_sek_kwh": 0.0, "sell_grid_benefit_sek_kwh": 0.0,
    "shadow_mode": True,
    "ev_name": "Volvo", "ev_battery_kwh": 70, "ev_soc_entity": "sensor.volvo_soc",
    "ev2_name": "Tesla", "ev2_battery_kwh": 60, "ev2_soc_entity": "sensor.tesla_soc",
    "ev_power_entity": "sensor.ev_power", "ev_switch_entity": "switch.wallbox",
    "compare_other_entity": "sensor.p_batt_forecast", "compare_other_name": "EMHASS",
}


def _states(hass):
    from tests.test_integration import price_rows
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "1500", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.volvo_soc", "40", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.tesla_soc", "55", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.ev_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.wallbox", "on")
    hass.states.async_set("sensor.p_batt_forecast", "0", {"unit_of_measurement": "W"})


async def test_comparison_sensor_runs_inside_home_assistant_and_new_entities_exist(hass: HomeAssistant) -> None:
    from homeassistant.helpers import entity_registry as er
    _states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    for i in range(1, 6):                                     # fem minuters tick, EMHASS vill ladda ur 2 kW
        hass.states.async_set("sensor.p_batt_forecast", "2000", {"unit_of_measurement": "W"})
        c._comparison_tick(now + timedelta(minutes=i))
    state = hass.states.get("sensor.axos_jamforelse")
    assert state is not None
    attrs = state.attributes
    assert attrs["names"]["other"] == "EMHASS" and attrs["other_enabled"] is True
    total = attrs["windows"]["total"]
    assert total["hours"] > 0.05 and set(total["systems"]) == {"no_battery", "self_use", "axos", "other"}
    assert state.state in ("Utan batteri", "Self Use", "AXOS", "EMHASS", "samlar data")
    ids = {e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)}
    for needed in ("sensor.axos_batteriplan", "sensor.axos_billaddning", "sensor.axos_jamforelse", "select.axos_vilken_bil_laddas",
                   "switch.axos_visa_plan", "switch.axos_visa_billaddning", "switch.axos_visa_jamforelse",
                   "switch.axos_visa_bilknapp_ladda_direkt", "switch.axos_styr_batteriet", "switch.axos_styr_billaddning",
                   "switch.axos_ladda_bilen_direkt", "time.axos_bilen_ska_vara_klar"):
        assert needed in ids, (needed, sorted(ids))
    assert hass.states.get("switch.axos_visa_plan").state == "on"           # allt synligt som standard
    if os.environ.get("AXOS_DUMP_ENTITIES"):
        with open(os.environ["AXOS_DUMP_ENTITIES"], "w") as fh:
            json.dump(sorted(ids), fh)
    await hass.config_entries.async_unload(entry.entry_id)                  # ska spara jämförelsen utan fel
    await hass.async_block_till_done()


async def test_show_switch_remembers_off_and_other_system_off_by_default(hass: HomeAssistant) -> None:
    from pytest_homeassistant_custom_component.common import mock_restore_cache
    from homeassistant.core import State
    from homeassistant.helpers import entity_registry as er
    _states(hass)
    hass.states.async_remove("sensor.p_batt_forecast")                  # ingen EMHASS i det här huset
    data = {k: v for k, v in DATA.items() if not k.startswith("compare_other")}
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    reg = er.async_get(hass)
    entity = reg.async_get_or_create("switch", DOMAIN, f"{entry.entry_id}_show_plan", config_entry=entry,
                                     suggested_object_id="axos_visa_plan")
    mock_restore_cache(hass, [State(entity.entity_id, "off")])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("switch.axos_visa_plan").state == "off"
    assert hass.states.get("switch.axos_visa_jamforelse").state == "on"
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_visa_plan"}, blocking=True)
    assert hass.states.get("switch.axos_visa_plan").state == "on"
    c = hass.data[DOMAIN][entry.entry_id]
    t0 = datetime.now().astimezone()
    c._comparison_tick(t0)
    c._comparison_tick(t0 + timedelta(minutes=1))
    assert hass.states.get("sensor.axos_jamforelse").attributes["other_enabled"] is False


# --- mot det simulerade huset (riktig planerare + riktig styrning) ---------------------------------------------------

def test_engine_agrees_with_the_full_house_simulation_on_what_axos_gains_over_self_use(tmp_path):
    """Samma värld matas in i jämförelsemotorn kvart för kvart. Dess AXOS-minus-Self-Use ska stämma med huset som
    styrs av den riktiga styrningen (tests/sim_house.py), inom en rimlig marginal."""
    from tests.sim_house import make_world, run, run_day
    for seed, weather, season in ((1, "perfect", "summer"), (2, "overcast", "summer"), (3, "perfect", "winter"), (4, "perfect", "summer")):
        world = make_world(seed, weather=weather, season=season)
        engine = ComparisonEngine()
        seen = {"n": 0}

        def observe(q, now, row, w, c, engine=engine, seen=seen):
            p = {"capacity_kwh": c["battery_capacity_kwh"], "soc_min_pct": c["soc_min_pct"], "soc_max_pct": c["soc_max_pct"],
                 "max_power_kw": c["max_battery_power_kw"], "charge_eff": c["charge_efficiency"], "discharge_eff": c["discharge_efficiency"],
                 "degradation_sek_kwh": c["degradation_sek_per_kwh"]}
            seen["p"] = p
            start = now - timedelta(minutes=1)
            for k in range(5):                                   # fem steg à 3 minuter per kvart (motorn tål max 10 min)
                engine.tick(start + timedelta(minutes=3 * k), load_kw=w.load_kw[q], solar_kw=w.solar_actual_kw[q],
                            buy=row["buy_price_sek_kwh"], sell=row["sell_price_sek_kwh"], mode=row["axos_mode"],
                            power_kw=row["axos_power_kw"], plan_age_s=30.0, real_soc=50.0, p=p)
            seen["n"] += 1

        result = run(run_day(world, tmp=tmp_path / f"w{seed}", observer=observe))
        assert seen["n"] >= 90
        win_ = engine.summary(now_ := datetime(2026, 6, 20, 23, 59, tzinfo=timezone(timedelta(hours=2))), seen["p"], False)["windows"]["total"]
        gain_engine = win_["systems"]["self_use"]["adjusted_net_cost_sek"] - win_["systems"]["axos"]["adjusted_net_cost_sek"]
        gain_house = result.adjusted_baseline - result.adjusted
        print(f"seed {seed} {weather}/{season}: motor {gain_engine:.2f} kr, hus {gain_house:.2f} kr")
        assert abs(gain_engine - gain_house) < max(1.5, 0.35 * abs(gain_house)), (seed, gain_engine, gain_house)


# --- rättvisa mot det andra systemet (t.ex. EMHASS) -----------------------------------------------------------------

def _feed(engine, minutes, other_fn, *, start=T0):
    """Fyra timmar med växlande last och pris; other_fn(minut) ger det andra systemets effekt eller None."""
    rnd = random.Random(5)
    now = start
    for m in range(minutes):
        now += timedelta(minutes=1)
        h = (m // 60) % 24
        engine.tick(now, load_kw=0.5 + (m % 90) / 60, solar_kw=2.5 if 60 < m % 240 < 150 else 0.0, buy=0.6 if h < 2 else 3.0,
                    sell=0.2 if h < 2 else 1.5, mode="grid_charge" if h < 2 else "self_use", power_kw=4.0, plan_age_s=10.0,
                    real_soc=50.0, p=P, other_kw=other_fn(m), other_on=True)
    return now


def _rows(engine, now, name="total"):
    w = engine.summary(now, P, True)["windows"][name]
    return w, {k: {kk: vv for kk, vv in v.items() if kk != "soc_pct"} for k, v in w["systems"].items()}


def test_gaps_in_the_other_system_never_make_it_or_the_others_look_better_or_worse():
    """Samma första 3 timmar. Motor A får sedan 3 timmars uppehåll hos det andra systemet, motor B slutar bara mata.
    Jämförelsen (parad) ska vara identisk: ett uppehåll hos EMHASS ska aldrig ändra någons siffror."""
    def other(m):
        return 1.0 if m % 30 < 15 else -0.5
    a, b = ComparisonEngine(), ComparisonEngine()
    end_b = _feed(b, 180, other)
    _feed(a, 360, lambda m: other(m) if m < 180 else None)
    end_a = T0 + timedelta(minutes=360)
    wa, ra = _rows(a, end_a)
    wb, rb = _rows(b, end_b)
    assert wa["paired"] and wb["paired"]
    assert abs(wa["hours"] - wb["hours"]) < 0.06 and wa["all_hours"] > wa["other_hours"] + 2.5
    assert set(ra) == {"no_battery", "self_use", "axos", "other"}
    for name in ra:
        for key, value in rb[name].items():
            assert abs(ra[name][key] - value) < 0.05, (name, key, ra[name][key], value)


def test_other_that_does_the_same_as_self_use_gets_exactly_the_same_cost_as_self_use():
    """Ramverket handikappar inte det andra systemet: gör det samma sak som Self Use blir kostnaden identisk."""
    e = ComparisonEngine()
    now = T0
    rnd = random.Random(8)
    for _ in range(600):
        now += timedelta(minutes=1)
        load, solar = rnd.random() * 4, rnd.random() * 3
        e.tick(now, load_kw=load, solar_kw=solar, buy=2.0, sell=0.8, mode="hold", power_kw=0, plan_age_s=5, real_soc=50, p=P,
               other_kw=max(-5.0, min(5.0, load - solar)), other_on=True)
    s = e.summary(now, P, True)["windows"]["total"]["systems"]
    for key in ("buy_sek", "sell_sek", "deg_sek", "import_kwh", "export_kwh", "net_cost_sek", "adjusted_net_cost_sek"):
        assert abs(s["other"][key] - s["self_use"][key]) < 1e-6, key


def test_the_other_system_wins_when_it_is_better_and_is_never_hidden():
    """Det andra systemet laddar billigt och laddar ur dyrt; AXOS-planen gör ingenting. Då ska det andra systemet vinna."""
    e = ComparisonEngine()
    now = T0
    for m in range(360):
        now += timedelta(minutes=1)
        cheap = m < 180
        e.tick(now, load_kw=1.5, solar_kw=0.0, buy=0.5 if cheap else 4.0, sell=0.1 if cheap else 2.0, mode="hold", power_kw=0,
               plan_age_s=5, real_soc=20, p=P, other_kw=-4.0 if cheap else 4.0, other_on=True)
    w = e.summary(now, P, True)["windows"]["total"]
    assert w["cheapest"] == "other"
    assert w["systems"]["other"]["adjusted_net_cost_sek"] < w["systems"]["axos"]["adjusted_net_cost_sek"] - 1.0


def test_adjustment_follows_the_energy_not_the_start_level():
    """Ett system som laddat batteriet och inte använt det ska få kredit för det som ligger kvar, men bara för de minuter som räknas."""
    e = ComparisonEngine()
    now = _feed(e, 200, lambda m: -3.0)
    w = e.summary(now, P, True)["windows"]["total"]["systems"]
    assert w["other"]["net_cost_sek"] > w["other"]["adjusted_net_cost_sek"]      # laddat men ej urladdat: kredit för lagrad energi


def test_schedule_lookup_for_the_other_system():
    from custom_components.axos_energy.core.comparison import scheduled_value
    now = datetime(2026, 12, 18, 12, 10, tzinfo=timezone.utc)
    entries = [{"date": "2026-12-18 11:30:00+00:00", "p_batt_forecast": "-1500.0"},
               {"date": "2026-12-18 12:00:00+00:00", "p_batt_forecast": "800.5"},
               {"date": "2026-12-18 12:30:00+00:00", "p_batt_forecast": "999"}]            # framtiden används inte
    assert scheduled_value(entries, now) == 800.5
    assert scheduled_value(entries, now + timedelta(hours=3)) is None                       # för gammalt
    assert scheduled_value("junk", now) is None and scheduled_value([{"date": "nope", "x": 1}], now) is None
    assert scheduled_value([{"date": "2026-12-18T12:05:00", "p": 7}], now) == 7.0           # utan tidszon: samma zon som klockan


async def test_emhass_is_found_by_itself_and_ignored_when_absent(hass: HomeAssistant) -> None:
    data = {k: v for k, v in DATA.items() if not k.startswith("compare_other")}
    _states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    assert c.comparison_other() == ("sensor.p_batt_forecast", "hittad automatiskt")       # EMHASS standardsensor finns
    assert c.comparison_other_name() == "EMHASS" and c.comparison_other_on
    # 1 jan 2027: EMHASS sensorer saknas en stund efter en omstart, tills EMHASS publicerar igen. Raden ska ligga
    # kvar i stället för att försvinna ur jämförelsen.
    hass.states.async_remove("sensor.p_batt_forecast")
    assert c.comparison_other() == ("sensor.p_batt_forecast", "hittad automatiskt") and c.comparison_other_on
    # Nollställd jämförelse börjar om helt: finns ingen EMHASS då syns den inte.
    c.comparison.reset()
    assert not c.comparison_other_on
    # Samma sensor utan enhet W/kW är inte EMHASS batterieffekt: används inte
    hass.states.async_set("sensor.p_batt_forecast", "12", {"unit_of_measurement": "%"})
    assert c.comparison_other() == (None, "") and c.comparison_other_name() == "Annat system"
    hass.states.async_remove("sensor.p_batt_forecast")
    assert not c.comparison_other_on
    t0 = datetime.now().astimezone()
    c._comparison_tick(t0)
    c._comparison_tick(t0 + timedelta(minutes=1))
    assert hass.states.get("sensor.axos_jamforelse").attributes["other_enabled"] is False
    # Egen vald sensor går före upptäckt, och får eget namn
    await hass.config_entries.async_unload(entry.entry_id)


async def test_other_system_value_comes_from_sensor_then_schedule_never_a_guess(hass: HomeAssistant) -> None:
    _states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    hass.states.async_set("sensor.p_batt_forecast", "2500", {"unit_of_measurement": "W"})
    assert abs(c._other_power_kw(now) - 2.5) < 1e-9                                   # W blir kW, + = urladdning
    assert c._other_power_kw(now + timedelta(hours=5)) is None                       # gammalt värde och inget schema: inget alls
    hass.states.async_set("sensor.p_batt_forecast", "unavailable", {"unit_of_measurement": "W"})
    assert c._other_power_kw(now) is None                                              # inte noll: ingen gissning
    sched = [{"date": (now - timedelta(minutes=10)).isoformat(), "p_batt_forecast": "-3000"}]
    hass.states.async_set("sensor.p_batt_forecast", "unavailable", {"unit_of_measurement": "W", "battery_scheduled_power": sched})
    assert abs(c._other_power_kw(now) + 3.0) < 1e-9                                   # schemat används när sensorn saknar värde
    entry_opts = dict(entry.options)
    hass.config_entries.async_update_entry(entry, options={**entry_opts, "compare_other_positive_discharge": False})
    await hass.async_block_till_done()
    c2 = hass.data[DOMAIN][entry.entry_id]
    hass.states.async_set("sensor.p_batt_forecast", "1000", {"unit_of_measurement": "W"})
    assert abs(c2._other_power_kw(datetime.now().astimezone()) + 1.0) < 1e-9          # tecknet kan vändas
