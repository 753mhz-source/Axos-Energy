"""Personliga laddinställningar: maxpris, tidsfönster, helg-klartid, marginal. Och att bilen aldrig tömmer huset."""
import random
import time
from datetime import datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.core import ev_settings as es
from custom_components.axos_energy.core.ev_settings import in_window, margin_minutes, parse_clock, ready_by, rules, slot_avoided
from custom_components.axos_energy.ev_charge import DEADLINE_MARGIN_MIN, best_block_start, decide
from custom_components.axos_energy.validate import check_ev_settings
from tests.test_ev_planning import run as plan_run
from tests.test_households import NOW

TZ = ZoneInfo("Europe/Stockholm")


@pytest.fixture(autouse=True)
def swedish_time(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Stockholm")
    time.tzset()


def ev(need, hours=20, kw=7.0, **spec):
    out = {"need_kwh": need, "max_kw": kw, "ready_by": (NOW + timedelta(hours=hours)).isoformat()}
    if spec:
        out["rules"] = {"tz": "Europe/Stockholm", **spec}
    return out


def local_hour(slot):
    return datetime.fromisoformat(slot["start"]).astimezone(TZ).hour


# --- små rena funktioner ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [("22:00:00", dtime(22, 0)), ("06:30", dtime(6, 30)), (dtime(7, 15, 30), dtime(7, 15)),
                                            ("24:00:00", None), ("12:60", None), ("abc", None), ("", None), (None, None), (5, None),
                                            ("1:2:3:4", None), ("-1:00", None)])
def test_parse_clock(value, expected):
    assert parse_clock(value) == expected


@pytest.mark.parametrize("minute,start,end,expected", [
    (23 * 60, 22 * 60, 6 * 60, True), (5 * 60 + 59, 22 * 60, 6 * 60, True), (6 * 60, 22 * 60, 6 * 60, False),
    (12 * 60, 22 * 60, 6 * 60, False), (22 * 60, 22 * 60, 6 * 60, True), (0, 22 * 60, 6 * 60, True),
    (12 * 60, 9 * 60, 17 * 60, True), (17 * 60, 9 * 60, 17 * 60, False), (8 * 60 + 59, 9 * 60, 17 * 60, False),
    (3, 600, 600, True)])
def test_in_window_including_across_midnight(minute, start, end, expected):
    assert in_window(minute, start, end) is expected


def test_every_minute_of_the_day_is_in_exactly_one_of_a_window_and_its_complement():
    for start, end in [(22 * 60, 6 * 60), (9 * 60, 17 * 60), (0, 12 * 60), (13 * 60, 0)]:
        inside = sum(in_window(m, start, end) for m in range(1440))
        assert inside == (end - start) % 1440
        assert all(in_window(m, start, end) != in_window(m, end, start) for m in range(1440))


def test_rules_only_exist_when_something_is_on_and_survive_garbage():
    assert rules({}, "Europe/Stockholm") is None
    assert rules({"ev_max_price": 0}, "Europe/Stockholm") is None
    assert rules({"ev_max_price": "x"}, "Europe/Stockholm") is None
    assert rules({"ev_max_price": float("nan")}, "Europe/Stockholm") is None
    assert rules({"ev_max_price": -3}, "Europe/Stockholm") is None
    assert rules({"ev_window_on": True, "ev_window_start": "22:00:00", "ev_window_end": "22:00:00"}, "x") is None   # tomt fönster
    assert rules({"ev_window_on": True, "ev_window_start": "oväntat", "ev_window_end": "06:00:00"}, "x") is None
    assert rules({"ev_window_on": False, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}, "x") is None
    got = rules({"ev_max_price": 1.5, "ev_window_on": True, "ev_window_start": "22:00:00", "ev_window_end": "06:30:00"}, "Europe/Stockholm")
    assert got == {"tz": "Europe/Stockholm", "max_price": 1.5, "window": {"start_min": 1320, "end_min": 390}}


def test_slot_avoided_by_price_and_by_window_and_never_on_garbage():
    t = datetime(2026, 6, 20, 12, 0, tzinfo=TZ)
    assert slot_avoided(t, 2.0, {"max_price": 1.5}) and not slot_avoided(t, 1.5, {"max_price": 1.5}) and not slot_avoided(t, 1.0, {"max_price": 1.5})
    assert slot_avoided(t, 0.1, {"window": {"start_min": 1320, "end_min": 360}})
    assert not slot_avoided(t.replace(hour=23), 0.1, {"window": {"start_min": 1320, "end_min": 360}})
    for bad in (None, {}, "x", {"window": "x"}, {"window": {}}, {"max_price": "x"}, {"max_price": float("nan")}, {"max_price": 0}):
        assert slot_avoided(t, 5.0, bad) is False


