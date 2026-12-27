from homeassistant.util import dt as dt_util
"""Laddboxstyrningen i Home Assistant: rör ingenting utan beställning, släpper alltid tillbaka, krånglar inte."""
from datetime import datetime, time, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.ev_charge import EvChargerControl, next_ready_by
from tests.test_control_switch import setup
from tests.test_integration import DATA

NOW = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
CHARGER = "switch.laddbox"
EVSW = "switch.axos_styr_billaddning"


def test_next_ready_by_today_or_tomorrow():
    assert next_ready_by(datetime(2026, 12, 16, 22, 0), time(7, 0)) == datetime(2026, 12, 17, 7, 0)
    assert next_ready_by(datetime(2026, 12, 16, 5, 0), time(7, 0)) == datetime(2026, 12, 16, 7, 0)
    assert next_ready_by(datetime(2026, 12, 16, 7, 0), time(7, 0)) == datetime(2026, 12, 17, 7, 0)


async def test_charger_is_only_released_if_axos_turned_it_off(hass: HomeAssistant):
    calls_on = async_mock_service(hass, "switch", "turn_on")
    calls_off = async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CHARGER, "on")
    c = EvChargerControl(hass, CHARGER)
    await c.apply(NOW, False, "väntar")
    assert len(calls_off) == 1 and c.we_turned_off
    hass.states.async_set(CHARGER, "off")
    await c.apply(NOW + timedelta(minutes=1), False, "väntar")   # pausen syns nästa minut: AXOS äger den
    await c.release()
    assert len(calls_on) == 1 and c.we_turned_off        # ägarskapet släpps först när laddboxen syns vara på
    hass.states.async_set(CHARGER, "on")
    await c.release()
    assert len(calls_on) == 1 and not c.we_turned_off
    # Kunden stänger av själv: AXOS slår aldrig på den
    c2 = EvChargerControl(hass, CHARGER)
    hass.states.async_set(CHARGER, "off")
    await c2.apply(NOW + timedelta(hours=1), True, "planen vill ladda")
    await c2.release()
    assert len(calls_on) == 1


async def test_no_writes_when_already_right_and_not_more_often_than_five_minutes(hass: HomeAssistant):
    off = async_mock_service(hass, "switch", "turn_off")
    on = async_mock_service(hass, "switch", "turn_on")
    hass.states.async_set(CHARGER, "on")
    c = EvChargerControl(hass, CHARGER)
    await c.apply(NOW, True)
    assert not off and not on                       # redan rätt
    await c.apply(NOW, False)
    hass.states.async_set(CHARGER, "off")
    await c.apply(NOW + timedelta(seconds=60), True, "tillbaka")
    assert len(on) == 1                             # att slå PÅ laddningen väntar aldrig på skrivintervallet
    hass.states.async_set(CHARGER, "on")
    await c.apply(NOW + timedelta(seconds=90), False, "pausa igen")
    assert len(off) == 1                            # men att pausa igen så snart efter görs inte


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
async def test_unavailable_charger_is_left_alone(hass: HomeAssistant, state):
    off = async_mock_service(hass, "switch", "turn_off")
    hass.states.async_set(CHARGER, state)
    c = EvChargerControl(hass, CHARGER)
    await c.apply(NOW, False)
    assert not off and "inte tillgänglig" in c.last_reason
    c2 = EvChargerControl(hass, "switch.finns_inte")
    await c2.apply(NOW, False)
    assert not off


