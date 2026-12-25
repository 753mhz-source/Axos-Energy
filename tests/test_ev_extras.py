"""Flera bilar, bara solöverskott, stoppa vid målet och extra laddning vid billig el."""
import time
from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.core import ev_cars
from custom_components.axos_energy.core.ev_settings import rules, slot_avoided
from custom_components.axos_energy.ev_charge import SOC_MAX_AGE_S, target_hold
from custom_components.axos_energy.validate import check_ev_cars, check_ev_settings, check_ev_soc
from tests.test_control_switch import setup
from tests.test_ev_charge import CHARGER, fake_plan
from tests.test_ev_planning import run as plan_run
from tests.test_ev_settings import ev as ev_req, local_hour
from tests.test_integration import DATA


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


# --- flera bilar ---------------------------------------------------------------------------------------------------
def test_one_car_by_default_and_old_settings_still_mean_car_one():
    got = ev_cars.cars({"ev_battery_kwh": 64, "ev_max_kw": 11, "ev_soc_entity": "sensor.a"})
    assert got == [{"index": 0, "name": "Bil 1", "battery_kwh": 64.0, "max_kw": 11.0, "soc_entity": "sensor.a"}]
    assert ev_cars.cars({})[0]["battery_kwh"] == 0.0


def test_extra_cars_appear_only_when_filled_in_and_names_are_unique():
    conf = {"ev_name": "Min", "ev_battery_kwh": 77, "ev2_name": "Frugans", "ev2_battery_kwh": 40, "ev2_max_kw": 7.4,
            "ev3_battery_kwh": 52, "ev4_name": "min"}
    got = ev_cars.cars(conf)
    assert [c["name"] for c in got] == ["Min", "Frugans", "Bil 3", "min (4)"]
    assert [c["index"] for c in got] == [0, 1, 2, 3]
    assert ev_cars.pick(got, 1)["battery_kwh"] == 40.0 and ev_cars.pick(got, 99)["name"] == "Min"
    assert ev_cars.by_name(got, "Frugans")["max_kw"] == 7.4 and ev_cars.by_name(got, "Okänd") is None


@pytest.mark.parametrize("junk", [{"ev2_name": 5}, {"ev2_battery_kwh": "x"}, {"ev2_battery_kwh": float("nan")}, {"ev2_battery_kwh": -4},
                                  {"ev2_battery_kwh": 9999}, {"ev2_max_kw": "snabb"}, {"ev2_soc_entity": 3}])
def test_garbage_in_extra_cars_never_breaks(junk):
    got = ev_cars.cars({"ev_battery_kwh": 60, **junk})
    assert got[0]["battery_kwh"] == 60.0
    assert all(c["battery_kwh"] >= 0 and c["max_kw"] >= 0 for c in got)


def test_two_cars_cannot_share_a_level_sensor():
    assert not ev_cars.duplicate_soc_sensor({"ev_soc_entity": "sensor.a", "ev2_soc_entity": "sensor.b"})
    assert ev_cars.duplicate_soc_sensor({"ev_soc_entity": "sensor.a", "ev2_soc_entity": "sensor.a"})
    assert check_ev_cars({"ev_soc_entity": "sensor.a", "ev2_name": "x", "ev2_soc_entity": "sensor.a"}) == "ev_cars_same_sensor"
    assert check_ev_cars({}) is None


async def test_12v_check_covers_every_car(hass: HomeAssistant):
    hass.states.async_set("sensor.frugan_12v_battery", "90", {"unit_of_measurement": "%"})
    assert check_ev_soc({"ev3_soc_entity": "sensor.frugan_12v_battery"}, hass) == "ev_soc_12v"
    hass.states.async_set("sensor.frugan_ev_battery_level", "50", {"unit_of_measurement": "%"})
    assert check_ev_soc({"ev3_soc_entity": "sensor.frugan_ev_battery_level"}, hass) is None