def test_ready_by_weekdays_weekend_and_boundaries():
    fri_night = datetime(2026, 6, 19, 22, 0, tzinfo=TZ)          # fredag
    assert fri_night.weekday() == 4
    assert ready_by(fri_night, dtime(7, 0), None) == datetime(2026, 6, 20, 7, 0, tzinfo=TZ)
    assert ready_by(fri_night, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 20, 10, 0, tzinfo=TZ)     # lördag morgon: helgtid
    sat_night = datetime(2026, 6, 20, 22, 0, tzinfo=TZ)
    assert ready_by(sat_night, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 21, 10, 0, tzinfo=TZ)     # söndag
    sun_night = datetime(2026, 6, 21, 22, 0, tzinfo=TZ)
    assert ready_by(sun_night, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 22, 7, 0, tzinfo=TZ)      # måndag: vanlig tid
    thu_noon = datetime(2026, 6, 18, 12, 0, tzinfo=TZ)
    assert ready_by(thu_noon, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 19, 7, 0, tzinfo=TZ)
    sat_early = datetime(2026, 6, 20, 5, 0, tzinfo=TZ)
    assert ready_by(sat_early, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 20, 10, 0, tzinfo=TZ)     # idag, helgtid
    exactly = datetime(2026, 6, 20, 10, 0, tzinfo=TZ)
    assert ready_by(exactly, dtime(7, 0), dtime(10, 0)) == datetime(2026, 6, 21, 10, 0, tzinfo=TZ)       # inte "nu"


def test_ready_by_is_always_in_the_future_and_within_a_week_for_every_start():
    start = datetime(2026, 3, 25, 0, 0, tzinfo=TZ)                # över sommartidsbytet
    for step in range(0, 14 * 24 * 4):
        now = start + timedelta(minutes=15 * step)
        for weekend in (None, dtime(9, 30)):
            r = ready_by(now, dtime(7, 0), weekend)
            assert r > now and r - now <= timedelta(days=2, hours=1), (now, r)


@pytest.mark.parametrize("value,expected", [(None, 30.0), ("x", 30.0), (float("nan"), 30.0), (-5, 0.0), (0, 0.0), (45, 45.0), (9999, 360.0)])
def test_margin_is_sane(value, expected):
    conf = {} if value is None else {"ev_margin_min": value}
    assert margin_minutes(conf) == expected


