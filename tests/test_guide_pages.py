"""3.5.0: installationsguiden har högst 5 frågor per sida, visar "Steg N av M", och effektavgiften är fyra korta
sidor som kontrolleras tillsammans på sista sidan."""
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.axos_energy.const import DOMAIN
from tests.test_integration import _clicks_confirm

ENTITIES = {"price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
            "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power"}


async def walk(hass, given):
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    pages = []
    for _ in range(20):
        if result["type"] is FlowResultType.CREATE_ENTRY:
            return pages, result
        step = result["step_id"]
        pages.append((step, len(result["data_schema"].schema), (result.get("description_placeholders") or {}).get("steg")))
        values = _clicks_confirm(result, given.get(step))
        result = await hass.config_entries.flow.async_configure(result["flow_id"], values)
        assert not result.get("errors"), (step, result.get("errors"))
    raise AssertionError(pages)


async def test_every_page_has_at_most_five_questions_and_shows_the_step(hass: HomeAssistant):
    pages, result = await walk(hass, {"entities": ENTITIES, "battery": {"battery_capacity_kwh": 16.0},
                                      "peak": {"peak_enabled": True}, "peak_price": {"peak_price_kw": 81.25}})
    assert [p[0] for p in pages] == ["user", "entities", "battery", "battery_power", "grid", "peak", "peak_price",
                                     "peak_rules", "peak_more", "fees", "fees_sell", "klart"]
    assert all(n <= 5 for _, n, _ in pages), pages
    # Totalen växer när effektavgiften slås på: guiden vet inte förrän man svarat.
    assert [p[2] for p in pages[1:6]] == [f"Steg {i} av 9" for i in range(2, 7)]
    assert [p[2] for p in pages[6:]] == [f"Steg {i} av 12" for i in range(7, 13)]
    assert result["data"]["peak_enabled"] is True and result["data"]["peak_price_kw"] == 81.25
    assert result["data"]["peak_count"] == 3 and result["data"]["peak_period_min"] == 60


async def test_without_peak_fee_the_peak_pages_are_skipped(hass: HomeAssistant):
    pages, result = await walk(hass, {"entities": ENTITIES, "battery": {"battery_capacity_kwh": 16.0}})
    assert "peak_price" not in [p[0] for p in pages] and result["data"]["peak_enabled"] is False
    assert pages[-1][2] == "Steg 9 av 9"


async def test_peak_rules_are_checked_together_on_the_last_page(hass: HomeAssistant):
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    for values in ({"inverter": "foxess_modbus"}, ENTITIES, {"battery_capacity_kwh": 16.0, "soc_min_pct": 10, "soc_max_pct": 100},
                   {"max_battery_power_kw": 0}, {"main_fuse_a": 20, "grid_phases": "3"}, {"peak_enabled": True}):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], values)
    assert result["step_id"] == "peak_price"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"peak_price_kw": 0, "peak_price_low_kw": 0,
                                                                                 "peak_months": ["1"]})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _clicks_confirm(result))
    assert result["step_id"] == "peak_more"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], _clicks_confirm(result))
    assert bad["step_id"] == "peak_more" and bad["errors"] == {"base": "peak_price"}     # inget pris: sägs till


async def test_generic_and_cloud_paths_also_stay_short(hass: HomeAssistant):
    hass.states.async_set("select.mode", "Eget bruk", {"options": ["Eget bruk", "Ladda", "Spara"]})
    pages, _ = await walk(hass, {"user": {"inverter": "generic"}, "generic": {"generic_mode_entity": "select.mode"},
                                 "generic_modes": {"generic_normal_option": "Eget bruk", "generic_charge_option": "Ladda"},
                                 "entities": ENTITIES, "battery": {"battery_capacity_kwh": 16.0}})
    assert all(n <= 5 for _, n, _ in pages), pages


async def test_settings_menu_changes_nothing_until_saved_and_peak_pages_work(hass: HomeAssistant):
    from pytest_homeassistant_custom_component.common import MockConfigEntry
    from tests.test_integration import DATA
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    flow = hass.config_entries.options
    menu = await flow.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU and "save" in menu["menu_options"]
    page = await flow.async_configure(menu["flow_id"], {"next_step_id": "peak"})
    page = await flow.async_configure(page["flow_id"], {"peak_enabled": True})
    assert page["step_id"] == "peak_price"
    page = await flow.async_configure(page["flow_id"], {"peak_price_kw": 81.25, "peak_price_low_kw": 0, "peak_months": ["1", "2"]})
    page = await flow.async_configure(page["flow_id"], _clicks_confirm(page))
    page = await flow.async_configure(page["flow_id"], _clicks_confirm(page))
    assert page["type"] is FlowResultType.MENU and "1 värden" not in page["description_placeholders"]["changed"]
    assert "ändrade" in page["description_placeholders"]["changed"]
    assert not entry.options                                            # inget sparat än
    done = await flow.async_configure(page["flow_id"], {"next_step_id": "save"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["peak_enabled"] is True and entry.options["peak_price_kw"] == 81.25
    assert entry.options["peak_months"] == ["1", "2"]