async def test_choosing_the_car_changes_battery_size_power_and_level_sensor(hass: HomeAssistant):
    hass.states.async_set("sensor.min_bil", "40", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.frugans_bil", "60", {"unit_of_measurement": "%"})
    entry = await setup(hass, data={**DATA, "ev_name": "Min", "ev_battery_kwh": 80.0, "ev_max_kw": 11.0, "ev_soc_entity": "sensor.min_bil",
                                    "ev2_name": "Frugans", "ev2_battery_kwh": 40.0, "ev2_max_kw": 7.4, "ev2_soc_entity": "sensor.frugans_bil"})
    c = hass.data[DOMAIN][entry.entry_id]
    now = datetime.now().astimezone()
    req = c.ev_request(now)
    assert c.ev_max_kw() == 11.0 and c.ev_car_soc == 40.0
    assert req["need_kwh"] == pytest.approx((80 - 40) / 100 * 80 / 0.9 * 1.05, abs=0.01)
    await c.async_set_ev_car("Frugans")
    req = c.ev_request(now)
    assert c.ev_max_kw() == 7.4 and c.ev_car_soc == 60.0
    assert req["need_kwh"] == pytest.approx((80 - 60) / 100 * 40 / 0.9 * 1.05, abs=0.01)
    assert req["max_kw"] == pytest.approx(7.4 * 0.85)
    with pytest.raises(Exception):
        await c.async_set_ev_car("Ingen sådan")
    assert c.active_car()["name"] == "Frugans"
    select = hass.states.get("select.axos_vilken_bil_laddas")
    assert select is not None and select.attributes["options"] == ["Min", "Frugans"]
    await hass.services.async_call("select", "select_option", {"entity_id": "select.axos_vilken_bil_laddas", "option": "Min"}, blocking=True)
    assert c.active_car()["name"] == "Min" and c.ev_max_kw() == 11.0


async def test_no_select_entity_for_a_single_car(hass: HomeAssistant):
    await setup(hass, data={**DATA, "ev_battery_kwh": 60.0})
    assert hass.states.get("select.axos_vilken_bil_laddas") is None


async def test_switching_car_resets_what_belongs_to_the_old_car(hass: HomeAssistant):
    entry = await setup(hass, data={**DATA, "ev_battery_kwh": 60.0, "ev2_name": "Frugans", "ev2_battery_kwh": 40.0})
    c = hass.data[DOMAIN][entry.entry_id]
    c.ev_soc_suspect, c._soc_live, c._target_hold = True, True, True
    await c.async_set_ev_car("Frugans")
    assert not c.ev_soc_suspect and not c._soc_live and not c._target_hold


# --- bara solöverskott ---------------------------------------------------------------------------------------------
def test_solar_only_rule_and_slot_avoidance():
    assert rules({"ev_solar_only": True}, "x") == {"tz": "x", "solar_min_kw": 1.4}
    assert rules({"ev_solar_only": True, "ev_solar_min_kw": 2.5}, "x")["solar_min_kw"] == 2.5
    assert rules({"ev_solar_only": True, "ev_solar_min_kw": "x"}, "x")["solar_min_kw"] == 1.4
    assert rules({"ev_solar_only": False}, "x") is None
    t = datetime(2026, 6, 20, 12, 0).astimezone()
    spec = {"solar_min_kw": 1.4}
    assert slot_avoided(t, 1.0, spec, 3.0) is False and slot_avoided(t, 1.0, spec, 1.39) is True and slot_avoided(t, 1.0, spec, -2.0) is True
    assert slot_avoided(t, 1.0, spec, None) is True and slot_avoided(t, 1.0, spec, float("nan")) is True


def test_solar_only_moves_charging_to_sunny_hours_but_never_breaks_the_deadline(tmp_path):
    cheap_night = plan_run(tmp_path, ev_req(10, hours=23), prof={"_load": 1.0, "_solar_w": 7000})
    assert any(local_hour(s) < 6 for s in cheap_night["plan"] if s["ev_kw"] > 0.01)           # utan regeln: natten är billigast
    sunny = plan_run(tmp_path, ev_req(10, hours=23, solar_min_kw=1.4), prof={"_load": 1.0, "_solar_w": 7000})
    charged = [s for s in sunny["plan"] if s["ev_kw"] > 0.01]
    assert sunny["ev"]["unmet_kwh"] == 0 and charged and not any(s["ev_avoid"] for s in charged)
    assert all(6 <= local_hour(s) <= 19 for s in charged), [local_hour(s) for s in charged]        # bara dagtid, aldrig natten
    # klar tidigt på morgonen: ingen sol hinner komma, bilen laddas ändå
    forced = plan_run(tmp_path, ev_req(15, hours=5, solar_min_kw=1.4), prof={"_load": 1.0, "_solar_w": 7000})
    assert forced["ev"]["unmet_kwh"] == 0 and abs(forced["ev"]["planned_kwh"] - 15) < 0.1


def test_solar_only_without_any_sun_still_charges(tmp_path):
    opt = plan_run(tmp_path, ev_req(10, hours=23, solar_min_kw=1.4), prof={"_load": 1.0, "_solar_w": 0})
    assert opt["ev"]["unmet_kwh"] == 0 and abs(opt["ev"]["planned_kwh"] - 10) < 0.1


# --- stoppa vid målet: den rena regeln -------------------------------------------------------------------------------
def th(**kw):
    base = dict(holding=False, soc=80.0, target_pct=80.0, sensor_live=True, sensor_age_s=60.0)
    return target_hold(**{**base, **kw})


def test_stop_only_when_everything_is_certain():
    assert th()[0] is True
    assert th(soc=79.0)[0] is False
    assert th(sensor_live=False)[0] is False and "inte sett" in th(sensor_live=False)[1]
    assert th(soc=None)[0] is False and th(soc=float("nan"))[0] is False and th(soc=120.0)[0] is False and th(soc=-1.0)[0] is False
    assert th(sensor_age_s=None)[0] is False and th(sensor_age_s=SOC_MAX_AGE_S + 1)[0] is False and th(sensor_age_s=-3600)[0] is False


def test_hold_has_hysteresis_and_ends_when_the_car_has_been_driven():
    assert th(holding=True, soc=78.0, sensor_live=False)[0] is True       # kvar i pausen en bit under målet
    assert th(holding=True, soc=77.9)[0] is False                         # nu har bilen körts: ladda igen
    assert th(holding=True, soc=95.0)[0] is True
    assert th(holding=True, soc=80.0, sensor_age_s=SOC_MAX_AGE_S + 5)[0] is False   # gammal nivå: släpp


def test_bonus_charging_only_when_cheap_and_below_bonus_target():
    cheap = dict(bonus_on=True, bonus_price=0.5, bonus_target_pct=100.0)
    assert th(**cheap, price_now=0.4)[0] is False and "billig el" in th(**cheap, price_now=0.4)[1]
    assert th(**cheap, price_now=0.5)[0] is False
    assert th(**cheap, price_now=0.51)[0] is True
    assert th(**cheap, price_now=None)[0] is True                          # okänt pris: ingen extra laddning
    assert th(**cheap, price_now=float("nan"))[0] is True
    assert th(**cheap, price_now=-1.0, soc=100.0)[0] is True               # redan på extra-nivån
    assert th(bonus_on=False, bonus_price=9.0, price_now=0.0)[0] is True   # avstängd
    assert th(**{**cheap, "bonus_price": 0.0}, price_now=-0.3)[0] is False  # negativt pris, gräns 0
    assert th(**{**cheap, "bonus_price": 0.0}, price_now=0.1)[0] is True


def test_validation_of_bonus_needs_stop():
    assert check_ev_settings({"ev_bonus_on": True, "ev_stop_at_target": False}) == "ev_bonus_needs_stop"
    assert check_ev_settings({"ev_bonus_on": True, "ev_stop_at_target": True}) is None
    assert check_ev_settings({"ev_bonus_on": False, "ev_stop_at_target": False}) is None


# --- stoppa vid målet: i Home Assistant ------------------------------------------------------------------------------
async def stop_setup(hass, **extra):
    from pytest_homeassistant_custom_component.common import async_mock_service
    hass.states.async_set(CHARGER, "on")
    hass.states.async_set("sensor.bil_soc", "70", {"unit_of_measurement": "%"})
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER, "ev_soc_entity": "sensor.bil_soc", "ev_battery_kwh": 60.0,
                                    "ev_stop_at_target": True, **extra})
    c = hass.data[DOMAIN][entry.entry_id]
    calls: list[str] = []

    async def handler(call):
        calls.append(call.service)
        hass.states.async_set(CHARGER, "on" if call.service == "turn_on" else "off")

    hass.services.async_register("switch", "turn_on", handler)
    hass.services.async_register("switch", "turn_off", handler)
    await c.async_set_ev_control(True)
    c.async_update_listeners = lambda: None
    c.ev_floor_pct = 0.0
    calls.clear()                                                       # det första ticket vid påslaget hör inte till testet
    hass.states.async_set(CHARGER, "on")
    c.ev_charger.we_turned_off, c.ev_charger.paused_since, c.ev_charger._last_write = False, None, None
    c._probe, c._probe_last, c._soc_live, c._target_hold = None, None, False, False
    return c, calls