def test_validation_of_window_and_times():
    assert check_ev_settings({}) is None
    assert check_ev_settings({"ev_window_on": False, "ev_window_start": "22:00:00", "ev_window_end": "22:00:00"}) is None
    assert check_ev_settings({"ev_window_on": True, "ev_window_start": "22:00:00", "ev_window_end": "22:00:00"}) == "ev_window_same"
    assert check_ev_settings({"ev_window_on": True, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00"}) is None
    assert check_ev_settings({"ev_window_on": True, "ev_window_start": "xx", "ev_window_end": "06:00:00"}) == "ev_time_invalid"
    assert check_ev_settings({"ev_weekend_on": True, "ev_ready_weekend": "nonsens"}) == "ev_time_invalid"
    assert check_ev_settings({"ev_weekend_on": True, "ev_ready_weekend": "09:00:00"}) is None


# --- i planen --------------------------------------------------------------------------------------------------------
def test_no_rules_means_exactly_the_old_plan(tmp_path):
    a = plan_run(tmp_path, ev(20))
    b = plan_run(tmp_path, {**ev(20), "rules": None})
    assert [s["ev_kw"] for s in a["plan"]] == [s["ev_kw"] for s in b["plan"]]
    assert not any(s["ev_avoid"] for s in a["plan"])


def test_max_price_keeps_charging_below_the_limit_when_there_is_time(tmp_path):
    opt = plan_run(tmp_path, ev(20, hours=22, max_price=1.2))
    assert opt["ev"]["unmet_kwh"] == 0 and abs(opt["ev"]["planned_kwh"] - 20) < 0.1
    charged = [s for s in opt["plan"] if s["ev_kw"] > 0.01]
    assert charged and all(s["buy_price_sek_kwh"] <= 1.2 + 1e-9 for s in charged), [s["buy_price_sek_kwh"] for s in charged]
    assert not any(s["ev_avoid"] for s in charged)


def test_max_price_never_leaves_the_car_uncharged_when_it_would_not_make_it_otherwise(tmp_path):
    # Hela natten kostar 1,0: gränsen 0,5 förbjuder allt, men 20 kWh på 5 timmar måste ändå laddas
    opt = plan_run(tmp_path, ev(20, hours=5, max_price=0.5))
    assert opt["ev"]["unmet_kwh"] == 0 and abs(opt["ev"]["planned_kwh"] - 20) < 0.1
    assert all(s["ev_avoid"] for s in opt["plan"] if s["ev_kw"] > 0.01)


def test_window_restricts_to_the_allowed_hours_across_midnight(tmp_path):
    # 22-06: bilen ska laddas inom natten. Planen börjar 00:07 så första sex timmarna är tillåtna.
    opt = plan_run(tmp_path, ev(30, hours=23, window={"start_min": 22 * 60, "end_min": 6 * 60}))
    charged = [s for s in opt["plan"] if s["ev_kw"] > 0.01]
    assert opt["ev"]["unmet_kwh"] == 0 and charged
    assert all(local_hour(s) >= 22 or local_hour(s) < 6 for s in charged)


def test_window_forces_charging_into_the_window_even_if_other_hours_are_cheaper(tmp_path):
    # Natten (billigast) är förbjuden, fönstret är 12-16: bilen laddar där i stället
    opt = plan_run(tmp_path, ev(10, hours=23, window={"start_min": 12 * 60, "end_min": 16 * 60}))
    charged = [s for s in opt["plan"] if s["ev_kw"] > 0.01]
    assert opt["ev"]["unmet_kwh"] == 0 and charged and all(12 <= local_hour(s) < 16 for s in charged)


def test_window_is_ignored_when_the_car_would_otherwise_not_be_full(tmp_path):
    opt = plan_run(tmp_path, ev(40, hours=8, window={"start_min": 12 * 60, "end_min": 14 * 60}))   # fönstret ligger efter klar-tiden
    assert opt["ev"]["unmet_kwh"] == 0 and abs(opt["ev"]["planned_kwh"] - 40) < 0.1
    assert any(s["ev_avoid"] for s in opt["plan"] if s["ev_kw"] > 0.01)


def test_garbage_rules_never_break_the_plan(tmp_path):
    for bad in ("x", 5, {"max_price": "x", "window": 3}, {"tz": "Mars/Olympus", "max_price": 1.0}, {"window": {"start_min": "a", "end_min": None}}):
        opt = plan_run(tmp_path, {**ev(10), "rules": bad})
        assert opt["ev"]["unmet_kwh"] == 0 and opt["ev_status"] == "planerad"


def test_house_battery_never_covers_the_car_in_random_scenarios(tmp_path):
    """Hundratals slumpade hushåll, priser och önskemål: urladdningen är aldrig större än husets egen last när bilen laddas."""
    rnd = random.Random(20261217)
    checked = 0
    for n in range(40):
        load = round(rnd.uniform(0.2, 3.0), 2)
        spec = {}
        if rnd.random() < 0.6:
            spec["max_price"] = round(rnd.uniform(0.3, 4.0), 2)
        if rnd.random() < 0.6:
            spec["window"] = {"start_min": rnd.randrange(0, 1440, 15), "end_min": rnd.randrange(0, 1440, 15)}
            if spec["window"]["start_min"] == spec["window"]["end_min"]:
                del spec["window"]
        opt = plan_run(tmp_path, ev(rnd.uniform(3, 60), hours=rnd.uniform(2, 34), kw=rnd.choice([3.7, 7.4, 11.0]), **spec),
                       soc=rnd.choice([10.0, 50.0, 100.0]), prof={"_load": load, "_solar_w": rnd.choice([0, 3000, 8000])},
                       cfg={"battery_capacity_kwh": rnd.choice([5.0, 10.0, 20.0]), "max_battery_power_kw": rnd.choice([3.0, 5.0, 10.0])})
        if not opt.get("ev"):
            continue
        for s in opt["plan"]:
            if s["action"] == "discharge":
                assert s["battery_power_kw"] <= load + 0.011, (n, s, load, spec)
            if s["ev_kw"] > 0.01:
                checked += 1
        assert opt["ev"]["planned_kwh"] <= opt["ev"]["need_kwh"] + 0.05
    assert checked > 100


# --- blockläget och vanlig styrning respekterar önskemålen ----------------------------------------------------------
def test_block_start_avoids_penalised_quarters():
    s = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("UTC"))
    rows = [{"start": (s + timedelta(minutes=15 * i)).isoformat(), "buy_price_sek_kwh": 0.5 if i < 8 else 1.0, "ev_avoid": i < 8}
            for i in range(24)]
    assert best_block_start(rows, s, s + timedelta(hours=6), 1.0) == s + timedelta(hours=2)       # de billiga men förbjudna hoppas över
    allowed = [{**r, "ev_avoid": False} for r in rows]
    assert best_block_start(allowed, s, s + timedelta(hours=6), 1.0) == s


def test_bigger_margin_makes_axos_start_earlier():
    now = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("UTC"))
    ready = now + timedelta(hours=3)
    kwargs = dict(need_kwh=10, max_kw=7.4, ready_by=ready, plan_ok=True, plan_wants_charge=False, paused_since=None)
    assert decide(now, **kwargs)[0] == "pause"                                # 3 h, behöver ca 2 h: det finns tid över
    assert decide(now, **kwargs, margin_min=150)[0] == "on"                   # med 2,5 h marginal är det redan dags
    assert decide(now, **kwargs, margin_min=DEADLINE_MARGIN_MIN)[0] == "pause"