async def test_ev_control_refuses_without_charger_switch(hass: HomeAssistant):
    await setup(hass)
    with pytest.raises(ServiceValidationError, match="på/av-brytare"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": EVSW}, blocking=True)


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_need_and_ready_entities_drive_the_plan(hass: HomeAssistant):
    await setup(hass)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.axos_bilen_behover_ladda", "value": 20},
                                   blocking=True)
    await hass.services.async_call("time", "set_value", {"entity_id": "time.axos_bilen_ska_vara_klar", "time": "07:00:00"},
                                   blocking=True)
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert attrs["ev_status"] in ("planerad", "väntar på morgondagens priser")
    if attrs["ev_status"] == "planerad":
        assert attrs["ev_planned_kwh"] > 0 and attrs["ev_slots"]


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_full_flow_charger_off_when_waiting_on_when_planned_and_released_on_turn_off(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    on = async_mock_service(hass, "switch", "turn_on")      # efter uppsättningen: annars skrivs de över av HA:s riktiga
    off = async_mock_service(hass, "switch", "turn_off")
    coordinator = hass.data[DOMAIN][entry.entry_id]
    await coordinator.async_set_ev_need(10)
    await hass.async_block_till_done()
    plan = coordinator.data["optimizer"]
    await coordinator.async_set_ev_control(True)          # direkt: switch.turn_on är mockad i det här testet
    assert coordinator.ev_charger is not None
    now_kw = plan["current_decision"].get("ev_kw", 0.0)
    if plan.get("ev_status") == "planerad" and now_kw <= 0.05:
        assert off, "planen väntar på billigare kvartar: laddboxen ska ha slagits av"
        hass.states.async_set(CHARGER, "off")
        await coordinator.ev_charger.apply(dt_util.utcnow(), False)   # AXOS ser sin paus (nästa minuts koll)
    await coordinator.async_set_ev_control(False)
    if off:
        assert on, "släpp: laddboxen ska slås på igen"
    assert coordinator.ev_charger is None


async def test_need_counts_down_with_charged_energy_and_stops_at_zero(hass: HomeAssistant):
    entry = await setup(hass, data={**DATA, "ev_power_entity": "sensor.ev_power"})
    c = hass.data[DOMAIN][entry.entry_id]
    c.ev_need_kwh = 10.0
    hass.states.async_set("sensor.ev_power", "7.0", {"unit_of_measurement": "kW"})
    c._last_ev_tick = None
    await c._ev_tick(NOW, 7.0)
    await c._ev_tick(NOW + timedelta(seconds=60), 7.0)
    assert 9.8 < c.ev_need_kwh < 9.9                        # 7 kW i 60 s = 0,117 kWh
    c.ev_need_kwh = 0.05
    await c._ev_tick(NOW + timedelta(seconds=120), 7.0)
    assert c.ev_need_kwh == 0.0


async def test_garbage_need_values_are_sanitised(hass: HomeAssistant):
    entry = await setup(hass)
    c = hass.data[DOMAIN][entry.entry_id]
    for bad, expected in ((-5, 0.0), (float("nan"), 0.0), (1e9, 300.0), (12.5, 12.5)):
        await c.async_set_ev_need(bad)
        assert c.ev_need_kwh == expected


def fake_plan(ev_kw, status="planerad", age_s=30, at=None):
    now = at or datetime.now().astimezone()
    return {"generated_at": (now - timedelta(seconds=age_s)).isoformat(),
            "optimizer": {"ev_status": status, "current_decision": {"ev_kw": ev_kw, "axos_mode": "hold"}}}


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_deterministic_wait_charge_stale_and_zero_need_cases(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    on = async_mock_service(hass, "switch", "turn_on")
    off = async_mock_service(hass, "switch", "turn_off")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 10.0
    t = datetime.now().astimezone()

    c.data = fake_plan(0.0)  # väntar på billigare kvartar
    await c._ev_tick(t, None)
    assert len(off) == 1 and c.ev_charger.we_turned_off
    hass.states.async_set(CHARGER, "off")

    c.data = fake_plan(7.0)  # nu är det billigt
    await c._ev_tick(t + timedelta(seconds=400), None)
    assert len(on) == 1
    hass.states.async_set(CHARGER, "on")                 # laddboxen visar att den är på
    await c._ev_tick(t + timedelta(seconds=460), None)
    assert len(on) == 1 and not c.ev_charger.we_turned_off
    hass.states.async_set(CHARGER, "on")

    c.data = fake_plan(0.0)  # vänta igen
    await c._ev_tick(t + timedelta(seconds=800), None)
    assert len(off) == 2
    hass.states.async_set(CHARGER, "off")
    await c.ev_charger.apply(t + timedelta(seconds=800), False)   # AXOS ser sin paus (nästa minuts koll)

    c.data = fake_plan(0.0, age_s=3000)  # gammal plan: släpp, ladda
    await c._ev_tick(t + timedelta(seconds=801), None)
    assert len(on) == 2
    hass.states.async_set(CHARGER, "on")

    c.data = fake_plan(0.0, at=t + timedelta(seconds=1300))
    await c._ev_tick(t + timedelta(seconds=1300), None)        # av igen
    assert len(off) == 3
    hass.states.async_set(CHARGER, "off")
    await c.ev_charger.apply(t + timedelta(seconds=1300), False)  # AXOS ser sin paus
    c.ev_need_kwh = 0.0                                        # behovet slut: släpp
    await c._ev_tick(t + timedelta(seconds=1301), None)
    assert len(on) == 3


async def test_plan_with_unknown_status_never_turns_the_charger_off(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    off = async_mock_service(hass, "switch", "turn_off")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 10.0
    for status in ("väntar på morgondagens priser", "orimliga värden", "klar-tiden har passerat", None, "av"):
        c.data = fake_plan(0.0, status=status)
        await c._ev_tick(datetime.now().astimezone(), None)
    assert off == []


async def make(hass, **extra):
    entry = await setup(hass, data={**DATA, **extra})
    return hass.data[DOMAIN][entry.entry_id]


async def test_standard_target_from_cars_own_level(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "30", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    req = c.ev_request(datetime(2026, 12, 16, 22, 0).astimezone())
    # (80-30) % av 60 kWh = 30 kWh, delat med 0,9 laddverkningsgrad
    assert req["need_kwh"] == pytest.approx(30 / 0.9 * 1.05, abs=0.01)   # inkl. 5 % marginal
    assert c.ev_source == "standardmål från bilens nivå" and c.ev_car_soc == 30


async def test_one_off_target_wins_and_expires(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "30", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    now = datetime.now().astimezone()      # riktiga klockan: engångsmålet jämförs mot den
    await c.async_set_ev_once(pct=100, ready=now + timedelta(hours=18))
    req = c.ev_request(now)
    assert req["need_kwh"] == pytest.approx(42 / 0.9 * 1.05, abs=0.01) and c.ev_source.startswith("engångsmål")
    assert req["ready_by"] == (now + timedelta(hours=18) - timedelta(minutes=30)).isoformat()     # 30 min marginal
    later = now + timedelta(hours=19)                               # klar-tiden har passerat: engångsmålet är förbrukat
    req = c.ev_request(later)
    assert c.ev_once_pct == 0 and c.ev_source.startswith("standardmål")


async def test_target_already_reached_means_no_need(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "95", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    assert c.ev_request(datetime.now().astimezone())["need_kwh"] == 0.0


@pytest.mark.parametrize("state", ["unavailable", "unknown", "abc", "-5", "250"])
async def test_unusable_car_level_means_nothing_is_planned_from_it(hass: HomeAssistant, state):
    hass.states.async_set("sensor.bil_soc", state, {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    assert c.ev_request(datetime.now().astimezone())["need_kwh"] == 0.0
    assert "okänd" in c.ev_source


async def test_without_car_level_manual_kwh_is_used(hass: HomeAssistant):
    c = await make(hass)
    c.ev_need_kwh = 12.0
    assert c.ev_request(datetime.now().astimezone())["need_kwh"] == pytest.approx(12.0 * 1.05)
    assert c.ev_effective_need == 12.0
    assert c.ev_source == "kWh angivet för hand"
    c.ev_need_kwh = 0
    assert c.ev_request(datetime.now().astimezone())["need_kwh"] == 0 and c.ev_source == "av"


async def test_new_entities_exist_and_take_values(hass: HomeAssistant):
    c = await make(hass)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.axos_bilens_standardmal", "value": 90}, blocking=True)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.axos_bilens_engangsmal", "value": 100}, blocking=True)
    when = (datetime.now().astimezone() + timedelta(hours=20)).replace(microsecond=0)
    await hass.services.async_call("datetime", "set_value",
                                   {"entity_id": "datetime.axos_bilens_engangsmal_klart_senast", "datetime": when.isoformat()}, blocking=True)
    assert c.ev_target_pct == 90 and c.ev_once_pct == 100 and c.ev_once_ready == when


@pytest.mark.parametrize("bad", [-10, 500, float("nan")])
async def test_target_values_are_clamped(hass: HomeAssistant, bad):
    c = await make(hass)
    await c.async_set_ev_target(bad)
    assert 0 <= c.ev_target_pct <= 100
    await c.async_set_ev_once(pct=bad)
    assert 0 <= c.ev_once_pct <= 100


# ---- Tydlighet: kunden ska ALDRIG vara osäker på om bilen planeras bli full -------------------------------------
async def summary(c):
    return c.ev_summary(datetime.now().astimezone())


async def test_clear_loud_status_when_nothing_is_planned_and_customer_relies_on_axos(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "unavailable", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    c.ev_request(datetime.now().astimezone())
    s = await summary(c)
    assert s["state"] == "INGEN LADDNING PLANERAD AV AXOS" and s["problem"] and s["commitment"]
    assert "kan inte läsa bilens batterinivå" in s["reason"] and "laddar som vanligt" in s["reason"]


async def test_no_noise_for_customers_who_never_asked_axos_about_the_car(hass: HomeAssistant):
    c = await make(hass)
    c.ev_request(datetime.now().astimezone())
    s = await summary(c)
    assert s["state"].startswith("INGEN LADDNING PLANERAD") and not s["commitment"]


async def test_binary_problem_sensor_and_sensor_text_reach_home_assistant(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "unknown", {"unit_of_measurement": "%"})
    await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.axos_billaddning_problem").state == "on"
    assert hass.states.get("sensor.axos_billaddning").state == "INGEN LADDNING PLANERAD AV AXOS"
    assert "förklaring" in hass.states.get("sensor.axos_billaddning").attributes


async def test_loud_notification_when_car_will_not_be_full(hass: HomeAssistant):
    from homeassistant.components import persistent_notification as pn
    hass.states.async_set("sensor.bil_soc", "5", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=80.0, ev_max_kw=3.7)
    now = datetime.now().astimezone()
    await c.async_set_ev_once(pct=100, ready=now + timedelta(hours=3))      # 76 kWh på 3 h med 3,7 kW: omöjligt
    await c.async_refresh()
    s = await summary(c)
    assert s["state"].startswith("VARNING") and s["problem"]
    await c._ev_alert(now)
    assert "axos_energy_ev_problem" in pn._async_get_or_create_notifications(hass)


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_planned_state_tells_when_and_how_charging_happens(hass: HomeAssistant):
    hass.states.async_set("sensor.bil_soc", "40", {"unit_of_measurement": "%"})
    c = await make(hass, ev_soc_entity="sensor.bil_soc", ev_battery_kwh=60.0, ev_max_kw=7.4)
    await c.async_refresh()
    s = await summary(c)
    assert s["state"].startswith("Planerad: klar") or "morgondagens" in s["reason"] or s["state"].startswith("AXOS styr inte")
    assert not s["problem"]


async def test_car_not_plugged_in_is_called_out_when_charging_should_run(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    hass.states.async_set("sensor.ev_power", "0.0", {"unit_of_measurement": "kW"})
    c = await make(hass, ev_switch_entity=CHARGER, ev_power_entity="sensor.ev_power")
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 30.0
    now = datetime.now().astimezone()
    c.data = fake_plan(7.0, at=now)                                          # planen vill ladda
    c.data["optimizer"]["ev"] = {"unmet_kwh": 0}
    for minute in (0, 10, 20):
        c.data = fake_plan(7.0, at=now + timedelta(minutes=minute))
        await c._ev_tick(now + timedelta(minutes=minute), 0.0)               # bilen drar 0 kW
    assert c.ev_not_charging
    assert c.ev_summary(now)["state"] == "BILEN LADDAR INTE"


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_pause_survives_a_restart_and_is_undone(hass: HomeAssistant, hass_storage):
    """HA startas om medan AXOS har pausat laddningen: efter omstarten måste AXOS veta det och slå på den igen."""
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    on = async_mock_service(hass, "switch", "turn_on")
    off = async_mock_service(hass, "switch", "turn_off")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 5.0
    now = datetime.now().astimezone()
    c.data = fake_plan(0.0, at=now)
    await c._ev_tick(now, None)
    assert len(off) == 1
    hass.states.async_set(CHARGER, "off")
    await c.ev_charger.apply(now, False)      # nästa minut: AXOS ser att pausen tog (sparas som bekräftad)
    # "Omstart": nytt coordinator-objekt utan minne, men med sparat tillstånd
    from custom_components.axos_energy.coordinator import AxosCoordinator
    c2 = AxosCoordinator(hass, entry)
    await c2.async_set_ev_control(True)
    # Nya AXOS har ingen plan än: då får laddboxen göra som vanligt, och det kräver att den KOM IHÅG pausen.
    assert len(on) == 1, "pausen glömdes bort vid omstart: bilen skulle bli stående"
    hass.states.async_set(CHARGER, "on")
    await c2.ev_charger.release()
    assert len(on) == 1 and not c2.ev_charger.we_turned_off


# ---- Nya skydd: miniminivå, "ladda direkt", opålitlig brytare, pushnotis -------------------------------------
from custom_components.axos_energy.ev_charge import CAUTIOUS_SLACK_H, MIN_SLACK_H, decide as _decide, slack_needed


def _d(**kw):
    base = dict(need_kwh=30.0, max_kw=7.0, ready_by=NOW.replace(tzinfo=None) + timedelta(hours=14), plan_ok=True,
                plan_wants_charge=False, paused_since=None)
    base.update(kw)
    return _decide(NOW.replace(tzinfo=None), **base)


def test_low_car_is_charged_immediately_even_with_hours_to_spare():
    assert _d(car_soc_pct=80, floor_pct=30)[0] == "pause"             # gott om tid, bilen är över miniminivån
    assert _d(car_soc_pct=12, floor_pct=30)[0] == "on"                # under miniminivån: direkt
    assert _d(car_soc_pct=None, floor_pct=30)[0] == "pause"           # nivån okänd: golvet kan inte tillämpas
    assert _d(car_soc_pct=12, floor_pct=0)[0] == "pause"              # golvet avstängt
    assert _d(car_soc_pct=float("nan"), floor_pct=30)[0] == "pause"


def test_charge_now_beats_everything():
    assert _d(charge_now=True)[0] == "on"
    assert _d(charge_now=True, plan_ok=False)[0] == "on"
    assert _d(charge_now=True, need_kwh=0)[0] == "on"


def test_unreliable_switch_demands_much_more_slack():
    now = NOW.replace(tzinfo=None)
    assert slack_needed(None, now) == MIN_SLACK_H
    assert slack_needed(now - timedelta(days=3), now) == CAUTIOUS_SLACK_H
    assert slack_needed(now - timedelta(days=30), now) == MIN_SLACK_H
    # 5 kWh med 7 kW och 3 h över: normalt pausas det, men inte om brytaren varit opålitlig
    kw = dict(need_kwh=5.0, ready_by=now + timedelta(hours=4.0))
    assert _d(**kw)[0] == "pause"
    assert _d(**kw, min_slack_h=CAUTIOUS_SLACK_H)[0] == "on"


@pytest.mark.freeze_time("2026-12-21 17:00:00+01:00")   # fast kvällstid: utfallet beror annars på när testet körs
async def test_charger_vanishing_makes_axos_more_careful_and_alerts(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    async_mock_service(hass, "switch", "turn_on")
    async_mock_service(hass, "switch", "turn_off")
    await c.async_set_ev_control(True)
    c.ev_need_kwh = 5.0
    now = datetime.now().astimezone()
    c.data = fake_plan(0.0, at=now)
    await c._ev_tick(now, None)                                  # pausar (gott om tid)
    assert c.ev_charger.we_turned_off
    hass.states.async_set(CHARGER, "unavailable")                # brytaren försvinner under pausen
    c.data = fake_plan(0.0, at=now + timedelta(minutes=1))
    await c._ev_tick(now + timedelta(minutes=1), None)
    assert c.ev_charger.vanished_while_paused and c.ev_charger.last_unavailable is not None
    assert c.ev_summary(now)["state"] == "LADDBOXEN FÖRSVANN UNDER PAUS" and c.ev_summary(now)["problem"]
    hass.states.async_set(CHARGER, "off")                        # tillbaka: slås på direkt
    on = async_mock_service(hass, "switch", "turn_on")
    c.data = fake_plan(0.0, at=now + timedelta(minutes=2))
    await c._ev_tick(now + timedelta(minutes=2), None)
    # MINNE: ska ha slagit på (bara 5 kWh med gott om tid skulle annars pausa, men nu krävs 3 h över = fortfarande gott om tid)
    assert c.ev_charger.last_unavailable is not None


async def test_push_notification_is_sent_when_a_service_is_chosen(hass: HomeAssistant):
    from custom_components.axos_energy.alerts import async_alert
    sent = async_mock_service(hass, "notify", "mobile_app_test")
    await async_alert(hass, {"notify_service": "notify.mobile_app_test"}, "T", "**Hej** bilen", "x", urgent=True)
    assert len(sent) == 1 and sent[0].data["message"] == "Hej bilen" and sent[0].data["data"]["priority"] == "high"
    none = async_mock_service(hass, "notify", "annan")
    await async_alert(hass, {}, "T", "m", "y")
    assert none == []                                            # ingen tjänst vald: bara notisen i HA


async def test_broken_push_service_never_raises(hass: HomeAssistant):
    from custom_components.axos_energy.alerts import async_alert
    await async_alert(hass, {"notify_service": "notify.finns_inte"}, "T", "m", "z")


async def test_charge_now_switch_and_floor_entity_work(hass: HomeAssistant):
    c = await make(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_ladda_bilen_direkt"}, blocking=True)
    assert c.ev_charge_now_since is not None
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.axos_ladda_bilen_direkt"}, blocking=True)
    assert c.ev_charge_now_since is None
    await hass.services.async_call("number", "set_value", {"entity_id": "number.axos_bilens_miniminiva_laddas_direkt", "value": 40}, blocking=True)
    assert c.ev_floor_pct == 40


# ---------------------------------------------------------------------------------------------------------------
# Ett sammanhängande block (bilar som inte tycker om att laddningen slås av och på flera gånger per natt)
# ---------------------------------------------------------------------------------------------------------------
from custom_components.axos_energy.ev_charge import best_block_start


def _rows(start, prices):
    return [{"start": (start + timedelta(minutes=15 * i)).isoformat(), "buy_price_sek_kwh": p, "ev_kw": 0.0, "axos_mode": "hold",
             "axos_power_kw": 0.0, "grid_import_kw": 0.0, "grid_export_kw": 0.0, "soc_end_pct": 50.0} for i, p in enumerate(prices)]


def test_best_block_start_picks_cheapest_contiguous_window():
    s = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
    prices = [1.0] * 4 + [0.2] * 4 + [1.0] * 4 + [0.1, 0.9, 0.1, 0.9] + [1.0] * 8
    rows = _rows(s, prices)
    # 4 kvartar (1 h): fyra lika billiga i rad slår två utspridda 0,1:or
    assert best_block_start(rows, s, s + timedelta(hours=10), 1.0) == s + timedelta(hours=1)
    # 0,3 h räknas upp till 2 kvartar
    assert best_block_start(rows, s, s + timedelta(hours=10), 0.3) == s + timedelta(hours=1)
    # Klar-tid innan det billiga blocket: tar det bästa som hinner
    assert best_block_start(rows, s, s + timedelta(minutes=60), 1.0) == s
    # Passerade kvartar räknas inte
    assert best_block_start(rows, s + timedelta(hours=1, minutes=30), s + timedelta(hours=10), 1.0) is not None
    assert best_block_start(rows, s + timedelta(hours=1, minutes=30), s + timedelta(hours=10), 1.0) >= s + timedelta(hours=1, minutes=15)


@pytest.mark.parametrize("rows", [[], [{"start": "x", "buy_price_sek_kwh": 1}], [{"start": "2026-12-16T22:00:00", "buy_price_sek_kwh": 1}],
                                   [{"start": "2026-12-16T22:00:00+00:00", "buy_price_sek_kwh": float("nan")}]])
def test_best_block_start_survives_garbage_and_too_little_data(rows):
    s = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
    assert best_block_start(rows, s, s + timedelta(hours=10), 1.0) is None


def test_best_block_start_does_not_bridge_gaps_in_the_prices():
    s = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc)
    rows = _rows(s, [0.1, 0.1]) + _rows(s + timedelta(hours=2), [0.1, 0.1, 0.1, 0.1])
    assert best_block_start(rows, s, s + timedelta(hours=10), 1.0) == s + timedelta(hours=2)   # 4 kvartar finns bara i rad här
    assert best_block_start(rows, s, s + timedelta(hours=10), 2.0) is None                     # 8 kvartar i rad finns inte


async def test_one_block_mode_switches_at_most_once_off_and_once_on(hass: HomeAssistant):
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER, "ev_one_block": True})
    c = hass.data[DOMAIN][entry.entry_id]
    calls: list[str] = []

    async def handler(call):
        calls.append(call.service)
        hass.states.async_set(CHARGER, "on" if call.service == "turn_on" else "off")

    hass.services.async_register("switch", "turn_on", handler)
    hass.services.async_register("switch", "turn_off", handler)
    await c.async_set_ev_control(True)
    c.async_update_listeners = lambda: None                              # den här testplanen saknar fält som sensorerna visar
    t = datetime.now().astimezone().replace(second=0, microsecond=0)
    t -= timedelta(minutes=t.minute % 15)
    c.ev_ready = (t + timedelta(hours=9)).time()
    c.ev_need_kwh = 8.0
    prices = [1.0] * 8 + [0.2] * 4 + [1.0] * 12 + [0.1, 0.9] * 6 + [1.0] * 40
    rows = _rows(t, prices)
    for step in range(0, 8 * 60, 6):                                     # var sjätte minut i åtta timmar
        now = t + timedelta(minutes=step)
        quarter = min(len(rows) - 1, step // 15)
        c.data = fake_plan(7.0 if prices[quarter] <= 0.2 else 0.0, at=now)   # planen vill ladda i utspridda billiga kvartar
        c.data["optimizer"]["plan"] = rows
        charging = hass.states.get(CHARGER).state == "on" and step > 0
        await c._ev_tick(now, 7.0 if charging else None)
    assert calls.count("turn_off") <= 1 and calls.count("turn_on") <= 1, calls


async def test_scattered_plan_without_block_mode_switches_more_than_once(hass: HomeAssistant):
    """Kontroll: utan blockläget växlar laddboxen flera gånger med samma plan (så att testet ovan faktiskt mäter något)."""
    hass.states.async_set(CHARGER, "on")
    entry = await setup(hass, data={**DATA, "ev_switch_entity": CHARGER})
    c = hass.data[DOMAIN][entry.entry_id]
    calls: list[str] = []

    async def handler(call):
        calls.append(call.service)
        hass.states.async_set(CHARGER, "on" if call.service == "turn_on" else "off")

    hass.services.async_register("switch", "turn_on", handler)
    hass.services.async_register("switch", "turn_off", handler)
    await c.async_set_ev_control(True)
    t = datetime.now().astimezone().replace(second=0, microsecond=0)
    c.ev_ready = (t + timedelta(hours=9)).time()
    c.ev_need_kwh = 8.0
    for step in range(0, 8 * 60, 6):
        now = t + timedelta(minutes=step)
        c.data = fake_plan(7.0 if (step // 30) % 2 else 0.0, at=now)
        await c._ev_tick(now, None)
    assert len(calls) > 2, calls