def plan_with(price, at, ev_kw=7.0):
    plan = fake_plan(ev_kw, at=at)
    plan["optimizer"]["plan"] = [{"buy_price_sek_kwh": price}]
    return plan


async def test_stops_at_target_only_after_seeing_the_level_change_and_resumes_after_a_drive(hass: HomeAssistant):
    c, calls = await stop_setup(hass)
    t = datetime.now().astimezone()
    c.ev_ready = (t + timedelta(hours=10)).time().replace(second=0, microsecond=0)   # klar-tiden ligger alltid långt fram: testet beror inte på klockslaget
    c.data = plan_with(1.0, t)
    hass.states.async_set("sensor.bil_soc", "70", {"unit_of_measurement": "%"})
    await c._ev_tick(t, 7.0)
    await c._ev_tick(t + timedelta(seconds=30), 7.0)
    hass.states.async_set("sensor.bil_soc", "72", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=60), 7.0)
    assert c._soc_live and not c._target_hold
    hass.states.async_set("sensor.bil_soc", "80", {"unit_of_measurement": "%"})
    c.data = plan_with(1.0, t + timedelta(seconds=120))
    await c._ev_tick(t + timedelta(seconds=120), 7.0)
    assert calls == ["turn_off"] and c._target_hold
    for i in range(3, 12):                                              # laddaren står av, bilen drar inget: ingenting händer
        c.data = plan_with(1.0, t + timedelta(minutes=i * 5))
        await c._ev_tick(t + timedelta(minutes=i * 5), 0.0)
    assert calls == ["turn_off"]
    hass.states.async_set("sensor.bil_soc", "50", {"unit_of_measurement": "%"})   # bilen har körts
    c.data = plan_with(1.0, t + timedelta(minutes=70), ev_kw=0.0)       # planen vill vänta på billigare tid
    await c._ev_tick(t + timedelta(minutes=70), 0.0)
    assert calls == ["turn_off"] and not c._target_hold                 # ingen pendling: laddboxen förblir pausad
    c.data = plan_with(0.2, t + timedelta(minutes=80), ev_kw=7.0)       # nu är det billigt: vanliga planeringen laddar
    await c._ev_tick(t + timedelta(minutes=80), 0.0)
    assert calls == ["turn_off", "turn_on"] and hass.states.get(CHARGER).state == "on"