# --- i Home Assistant ------------------------------------------------------------------------------------------------
async def test_coordinator_passes_rules_weekend_and_margin(hass: HomeAssistant):
    from custom_components.axos_energy.const import DOMAIN
    from tests.test_control_switch import setup
    from tests.test_integration import DATA
    entry = await setup(hass, data={**DATA, "ev_max_price": 1.4, "ev_window_on": True, "ev_window_start": "22:00:00",
                                    "ev_window_end": "06:00:00", "ev_weekend_on": True, "ev_ready_weekend": "10:00:00", "ev_margin_min": 60})
    c = hass.data[DOMAIN][entry.entry_id]
    c.ev_need_kwh = 10.0
    fri = datetime(2026, 6, 19, 22, 0).astimezone()
    req = c.ev_request(fri)
    assert c.ev_ready_by.weekday() == 5 and (c.ev_ready_by.hour, c.ev_ready_by.minute) == (10, 0)
    assert datetime.fromisoformat(req["ready_by"]) == c.ev_ready_by - timedelta(minutes=60)
    assert req["rules"]["max_price"] == 1.4 and req["rules"]["window"] == {"start_min": 1320, "end_min": 360}
    mon = datetime(2026, 6, 21, 22, 0).astimezone()                      # söndag kväll: nästa klar-tid är måndag
    c.ev_request(mon)
    assert c.ev_ready_by.weekday() == 0 and c.ev_ready_by.hour == 7


async def test_defaults_change_nothing(hass: HomeAssistant):
    from custom_components.axos_energy.const import DOMAIN
    from tests.test_control_switch import setup
    from tests.test_integration import DATA
    entry = await setup(hass, data=DATA)
    c = hass.data[DOMAIN][entry.entry_id]
    c.ev_need_kwh = 10.0
    now = datetime(2026, 6, 19, 22, 0).astimezone()
    req = c.ev_request(now)
    assert req["rules"] is None
    assert c.ev_ready_by == datetime(2026, 6, 20, 7, 0).astimezone()
    assert datetime.fromisoformat(req["ready_by"]) == c.ev_ready_by - timedelta(minutes=30)


async def test_options_form_saves_and_rejects_bad_window(hass: HomeAssistant):
    from tests.test_control_switch import setup
    from tests.test_integration import DATA
    entry = await setup(hass, data=DATA)
    base = {"ev_protect": True, "ev_one_block": False, "ev_threshold_kw": 1.0, "ev_max_kw": 0, "ev_battery_kwh": 0,
            "solar_source": "forecast_solar", "solar_kwp": 0, "solar_tilt": 30, "solar_azimuth": 180, "solar_inverter_kw": 0,
            "solar_losses_pct": 14, "quiet_hours": False, "quiet_start_h": 22, "quiet_end_h": 6,
            "ev_max_price": 1.5, "ev_window_on": True, "ev_window_start": "22:00:00", "ev_window_end": "06:00:00",
            "ev_weekend_on": True, "ev_ready_weekend": "09:30:00", "ev_margin_min": 45}
    result = await hass.config_entries.options.async_init(entry.entry_id)
    bad = await hass.config_entries.options.async_configure(result["flow_id"], {**base, "ev_window_end": "22:00:00"})
    assert bad["type"] == "form" and bad["errors"] == {"base": "ev_window_same"}
    ok = await hass.config_entries.options.async_configure(result["flow_id"], base)
    assert ok["type"] == "create_entry" and ok["data"]["ev_max_price"] == 1.5 and ok["data"]["ev_ready_weekend"] == "09:30:00"
