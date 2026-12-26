"""3.6.1: AXOS gissar aldrig vilken växelriktare den ska styra, och Victrons egen gräns 0 W behålls."""
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.drivers.brands import make_brand_driver
from tests import brand_fakes


def _sungrow_device(hass, name):
    entry = MockConfigEntry(domain="sungrow_modbus")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("sungrow_modbus", name)}).id
    reg = er.async_get(hass)
    for domain, obj, state, attrs in (
            ("select", f"{name}_ems_mode", "self_consumption", {"options": ["self_consumption", "forced"]}),
            ("select", f"{name}_battery_forced_charge_discharge", "stop", {"options": ["stop", "charge"]}),
            ("number", f"{name}_battery_forced_charge_discharge_power", "2000", {"min": 0, "max": 8000})):
        reg.async_get_or_create(domain, "sungrow_modbus", obj, device_id=device, suggested_object_id=obj)
        hass.states.async_set(f"{domain}.{obj}", state, attrs)
    return device


def _driver(hass, key, **kw):
    return make_brand_driver(key, hass, "e", min_soc_pct=10, max_soc_pct=90, max_power_kw=8, **kw)


async def test_two_inverters_of_the_same_brand_are_never_guessed(hass):
    a = _sungrow_device(hass, "aaa")
    _sungrow_device(hass, "zzz")
    d = _driver(hass, "sungrow")
    missing = d.missing()
    assert missing and "Konfigurera → Växelriktaren" in missing[0] and d._device is None
    chosen = _driver(hass, "sungrow", device_id=a)
    assert chosen.missing() == [] and chosen.ent("ems") == "select.aaa_ems_mode"


async def test_an_entity_from_another_integration_is_never_used(hass):
    reg = er.async_get(hass)
    reg.async_get_or_create("select", "unrelated", "x", suggested_object_id="unrelated_inverter_operation_mode")
    hass.states.async_set("select.unrelated_inverter_operation_mode", "general", {"options": ["general", "eco_charge"]})
    d = _driver(hass, "goodwe")
    assert d.missing() and d._find("mode") is None


async def test_victron_own_zero_discharge_limit_is_kept_on_release(hass):
    f = brand_fakes.setup(hass, "victron")
    d = _driver(hass, "victron")
    f.set(d.ent("discharge"), 0)
    await d.release()
    assert f.num(d.ent("discharge")) == 0