async def test_never_stops_when_the_level_has_not_been_seen_to_change(hass: HomeAssistant):
    c, calls = await stop_setup(hass)
    hass.states.async_set("sensor.bil_soc", "85", {"unit_of_measurement": "%"})
    t = datetime.now().astimezone()
    for i in range(6):
        c.data = plan_with(1.0, t + timedelta(minutes=i))
        await c._ev_tick(t + timedelta(minutes=i), 7.0)
    assert calls == [] and not c._target_hold


async def test_never_stops_for_a_stale_or_unusable_level(hass: HomeAssistant):
    c, calls = await stop_setup(hass)
    t = datetime.now().astimezone()
    c.data = plan_with(1.0, t)
    hass.states.async_set("sensor.bil_soc", "70", {"unit_of_measurement": "%"})
    await c._ev_tick(t, 7.0)
    await c._ev_tick(t + timedelta(seconds=30), 7.0)
    hass.states.async_set("sensor.bil_soc", "75", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=60), 7.0)
    assert c._soc_live
    hass.states.async_set("sensor.bil_soc", "81", {"unit_of_measurement": "%"})
    later = t + timedelta(hours=13)                                     # nivån är 13 timmar gammal
    c.data = plan_with(1.0, later)
    await c._ev_tick(later, 7.0)
    assert calls == []
    hass.states.async_set("sensor.bil_soc", "unavailable")
    await c._ev_tick(t + timedelta(minutes=5), 7.0)
    assert calls == []


