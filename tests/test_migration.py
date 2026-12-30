"""Flytten från HEOS till AXOS: inställningar och allt inlärt följer med, HEOS lämnas orört, och två system kan aldrig
styra samtidigt."""
from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.axos_energy import migrate
from custom_components.axos_energy.const import DOMAIN
from tests.test_control_switch import inverter
from tests.test_integration import DATA, price_rows

HEOS_OPTIONS = {"notify_service": "notify.mobile_app_telefon", "degradation_sek_per_kwh": 0.15}
MODEL = {"capacity": {"estimates": [["2026-12-19T00:30:00+01:00", 13.98, True], ["2026-12-19T03:15:00+01:00", 16.41, True],
                                    ["2026-12-21T13:15:00+01:00", 15.54, True]]},
         "power_limit_v3_kw": 8.6, "first_seen": "2026-12-17T22:38:00+01:00"}


COMPARISON = {"v": 2, "started_at": "2026-12-17T23:11:00+01:00", "updated_at": None,
              "soc": {"self_use": 10.0, "heos": 48.0},
              "days": {"2026-12-20": {"h": 24.0, "buy_h": 30.0, "t": {"self_use": {"cost": 238.8}, "heos": {"cost": 228.6}},
                                      "hp": 0.0, "buy_hp": 0.0, "tp": {}}}}


def states(hass):
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    inverter(hass)


def heos(hass, hass_storage, controlling=False):
    """En befintlig HEOS-installation med sparade filer och "Styr batteriet"."""
    old = MockConfigEntry(domain="heos_energy", data={**DATA, "battery_capacity_kwh": 16.0, "max_battery_power_kw": 7.5},
                          options=HEOS_OPTIONS, title="HEOS")
    old.add_to_hass(hass)
    for name, data in ((f"heos_energy_model_{old.entry_id}", MODEL),
                       (f"heos_energy_comparison_{old.entry_id}", COMPARISON),
                       ("heos_energy_feedback", {"shown": True})):
        hass_storage[name] = {"version": 1, "minor_version": 1, "key": name, "data": data}
    ent = er.async_get(hass).async_get_or_create("switch", "heos_energy", f"{old.entry_id}_control", config_entry=old,
                                                 suggested_object_id="heos_styr_batteriet")
    hass.states.async_set(ent.entity_id, "on" if controlling else "off")
    return old, ent.entity_id


