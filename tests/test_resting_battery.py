"""2 jan 2027: AXOS höll batteriet på 94 %. FoxESS Modbus skickade inte om den oförändrade nivån, och efter en och en
halv timme slutade AXOS planera ("batterinivån har inte uppdaterats på länge") och släppte styrningen, ungefär
varannan timme. En batterinivå som står still är inte stannad så länge samma integration rapporterar andra värden."""
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy import data


def _set_at(hass, entity_id, state, when):
    hass.states.async_set(entity_id, state, {"unit_of_measurement": "%"}, timestamp=when.timestamp())


async def test_a_held_battery_level_is_not_stale_while_the_inverter_reports(hass: HomeAssistant):
    entry = MockConfigEntry(domain="foxess_modbus")
    entry.add_to_hass(hass)
    reg = er.async_get(hass)
    soc = reg.async_get_or_create("sensor", "foxess_modbus", "soc", config_entry=entry).entity_id
    volt = reg.async_get_or_create("sensor", "foxess_modbus", "grid_v", config_entry=entry).entity_id
    now = dt_util.utcnow()
    _set_at(hass, soc, "94", now - timedelta(hours=2))               # står still sedan två timmar
    _set_at(hass, volt, "231", now - timedelta(seconds=30))          # integrationen lever
    assert data._stale(hass, soc) is True                            # sensorn för sig ser gammal ut
    assert data._stale(hass, soc, siblings=True) is False            # men integrationen rapporterar: inte stannad
    hass.states.async_remove(volt)
    _set_at(hass, volt, "232", now - timedelta(hours=2))             # nu har allt tystnat
    assert data._stale(hass, soc, siblings=True) is True