async def test_off_by_default_the_old_behaviour_is_kept(hass: HomeAssistant):
    c, calls = await stop_setup(hass, ev_stop_at_target=False)
    t = datetime.now().astimezone()
    hass.states.async_set("sensor.bil_soc", "70", {"unit_of_measurement": "%"})
    c.data = plan_with(1.0, t)
    await c._ev_tick(t, 7.0)
    await c._ev_tick(t + timedelta(seconds=30), 7.0)
    hass.states.async_set("sensor.bil_soc", "72", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=60), 7.0)
    hass.states.async_set("sensor.bil_soc", "90", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=120), 7.0)
    assert calls == []


async def test_floor_beats_stopping_and_charge_now_ends_at_the_target_as_before(hass: HomeAssistant):
    c, calls = await stop_setup(hass)
    t = datetime.now().astimezone()
    c._soc_live = True
    hass.states.async_set("sensor.bil_soc", "85", {"unit_of_measurement": "%"})
    c.ev_floor_pct = 90.0                                               # nivån 85 är under miniminivån 90: laddar direkt
    c.data = plan_with(1.0, t)
    await c._ev_tick(t, 7.0)
    assert calls == [] and not c._target_hold
    c.ev_floor_pct = 0.0
    c.data = plan_with(1.0, t + timedelta(minutes=1))
    await c._ev_tick(t + timedelta(minutes=1), 7.0)
    assert calls == ["turn_off"]                                        # utan miniminivå gäller målet