@pytest.fixture
def solar_file(hass):
    path = Path(hass.config.path(".storage", "heos_solar_state.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"version": 1, "observations": [{"start": "2026-12-20T12:00:00+01:00", "forecast_kw": 0.6, "actual_kw": 0.37}]}')
    new = Path(hass.config.path(".storage", "axos_solar_state.json"))
    new.unlink(missing_ok=True)
    yield path, new
    path.unlink(missing_ok=True)
    new.unlink(missing_ok=True)


async def start_flow(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_without_heos_the_guide_starts_as_usual(hass: HomeAssistant):
    result = await start_flow(hass)
    assert result["type"] == FlowResultType.FORM and result["step_id"] == "user"


async def test_the_guide_offers_to_move_everything_from_heos(hass: HomeAssistant, hass_storage, solar_file):
    states(hass)
    old, _ = heos(hass, hass_storage)
    result = await start_flow(hass)
    assert result["type"] == FlowResultType.FORM and result["step_id"] == "import_heos"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.data["battery_capacity_kwh"] == 16.0 and entry.data[migrate.MIGRATED_FROM] == old.entry_id
    assert dict(entry.options) == HEOS_OPTIONS                         # notiser och slitage följer med
    await hass.async_block_till_done()
    assert entry.data[migrate.MIGRATION_DONE] is True


async def test_everything_heos_learned_is_in_axos_after_the_move(hass: HomeAssistant, hass_storage, solar_file):
    states(hass)
    old, _ = heos(hass, hass_storage)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    entry = result["result"]
    new_model = hass_storage[f"axos_energy_model_{entry.entry_id}"]["data"]
    assert new_model["power_limit_v3_kw"] == 8.6 and len(new_model["capacity"]["estimates"]) == 3
    assert f"axos_energy_comparison_{entry.entry_id}" in hass_storage
    c = hass.data[DOMAIN][entry.entry_id]
    assert c.model.power is None or c.model.power.limit_kw == 8.6 or c.model._saved_power == 8.6
    assert c.model._saved_power == 8.6                                 # inlärd maxeffekt följde med
    assert len(c.model.capacity._estimates) == 3                       # kapacitetsmätningarna följde med
    old_path, new_path = solar_file
    assert new_path.exists() and old_path.exists()                     # solhistoriken kopierad, HEOS orörd
    assert f"heos_energy_model_{old.entry_id}" in hass_storage         # HEOS filer lämnas kvar


async def test_axos_starts_in_shadow_and_refuses_to_control_while_heos_controls(hass: HomeAssistant, hass_storage, solar_file):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    _, heos_switch = heos(hass, hass_storage, controlling=True)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    assert hass.states.get("switch.axos_styr_batteriet").state == "off"           # skuggläge
    with pytest.raises(ServiceValidationError, match="HEOS styr fortfarande"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    hass.states.async_set(heos_switch, "off")                                    # HEOS stängs av
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    assert hass.states.get("switch.axos_styr_batteriet").state == "on"


async def test_the_move_happens_once_and_never_overwrites_what_axos_learned_since(hass: HomeAssistant, hass_storage, solar_file):
    states(hass)
    old, _ = heos(hass, hass_storage)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    entry = result["result"]
    key = f"axos_energy_model_{entry.entry_id}"
    hass_storage[key]["data"] = {**hass_storage[key]["data"], "power_limit_v3_kw": 9.1}   # AXOS har lärt sig mer
    moved = await migrate.async_copy_from_heos(hass, old.entry_id, entry.entry_id)
    assert "kapacitet, verkningsgrad, maxeffekt och bilens laddningar" not in moved
    assert hass_storage[key]["data"]["power_limit_v3_kw"] == 9.1


async def test_saying_no_gives_the_normal_guide(hass: HomeAssistant, hass_storage):
    heos(hass, hass_storage)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": False})
    assert result["type"] == FlowResultType.FORM and result["step_id"] == "user"


async def test_a_broken_heos_file_does_not_stop_axos(hass: HomeAssistant, hass_storage, solar_file):
    states(hass)
    old, _ = heos(hass, hass_storage)
    hass_storage[f"heos_energy_model_{old.entry_id}"] = {"version": 1, "key": "x", "data": "trasig"}
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state is config_entries.ConfigEntryState.LOADED


async def test_a_broken_solar_history_never_stops_axos_from_starting(hass: HomeAssistant, hass_storage, solar_file):
    """Hittat under flytten: en trasig solhistorikfil fick hela integrationen att vägra starta."""
    states(hass)
    heos(hass, hass_storage)
    old_path, new_path = solar_file
    old_path.write_text("inte json alls")
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    assert result["result"].state is config_entries.ConfigEntryState.LOADED
    Path(str(new_path) + ".trasig").unlink(missing_ok=True)


async def test_the_comparison_keeps_its_history_and_heos_row_becomes_the_axos_row(hass: HomeAssistant, hass_storage, solar_file):
    states(hass)
    heos(hass, hass_storage)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    data = hass_storage[f"axos_energy_comparison_{result['result'].entry_id}"]["data"]
    assert data["soc"] == {"self_use": 10.0, "axos": 48.0}
    assert data["days"]["2026-12-20"]["t"]["axos"] == {"cost": 228.6} and "heos" not in data["days"]["2026-12-20"]["t"]
    assert data["started_at"] == "2026-12-17T23:11:00+01:00"


async def test_heos_car_buttons_being_on_do_not_block_axos(hass: HomeAssistant, hass_storage, solar_file):
    """23 dec: AXOS vägrade starta för att HEOS knapp 'visa bilknapp / styr billaddning' var på. Bara HEOS
    batteribrytare ('Styr batteriet') får hindra AXOS."""
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    old, heos_switch = heos(hass, hass_storage, controlling=False)
    registry = er.async_get(hass)
    for uid, eid in ((f"{old.entry_id}_ev_control", "switch.heos_styr_billaddning"),
                     (f"{old.entry_id}_show_ev_control", "switch.heos_visa_bilknapp_styr_billaddning")):
        registry.async_get_or_create("switch", "heos_energy", uid, config_entry=old, suggested_object_id=eid.split(".")[1])
        hass.states.async_set(eid, "on")
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.axos_styr_batteriet"}, blocking=True)
    assert hass.states.get("switch.axos_styr_batteriet").state == "on"


async def test_a_leftover_heos_that_cannot_run_does_not_block_axos(hass: HomeAssistant, hass_storage, solar_file, tmp_path, monkeypatch):
    # 30 dec 2026: HEOS var borttagen ur HACS men posten fanns kvar. Brytaren stod som otillgänglig för alltid, och
    # AXOS vägrade tyst att styra en hel förmiddag. En HEOS vars kod inte finns installerad kan aldrig styra.
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    states(hass)
    _, heos_switch = heos(hass, hass_storage, controlling=True)
    result = await start_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"flytta": True})
    await hass.async_block_till_done()
    hass.states.async_set(heos_switch, "unavailable")
    monkeypatch.setattr(hass.config, "path", lambda *parts: str(tmp_path.joinpath(*parts)))
    assert migrate.heos_is_controlling(hass) is None            # koden finns inte: kan inte styra
    (tmp_path / "custom_components" / "heos_energy").mkdir(parents=True)
    assert migrate.heos_is_controlling(hass) == heos_switch     # koden finns: kan starta, räknas som att den styr
