"""3.2.3: rättningar efter det andra stresstestet (avstängning under avbrott, laddbox, effektavgiftens tidszon)."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.core.peak import PeakRules, PeakTracker, plan_input
from tests.test_control_switch import SWITCH, inverter, setup

MODES = {"options": ["Self Use", "Force Charge", "Feed-in First", "Back-up"]}


async def test_turning_off_during_an_outage_keeps_trying_until_released(hass: HomeAssistant, freezer):
    selects = async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    entry = await setup(hass)
    coord = hass.data[DOMAIN][entry.entry_id]
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    hass.states.async_set("select.foxess_modbus_work_mode", "unavailable")      # Modbus nere
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "off"
    assert coord._release_retry is not None                                       # inte bortglömd
    hass.states.async_set("select.foxess_modbus_work_mode", "Force Charge", MODES)  # tillbaka, står i laddning
    selects.clear()
    await coord.async_control_tick()
    assert any(c.data.get("option") == "Self Use" for c in selects)
    assert coord._release_retry is not None                                       # 3.4.1: väntar på bekräftelse
    hass.states.async_set("select.foxess_modbus_work_mode", "Self Use", MODES)   # växelriktaren genomförde det
    freezer.tick(timedelta(seconds=50))
    await coord.async_control_tick()
    assert coord._release_retry is None


async def test_turning_ev_control_off_while_the_charger_is_gone_retries(hass: HomeAssistant):
    calls = async_mock_service(hass, "switch", "turn_on")
    entry = await setup(hass)
    coord = hass.data[DOMAIN][entry.entry_id]

    class Charger:
        we_turned_off = True
        tries = 0

        async def release(self):
            self.tries += 1
            if hass.states.get("switch.box").state == "on":
                self.we_turned_off = False

    charger = Charger()
    hass.states.async_set("switch.box", "unavailable")
    coord.ev_charger = charger
    await coord.async_set_ev_control(False)
    assert coord._ev_release_retry is charger
    await coord.async_control_tick()
    assert coord._ev_release_retry is charger and charger.tries == 2
    hass.states.async_set("switch.box", "on")
    await coord.async_control_tick()
    assert coord._ev_release_retry is None
    del calls


def test_plan_and_measurement_use_the_same_local_hour():
    """Datorn går i UTC, Home Assistant i svensk tid: perioden måste bli samma i mätningen och planen."""
    rules = PeakRules(enabled=True, price_high_kw=100, start_h=7, end_h=19, weekdays_only=True)
    tr = PeakTracker(rules)
    utc_now = datetime(2027, 1, 4, 6, 30, tzinfo=timezone.utc)                    # 07:30 svensk tid, måndag
    zone = ZoneInfo("Europe/Stockholm")
    local = utc_now.astimezone(zone)
    tr.record(local, 5.0)
    tr.record(local + timedelta(minutes=1), 5.0)
    assert rules.weight(local) == 1.0                                              # 07:30 räknas
    assert rules.weight(utc_now) == 0.0                                            # 06:30 hade inte räknats
    starts = [datetime(2027, 1, 4, 6, 30, tzinfo=timezone.utc) + timedelta(minutes=15 * i) for i in range(4)]
    inp = plan_input(rules, tr, starts, local, zone)
    assert inp["energy_so_far"]                                                    # samma period hittas


def test_month_change_does_not_carry_energy_over():
    tr = PeakTracker(PeakRules(enabled=True, price_high_kw=100))
    last = datetime(2027, 1, 31, 23, 59, tzinfo=ZoneInfo("Europe/Stockholm"))
    tr.record(last, 10.0)
    tr.record(last + timedelta(minutes=1), 0.0)
    assert tr.month == "2027-02" and tr.energy_kwh == 0.0


def test_elapsed_part_of_the_first_quarter_is_not_counted_twice():
    rules = PeakRules(enabled=True, price_high_kw=100, target_kw=4)
    tr = PeakTracker(rules)
    t0 = datetime(2027, 1, 4, 12, 0, tzinfo=ZoneInfo("Europe/Stockholm"))
    for i in range(8):
        tr.record(t0 + timedelta(minutes=i), 3.0)
    now = t0 + timedelta(minutes=7)
    starts = [t0 + timedelta(minutes=15 * i) for i in range(4)]
    inp = plan_input(rules, tr, starts, now)
    model_kw = (inp["energy_so_far"][inp["periods"][0]] + 4 * 3 * 0.25) / rules.period_h
    assert abs(model_kw - 3.0) < 0.01