async def test_bonus_charging_follows_the_price_and_pauses_again(hass: HomeAssistant):
    c, calls = await stop_setup(hass, ev_bonus_on=True, ev_bonus_price=0.5, ev_bonus_target_pct=100)
    t = datetime.now().astimezone()
    c.data = plan_with(1.0, t)
    hass.states.async_set("sensor.bil_soc", "70", {"unit_of_measurement": "%"})
    await c._ev_tick(t, 7.0)
    await c._ev_tick(t + timedelta(seconds=30), 7.0)
    hass.states.async_set("sensor.bil_soc", "72", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=60), 7.0)
    hass.states.async_set("sensor.bil_soc", "80", {"unit_of_measurement": "%"})
    await c._ev_tick(t + timedelta(seconds=120), 7.0)
    assert calls == ["turn_off"]                                        # dyrt: stannar vid målet
    c.data = plan_with(0.2, t + timedelta(minutes=10))
    await c._ev_tick(t + timedelta(minutes=10), 0.0)
    assert calls == ["turn_off", "turn_on"] and c._target_hold          # billigt: extra laddning
    hass.states.async_set("sensor.bil_soc", "90", {"unit_of_measurement": "%"})
    c.data = plan_with(2.0, t + timedelta(minutes=20))
    await c._ev_tick(t + timedelta(minutes=20), 7.0)
    assert calls == ["turn_off", "turn_on", "turn_off"]                 # dyrt igen: pausar
    hass.states.async_set("sensor.bil_soc", "100", {"unit_of_measurement": "%"})
    c.data = plan_with(0.0, t + timedelta(minutes=30))
    await c._ev_tick(t + timedelta(minutes=30), 0.0)
    assert calls[-1] == "turn_off" and hass.states.get(CHARGER).state == "off"   # fullt: ingen mer extra laddning


async def test_options_form_rejects_shared_sensor_and_bonus_without_stop_and_accepts_good_values(hass: HomeAssistant):
    entry = await setup(hass, data=DATA)
    base = {"ev_protect": True, "ev_one_block": False, "ev_threshold_kw": 1.0, "ev_max_kw": 0, "ev_battery_kwh": 0,
            "solar_source": "forecast_solar", "solar_kwp": 0, "solar_tilt": 30, "solar_azimuth": 180, "solar_inverter_kw": 0,
            "solar_losses_pct": 14, "quiet_hours": False, "quiet_start_h": 22, "quiet_end_h": 6}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    shared = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "ev_soc_entity": "sensor.a", "ev2_name": "Frugans", "ev2_soc_entity": "sensor.a"})
    assert shared["type"] == "form" and shared["errors"] == {"base": "ev_cars_same_sensor"}
    bonus = await hass.config_entries.options.async_configure(result["flow_id"], {**base, "ev_bonus_on": True, "ev_stop_at_target": False})
    assert bonus["type"] == "form" and bonus["errors"] == {"base": "ev_bonus_needs_stop"}
    ok = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "ev_name": "Min", "ev2_name": "Frugans", "ev2_battery_kwh": 40, "ev2_max_kw": 7.4,
                            "ev_stop_at_target": True, "ev_bonus_on": True, "ev_bonus_price": 0, "ev_solar_only": True})
    assert ok["type"] == "create_entry" and ok["data"]["ev2_name"] == "Frugans" and ok["data"]["ev_solar_min_kw"] == 1.4


async def test_explanations_can_be_hidden_for_good_and_errors_always_say_why(hass: HomeAssistant):
    entry = await setup(hass, data=DATA)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "Extra laddning" in result["description_placeholders"]["ev_info"]
    base = {"ev_protect": True, "ev_one_block": False, "ev_threshold_kw": 1.0, "ev_max_kw": 0, "ev_battery_kwh": 0,
            "solar_source": "forecast_solar", "solar_kwp": 0, "solar_tilt": 30, "solar_azimuth": 180, "solar_inverter_kw": 0,
            "solar_losses_pct": 14, "quiet_hours": False, "quiet_start_h": 22, "quiet_end_h": 6}
    done = await hass.config_entries.options.async_configure(result["flow_id"], {**base, "ev_info_hidden": True})
    assert done["type"] == "create_entry" and done["data"]["ev_info_hidden"] is True
    again = await hass.config_entries.options.async_init(entry.entry_id)
    assert again["description_placeholders"]["ev_info"] == ""
    # felmeddelandena förklarar varför
    import json
    from pathlib import Path
    errors = json.loads((Path(__file__).parents[1] / "custom_components/axos_energy/translations/sv.json").read_text())["options"]["error"]
    for key in ("ev_bonus_needs_stop", "ev_window_same", "ev_cars_same_sensor"):
        assert "Varför" in errors[key], key
