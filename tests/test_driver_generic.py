"""Den generella drivrutinen: valfri växelriktare via entiteter, i alla varianter vi kan komma på."""
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.drivers.foxess_modbus import DriverError
from custom_components.axos_energy.drivers.generic_entities import GenericConfig, GenericEntitiesDriver
from custom_components.axos_energy.drivers.guard import WriteGuard
from custom_components.axos_energy.validate import check_generic

MODE = "select.mitt_arbetslage"
POWER = "number.min_laddeffekt"
MINSOC = "number.min_lagsta_niva"
OPTIONS = ["Eget bruk", "Tvinga laddning", "Spara", "Sälj"]


def make(hass, **kw):
    cfg = GenericConfig(mode_entity=MODE, normal_option="Eget bruk", charge_option="Tvinga laddning", **kw)
    return GenericEntitiesDriver(hass, "t", cfg, min_soc_pct=10, max_soc_pct=100, max_power_kw=6.0,
                                 guard=WriteGuard(min_interval_s=0))


def setup_states(hass, unit="W", mode="Eget bruk"):
    hass.states.async_set(MODE, mode, {"options": OPTIONS})
    hass.states.async_set(POWER, "0", {"unit_of_measurement": unit, "min": 0, "max": 10000 if unit == "W" else 10})
    hass.states.async_set(MINSOC, "10", {"unit_of_measurement": "%", "min": 0, "max": 100})


async def test_grid_charge_sets_power_in_watts_then_mode(hass: HomeAssistant):
    setup_states(hass, "W")
    modes = async_mock_service(hass, "select", "select_option")
    nums = async_mock_service(hass, "number", "set_value")
    await make(hass, power_entity=POWER).grid_charge(4.0)
    assert nums[0].data["value"] == 4000.0                     # kW blev W
    assert modes[0].data["option"] == "Tvinga laddning"


async def test_grid_charge_in_kw_and_clamped_to_driver_limit(hass: HomeAssistant):
    setup_states(hass, "kW")
    nums = async_mock_service(hass, "number", "set_value")
    async_mock_service(hass, "select", "select_option")
    await make(hass, power_entity=POWER).grid_charge(99.0)
    assert nums[0].data["value"] == 6.0                        # aldrig över drivrutinens gräns


async def test_wrong_unit_refuses_rather_than_guessing(hass: HomeAssistant):
    setup_states(hass, "A")
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    with pytest.raises(DriverError):
        await make(hass, power_entity=POWER).grid_charge(3.0)


async def test_no_power_entity_just_switches_mode(hass: HomeAssistant):
    setup_states(hass)
    modes = async_mock_service(hass, "select", "select_option")
    nums = async_mock_service(hass, "number", "set_value")
    await make(hass).grid_charge(3.0)
    assert [m.data["option"] for m in modes] == ["Tvinga laddning"] and nums == []


async def test_hold_uses_hold_option_else_normal_with_min_soc_else_normal(hass: HomeAssistant):
    setup_states(hass)
    modes = async_mock_service(hass, "select", "select_option")
    nums = async_mock_service(hass, "number", "set_value")
    await make(hass, hold_option="Spara").hold(60)
    assert modes[-1].data["option"] == "Spara"
    hass.states.async_set(MODE, "Spara", {"options": OPTIONS})     # som om växelriktaren hade bytt läge
    await make(hass, min_soc_entity=MINSOC).hold(60)
    assert modes[-1].data["option"] == "Eget bruk" and nums[-1].data["value"] == 60
    modes.clear(); nums.clear()
    hass.states.async_set(MODE, "Spara", {"options": OPTIONS})
    await make(hass).hold(60)                                   # varken håll-läge eller nivå: normalläge, inget annat
    assert [m.data["option"] for m in modes] == ["Eget bruk"] and nums == []


async def test_feed_in_falls_back_to_hold(hass: HomeAssistant):
    setup_states(hass)
    modes = async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    await make(hass, feed_in_option="Sälj", min_soc_entity=MINSOC).feed_in(55)
    assert modes[-1].data["option"] == "Sälj"
    await make(hass, hold_option="Spara").feed_in(55)
    assert modes[-1].data["option"] == "Spara"


async def test_normal_restores_mode_and_floor(hass: HomeAssistant):
    setup_states(hass, mode="Tvinga laddning")
    modes = async_mock_service(hass, "select", "select_option")
    nums = async_mock_service(hass, "number", "set_value")
    hass.states.async_set(MINSOC, "60", {"unit_of_measurement": "%", "min": 0, "max": 100})
    await make(hass, min_soc_entity=MINSOC).normal()
    assert modes[-1].data["option"] == "Eget bruk" and nums[-1].data["value"] == 10


async def test_missing_option_or_unavailable_entity_raises_cleanly(hass: HomeAssistant):
    hass.states.async_set(MODE, "Eget bruk", {"options": ["Eget bruk"]})          # laddalternativet finns inte
    async_mock_service(hass, "select", "select_option")
    with pytest.raises(DriverError):
        await make(hass).grid_charge(3.0)
    hass.states.async_set(MODE, "unavailable", {})
    with pytest.raises(DriverError):
        await make(hass).normal()


async def test_limit_discharge_release_is_noop_but_request_is_refused(hass: HomeAssistant):
    d = make(hass)
    await d.limit_discharge(None)
    with pytest.raises(NotImplementedError):
        await d.limit_discharge(10)


def test_check_generic_rules(hass):
    ok = {"generic_normal_option": "a", "generic_charge_option": "b"}
    assert check_generic(ok) is None
    assert check_generic({**ok, "generic_charge_option": "a"}) == "generic_same_option"
    assert check_generic({**ok, "generic_hold_option": "b"}) == "generic_same_option"     # håll == ladda: förbjudet
    assert check_generic({"generic_normal_option": "a"}) == "generic_same_option"


async def test_config_flow_generic_path(hass: HomeAssistant):
    setup_states(hass)
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": "generic"})
    assert result["step_id"] == "generic"
    hass.states.async_set("select.tom", "x", {})
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"generic_mode_entity": "select.tom"})
    assert bad["errors"] == {"base": "generic_no_options"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"generic_mode_entity": MODE})
    assert result["step_id"] == "generic_modes"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "generic_normal_option": "Eget bruk", "generic_charge_option": "Eget bruk"})
    assert bad["errors"] == {"base": "generic_same_option"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "generic_normal_option": "Eget bruk", "generic_charge_option": "Tvinga laddning", "generic_hold_option": "Spara"})
    assert result["step_id"] == "generic_limits"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"generic_power_entity": MINSOC})
    assert bad["errors"] == {"base": "generic_power_unit"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"generic_power_entity": POWER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "entities"


from custom_components.axos_energy.coordinator import AxosCoordinator  # noqa: E402
from homeassistant.exceptions import ServiceValidationError  # noqa: E402
from tests.test_control_switch import setup as full_setup  # noqa: E402
from tests.test_integration import DATA  # noqa: E402

GENERIC = {**DATA, "inverter": "generic", "generic_mode_entity": MODE, "generic_normal_option": "Eget bruk",
           "generic_charge_option": "Tvinga laddning", "generic_hold_option": "Spara", "generic_power_entity": POWER}


async def test_control_switch_refuses_when_generic_entity_missing_then_works(hass: HomeAssistant):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    await full_setup(hass, data=GENERIC, with_inverter=False)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    setup_states(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    assert hass.states.get("switch.axos_styr_batteriet").state == "on"
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    assert hass.states.get("switch.axos_styr_batteriet").state == "off"
