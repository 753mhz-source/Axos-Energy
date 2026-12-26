"""3.3.0: AXOS kontrollerar att växelriktaren faktiskt genomförde kommandot, och molnet läses tillbaka."""
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.axos_energy.drivers.foxess_modbus import FoxessModbusDriver

MODE = "select.foxess_modbus_work_mode"
OPTS = {"options": ["Self Use", "Force Charge", "Feed-in First", "Back-up"]}


def states(hass):
    hass.states.async_set(MODE, "Force Charge", OPTS)
    hass.states.async_set("number.foxess_modbus_force_charge_power", "3", {"min": 0, "max": 12})
    hass.states.async_set("number.foxess_modbus_min_soc_on_grid", "10", {"min": 10, "max": 100})
    hass.states.async_set("number.foxess_modbus_max_discharge_current", "50", {"min": 0, "max": 50})


async def test_a_write_that_never_sticks_is_reported_after_the_inverter_has_been_read(hass: HomeAssistant, freezer):
    async_mock_service(hass, "select", "select_option")          # tar emot, men växelriktaren ändras inte
    async_mock_service(hass, "number", "set_value")
    states(hass)
    d = FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8)
    await d.normal()
    assert d.unconfirmed() is None                                # för tidigt att säga något (värdet visas skrivet)
    freezer.tick(timedelta(seconds=50))
    problem = d.unconfirmed()
    assert problem and "Force Charge" in problem and "Self Use" in problem


async def test_a_write_that_sticks_is_confirmed_and_forgotten(hass: HomeAssistant, freezer):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    d = FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8)
    await d.normal()
    hass.states.async_set(MODE, "Self Use", OPTS)                 # växelriktaren genomförde det
    hass.states.async_set("number.foxess_modbus_min_soc_on_grid", "10", {"min": 10, "max": 100})
    freezer.tick(timedelta(seconds=50))
    assert d.unconfirmed() is None and d._expect == {}
    hass.states.async_set(MODE, "Back-up", OPTS)                  # någon annan ändrar senare: konfliktvakten tar det
    freezer.tick(timedelta(seconds=50))
    assert d.unconfirmed() is None


async def test_retrying_the_same_value_keeps_the_first_time(hass: HomeAssistant, freezer):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    d = FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8)
    await d.normal()
    first = d._expect[MODE][1]
    freezer.tick(timedelta(seconds=61))
    await d.normal()                                              # samma värde igen
    assert d._expect[MODE][1] == first


async def test_controller_gives_up_and_releases_when_the_stop_never_sticks(hass: HomeAssistant, freezer):
    from custom_components.axos_energy.controller import AxosController
    from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
    calls = async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    d = FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8)
    c = AxosController(d, EvProtector(EvConfig()), soc_min_pct=10, soc_max_pct=90)
    actions = []
    for m in range(5):
        now = dt_util.now()
        plan = {"generated_at": now.isoformat(), "optimizer": {"current_decision": {
            "start": now.replace(second=0, microsecond=0).isoformat(), "axos_mode": "self_use", "axos_power_kw": 0}}}
        r = await c.tick(now, plan, soc_pct=50, load_kw=1.0, ev_kw=None)
        actions.append((r.action, r.failures, r.gave_up))
        freezer.tick(timedelta(minutes=1))
    assert actions[0][0] == "self_use"
    assert [a[0] for a in actions[1:4]] == ["fel", "fel", "fel"] and actions[3][2]
    assert len(calls) <= 6                                        # försöker, men hamrar inte på växelriktaren
