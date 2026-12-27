import pytest
from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.axos_energy.drivers.foxess_modbus import (
    DriverError, FoxessModbusDriver)
from custom_components.axos_energy.drivers.guard import WriteGuard

E = {
    "mode": "select.foxess_modbus_work_mode",
    "power": "number.foxess_modbus_force_charge_power",
    "soc": "number.foxess_modbus_min_soc_on_grid",
    "amps": "number.foxess_modbus_max_discharge_current",
}


@pytest.fixture
def calls(hass: HomeAssistant):
    log: list[tuple[str, object]] = []
    hass.states.async_set(E["mode"], "Self Use", {"options": ["Self Use", "Force Charge", "Feed-in First"]})
    hass.states.async_set(E["power"], "0", {"min": 0, "max": 10})
    hass.states.async_set(E["soc"], "10", {"min": 10, "max": 100})
    hass.states.async_set(E["amps"], "50", {"min": 0, "max": 50})

    async def select(call: ServiceCall):
        log.append((call.data["entity_id"], call.data["option"]))
        hass.states.async_set(call.data["entity_id"], call.data["option"],
                              hass.states.get(call.data["entity_id"]).attributes)

    async def number(call: ServiceCall):
        log.append((call.data["entity_id"], call.data["value"]))
        hass.states.async_set(call.data["entity_id"], str(call.data["value"]),
                              hass.states.get(call.data["entity_id"]).attributes)

    hass.services.async_register("select", "select_option", select)
    hass.services.async_register("number", "set_value", number)
    return log


def make(hass):
    return FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8.0,
                              guard=WriteGuard(min_interval_s=0))


async def test_grid_charge_sets_power_then_mode(hass, calls):
    await make(hass).grid_charge(6.0)
    assert calls == [(E["power"], 6.0), (E["mode"], "Force Charge")]


async def test_grid_charge_is_clamped_to_driver_max(hass, calls):
    await make(hass).grid_charge(99)
    assert calls[0] == (E["power"], 8.0)


async def test_same_command_twice_writes_once(hass, calls):
    d = make(hass)
    await d.grid_charge(6.0)
    await d.grid_charge(6.0)
    assert len(calls) == 2  # bara första varvet


async def test_limits_come_from_settings_not_from_code(hass, calls):
    d = FoxessModbusDriver(hass, "t", min_soc_pct=20, max_soc_pct=100, max_power_kw=6.3,
                           guard=WriteGuard(min_interval_s=0))
    await d.grid_charge(9.0)
    assert (E["power"], 6.3) in calls       # kundens/inlärda maxeffekt, inte 8
    await d.hold(5)
    assert (E["soc"], 20.0) in calls        # kundens golv, inte 10
    await d.hold(100)
    assert (E["soc"], 100.0) in calls       # kundens tak, inte 90


async def test_hold_uses_self_use_and_never_sets_the_floor_below_the_level(hass, calls):
    d = make(hass)
    await d.hold(95)
    assert (E["soc"], 95.0) in calls          # över maxnivån: golvet följer nivån, batteriet släpper inget
    await d.hold(3)
    assert (E["soc"], 10.0) in calls  # aldrig under golvet


async def test_normal_returns_to_self_use_and_min_soc(hass, calls):
    d = make(hass)
    await d.grid_charge(5.0)
    calls.clear()
    await d.normal()
    assert (E["mode"], "Self Use") in calls


async def test_normal_after_hold_only_resets_min_soc(hass, calls):
    d = make(hass)
    await d.hold(60)          # läget är redan Self Use
    calls.clear()
    await d.normal()
    assert calls == [(E["soc"], 10.0)]  # ingen onödig skrivning av läget


async def test_limit_discharge_restores_the_exact_original_value(hass, calls):
    hass.states.async_set(E["amps"], "37.5", {"min": 0, "max": 50})
    d = make(hass)
    await d.limit_discharge(8.0)
    assert calls[-1] == (E["amps"], 8.0)
    await d.limit_discharge(None)
    assert calls[-1] == (E["amps"], 37.5)  # exakt originalet, inte 26 eller 50


async def test_limit_none_without_prior_limit_does_nothing(hass, calls):
    await make(hass).limit_discharge(None)
    assert calls == []


async def test_original_survives_a_restart(hass, calls):
    d1 = make(hass)
    await d1.limit_discharge(8.0)           # sparar originalet 50
    d2 = make(hass)                          # "omstart": ny instans
    await d2.limit_discharge(None)
    assert calls[-1] == (E["amps"], 50.0)


async def test_unavailable_entity_raises_instead_of_guessing(hass, calls):
    hass.states.async_set(E["mode"], "unavailable")
    with pytest.raises(DriverError):
        await make(hass).normal()
    assert calls == []


async def test_unknown_work_mode_option_is_refused(hass, calls):
    hass.states.async_set(E["mode"], "Self Use", {"options": ["Self Use"]})
    with pytest.raises(DriverError):
        await make(hass).grid_charge(3.0)


async def test_release_goes_through_right_after_a_write(hass, calls):
    """Stänger man av styrningen inom en minut efter att AXOS skrev Force Charge ska växelriktaren ändå släppas."""
    d = FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=8.0, guard=WriteGuard(min_interval_s=60))
    await d.grid_charge(6.0)
    calls.clear()
    await d.normal()                                      # att lämna Force Charge går alltid igenom (stresstest 3.2.1)
    assert (E["mode"], "Self Use") in calls
    calls.clear()
    await d.release()                                     # släpp: går alltid igenom (här redan rätt läge)
    assert all(c[0] != E["mode"] or c[1] == "Self Use" for c in calls)


async def test_a_superseded_floor_does_not_block_the_release_confirmation(hass, calls):
    """3.6.6: ett golv från ett hålläge som växelriktaren aldrig visade, följt av ett släpp till lägsta nivån som redan
    står där, får inte hänga kvar som obekräftat (förut berodde det på klockslaget om släppet räknades som klart)."""
    d = make(hass)
    hass.services.async_remove("number", "set_value")

    async def ignored(call: ServiceCall):
        calls.append((call.data["entity_id"], call.data["value"]))     # växelriktaren tar inte emot golvet
    hass.services.async_register("number", "set_value", ignored)
    await d.hold(50)
    assert E["soc"] in d._expect
    await d.release()                                                  # golvet står redan på 10: inget att skriva
    assert E["soc"] not in d._expect


async def test_an_echo_of_the_same_write_is_never_taken_as_confirmation(hass, calls):
    d = make(hass)
    await d.grid_charge(4.0)
    hass.states.async_set(E["mode"], "Force Charge", hass.states.get(E["mode"]).attributes)
    await d.release()                                                  # Self Use skrivs: väntar på bekräftelse
    assert E["mode"] in d._expect
    await d.release()                                                  # samma värde igen: inget eko räknas som klart
    assert E["mode"] in d._expect or hass.states.get(E["mode"]).state == "Self Use"
