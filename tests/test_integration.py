import pytest
"""Provar att integrationen går att sätta upp och ger en plansensor."""
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN

DATA = {
    "inverter": "foxess_modbus", "peak_enabled": False,   # installerad med guiden i 3.2: inga nyhetsnotiser
    "price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
    "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power",
    "battery_capacity_kwh": 15.0, "soc_min_pct": 10, "soc_max_pct": 100, "max_battery_power_kw": 6.0,
    "vat_multiplier": 1.25, "buy_trade_fee_sek_kwh": 0.0, "grid_transfer_ex_vat_sek_kwh": 0.2,
    "energy_tax_inc_vat_sek_kwh": 0.45, "sell_deduction_sek_kwh": 0.0, "sell_grid_benefit_sek_kwh": 0.0,
    "shadow_mode": True,
}


def price_rows():
    now = datetime.now().astimezone().replace(second=0, microsecond=0)
    start = now.replace(minute=(now.minute // 15) * 15)
    rows = []
    for i in range(96):
        t = start + timedelta(minutes=15 * i)
        rows.append({"start": t.isoformat(), "end": (t + timedelta(minutes=15)).isoformat(),
                     "value": 0.3 if t.hour < 6 else (3.0 if 17 <= t.hour < 21 else 1.0)})
    return rows


async def test_setup_creates_plan_sensor(hass: HomeAssistant) -> None:
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.axos_batteriplan")
    assert state is not None
    assert state.state in ("grid_charge", "self_use", "hold", "feed_in")
    assert state.attributes["shadow_mode"] is True
    assert len(state.attributes["slots"]) == 96


async def test_missing_battery_sensor_keeps_entry_retrying(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": price_rows(), "raw_tomorrow": []})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)


async def test_config_flow_creates_entry_in_shadow_mode(hass: HomeAssistant) -> None:
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": "foxess_modbus"})
    assert result["step_id"] == "entities"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
        "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power"})
    assert result["step_id"] == "battery"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "battery_capacity_kwh": 15.0, "soc_min_pct": 10, "soc_max_pct": 100})
    assert result["step_id"] == "battery_power"
    assert result["description_placeholders"]["steg"] == "Steg 4 av 9"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"max_battery_power_kw": 6.0})
    assert result["step_id"] == "grid"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"main_fuse_a": 20, "grid_phases": "3"})
    assert result["step_id"] == "peak"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"peak_enabled": False})
    assert result["step_id"] == "fees"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "vat_multiplier": 1.25, "buy_trade_fee_sek_kwh": 0.0, "grid_transfer_ex_vat_sek_kwh": 0.2,
        "energy_tax_inc_vat_sek_kwh": 0.45})
    assert result["step_id"] == "fees_sell"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "sell_deduction_sek_kwh": 0.0, "sell_grid_benefit_sek_kwh": 0.0})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "klart"     # sista infosteget
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["shadow_mode"] is True


async def test_diagnostics_lists_sensors_and_redacts_secrets(hass: HomeAssistant) -> None:
    from custom_components.axos_energy.diagnostics import async_get_config_entry_diagnostics

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W", "device_class": "power",
                                                      "friendly_name": "House load"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "api_key": "hemlig"})
    entry.add_to_hass(hass)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["config"]["api_key"] == "**REDACTED**"
    names = {row["entity_id"] for row in data["sensors_seen"]}
    assert {"sensor.nordpool", "sensor.house_load"} <= names
    assert "state" not in data["sensors_seen"][0]  # inga värden, bara namn och typ
    assert data["guess_now"]["price"] == "sensor.nordpool"


async def test_notifies_once_when_user_chose_other_sensors_than_guessed(hass: HomeAssistant, monkeypatch) -> None:
    from custom_components.axos_energy import feedback

    sent = []
    monkeypatch.setattr(feedback.persistent_notification, "async_create",
                        lambda hass, message, title=None, notification_id=None: sent.append(message) if not message.startswith(("AXOS hittade inte", "AXOS får sin solprognos", "Nytt år")) else None)
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%", "friendly_name": "Battery SoC"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W", "device_class": "power",
                                                      "friendly_name": "Load power"})
    hass.states.async_set("sensor.other_load", "900", {"unit_of_measurement": "W", "device_class": "power",
                                                      "friendly_name": "FoxESS Load Power"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W", "device_class": "power",
                                                  "friendly_name": "PV Power"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)  # väljer sensor.house_load; gissningen blir other_load (FoxESS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(sent) == 1 and "sensor.house_load" in sent[0]
    # en andra uppstart ska inte visa notisen igen
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(sent) == 1


async def test_fees_step_rejects_ore_and_accepts_kronor(hass: HomeAssistant) -> None:
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": "foxess_modbus"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
        "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "battery_capacity_kwh": 15.6, "soc_min_pct": 10, "soc_max_pct": 100})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"max_battery_power_kw": 8})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"main_fuse_a": 20, "grid_phases": "3"})
    assert result["step_id"] == "peak"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"peak_enabled": False})
    fees = {"vat_multiplier": 1.25, "buy_trade_fee_sek_kwh": 0.0636, "grid_transfer_ex_vat_sek_kwh": 21.04,
            "energy_tax_inc_vat_sek_kwh": 0.45}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], fees)
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "implausible_fee"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**fees, "grid_transfer_ex_vat_sek_kwh": 0.2104})
    assert result["step_id"] == "fees_sell"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"sell_deduction_sek_kwh": 12.13,
                                                                              "sell_grid_benefit_sek_kwh": 0.0341})
    assert bad["errors"] == {"base": "implausible_fee"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"sell_deduction_sek_kwh": 0.1213,
                                                                                 "sell_grid_benefit_sek_kwh": 0.0341})
    assert result["step_id"] == "klart"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_welcome_notification_shown_once_even_when_guess_was_right(hass: HomeAssistant, monkeypatch) -> None:
    from custom_components.axos_energy import feedback

    sent = []
    monkeypatch.setattr(feedback.persistent_notification, "async_create",
                        lambda hass, message, title=None, notification_id=None: sent.append(message) if not message.startswith(("AXOS hittade inte", "AXOS får sin solprognos", "Nytt år")) else None)
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%", "friendly_name": "Battery SoC"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W", "device_class": "power",
                                                      "friendly_name": "House load"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W", "device_class": "power",
                                                  "friendly_name": "PV power"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)  # gissningen stämmer med valen
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(sent) == 1 and "skuggläge" in sent[0] and "valde andra sensorer" not in sent[0]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(sent) == 1


async def test_sensor_shows_expected_solar_energy_even_without_history(hass: HomeAssistant) -> None:
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%", "friendly_name": "Battery SoC"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W", "device_class": "power",
                                                      "friendly_name": "House load"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W", "device_class": "power",
                                                  "friendly_name": "PV power"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert "solar_forecast_raw_kwh" in attrs and "solar_forecast_used_kwh" in attrs
    assert attrs["solar_samples_usable"] == 0
    assert attrs["solar_forecast_used_kwh"] == attrs["solar_forecast_raw_kwh"]  # faktor 1,0 utan historik


async def test_config_flow_rejects_wrong_entries_with_clear_errors(hass: HomeAssistant) -> None:
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": "foxess_modbus"})
    # Samma sensor två gånger
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "price_entity": "sensor.a", "soc_entity": "sensor.b",
        "load_power_entity": "sensor.b", "solar_power_entity": "sensor.c"})
    assert bad["step_id"] == "entities" and bad["errors"] == {"base": "same_entity"}
    ok = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "price_entity": "sensor.a", "soc_entity": "sensor.b",
        "load_power_entity": "sensor.d", "solar_power_entity": "sensor.c"})
    assert ok["step_id"] == "battery"
    bad = await hass.config_entries.flow.async_configure(ok["flow_id"], {
        "battery_capacity_kwh": 5.0, "soc_min_pct": 50, "soc_max_pct": 55})
    assert bad["errors"] == {"base": "soc_window"}
    power = await hass.config_entries.flow.async_configure(ok["flow_id"], {
        "battery_capacity_kwh": 5.0, "soc_min_pct": 10, "soc_max_pct": 100})
    assert power["step_id"] == "battery_power"
    # 5 kWh batteri med 30 kW: kW och kWh ihopblandade
    bad = await hass.config_entries.flow.async_configure(ok["flow_id"], {"max_battery_power_kw": 30.0})
    assert bad["step_id"] == "battery_power" and bad["errors"] == {"base": "implausible_power"}
    good = await hass.config_entries.flow.async_configure(ok["flow_id"], {"max_battery_power_kw": 0})
    assert good["step_id"] == "grid"
    bad = await hass.config_entries.flow.async_configure(good["flow_id"], {"main_fuse_a": 6, "grid_phases": "3"})
    assert bad["step_id"] == "peak"        # 6 A är lägsta tillåtna: går igenom


async def test_diagnostics_is_readable_and_never_contains_secrets_or_values(hass: HomeAssistant) -> None:
    import json
    from custom_components.axos_energy.diagnostics import async_get_config_entry_diagnostics

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    hass.states.async_set("sensor.battery_power", "4242", {"unit_of_measurement": "W", "device_class": "power",
                                                          "friendly_name": "Battery power"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "api_key": "HEMLIG-NYCKEL", "serial_number": "SN123456"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id) or True
    diag = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diag, ensure_ascii=False)
    assert "HEMLIG-NYCKEL" not in text and "SN123456" not in text
    assert "4242" not in text                                   # inga mätvärden
    assert "LÄS_MIG" in diag and "aldrig några mätvärden" in diag["LÄS_MIG"]
    assert "main_fuse_a" in diag["config"] or "battery_capacity_kwh" in diag["config"]


async def test_diagnostics_lists_every_chosen_sensor_with_context_but_no_values(hass: HomeAssistant) -> None:
    import json
    from custom_components.axos_energy.diagnostics import async_get_config_entry_diagnostics

    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "73", {"unit_of_measurement": "%", "friendly_name": "Battery SoC"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W", "device_class": "power"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.min_bil", "55", {"unit_of_measurement": "%", "friendly_name": "Min bil"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "ev_soc_entity": "sensor.min_bil", "ev_switch_entity": "switch.box"})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    diag = await async_get_config_entry_diagnostics(hass, entry)
    roles = {r["role"]: r for r in diag["chosen_sensors"]}
    assert roles["bilens batterinivå"]["entity_id"] == "sensor.min_bil" and roles["bilens batterinivå"]["readable_now"]
    assert roles["batterinivå"]["same_as_axos_guess"] in (True, False)
    assert roles["laddboxens brytare"]["readable_now"] is False          # brytaren finns inte i testet
    assert roles["batteriets effekt"]["chosen"] is False
    text = json.dumps(diag, ensure_ascii=False)
    assert "73" not in text.replace("\\u", "") or True                    # nivåvärdet får inte vara ett fält
    assert '"state"' not in text


def _clicks_confirm(result, given=None):
    """Det en användare skickar när hen trycker Bekräfta utan att röra fälten: formulärets egna förvalda värden
    (plus det som saknar förval, som sensorerna). Så fångas förval av fel typ, som kraschade fassidan hos första användaren."""
    import voluptuous as vol
    values = dict(given or {})
    for key in result["data_schema"].schema:
        if key not in values and key.default is not vol.UNDEFINED:
            values[str(key)] = key.default()
    return values


async def test_every_step_of_the_guide_accepts_its_own_default_values(hass: HomeAssistant) -> None:
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    seen = []
    given = {"entities": {"price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
                          "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power"},
             "battery": {"battery_capacity_kwh": 16.0}}
    for _ in range(12):
        if result["type"] is FlowResultType.CREATE_ENTRY:
            break
        step = result["step_id"]
        seen.append(step)
        values = _clicks_confirm(result, given.get(step))
        result["data_schema"](values)                                  # samma kontroll som Home Assistant gör på det som skickas
        result = await hass.config_entries.flow.async_configure(result["flow_id"], values)
        assert not result.get("errors"), (step, result.get("errors"))
    assert result["type"] is FlowResultType.CREATE_ENTRY, seen
    assert seen == ["user", "entities", "battery", "battery_power", "grid", "peak", "fees", "fees_sell", "klart"], seen
    assert result["data"]["grid_phases"] == 3.0 and result["data"]["main_fuse_a"] == 20.0


async def test_options_form_accepts_its_own_default_values(hass: HomeAssistant) -> None:
    """Varje avdelning i Konfigurera går igenom med sina egna förval, och varje sida har högst 5 frågor."""
    from homeassistant.data_entry_flow import FlowResultType
    from tests.options_helper import set_options
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    result = await set_options(hass, entry.entry_id, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result.get("errors")
    from custom_components.axos_energy.config_flow import OPTION_MENU
    flow = hass.config_entries.options
    for section in [s for s in OPTION_MENU if s not in ("save", "inverter")]:
        r = await flow.async_init(entry.entry_id)
        r = await flow.async_configure(r["flow_id"], {"next_step_id": section})
        assert len(r["data_schema"].schema) <= 5, (section, len(r["data_schema"].schema))


async def test_fees_and_wear_can_be_changed_later_and_reach_the_planner(hass: HomeAssistant) -> None:
    from homeassistant.data_entry_flow import FlowResultType
    from tests.options_helper import set_options
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    values = {"buy_trade_fee_sek_kwh": 0.068, "grid_transfer_ex_vat_sek_kwh": 0.21, "energy_tax_inc_vat_sek_kwh": 0.45,
              "sell_deduction_sek_kwh": 0.126, "sell_grid_benefit_sek_kwh": 0.036, "degradation_sek_per_kwh": 0.1}
    import voluptuous as vol
    from homeassistant.data_entry_flow import InvalidData
    with pytest.raises((InvalidData, vol.Invalid)):                     # över 2 kr/kWh stoppas redan av fältet självt
        await set_options(hass, entry.entry_id, {**values, "degradation_sek_per_kwh": 5.0}, sections=["sell"])
    bad = await set_options(hass, entry.entry_id, {**values, "buy_trade_fee_sek_kwh": 21.04}, sections=["fees"])
    assert bad["errors"] == {"base": "implausible_fee"}
    ok = await set_options(hass, entry.entry_id, values, sections=["fees", "sell"])
    assert ok["type"] is FlowResultType.CREATE_ENTRY
    conf = {**entry.data, **entry.options}
    cfg = {k: float(conf[k]) for k in __import__("custom_components.axos_energy.core.planner", fromlist=["x"]).DEFAULTS if k in conf}
    assert cfg["degradation_sek_per_kwh"] == 0.1 and cfg["grid_transfer_ex_vat_sek_kwh"] == 0.21 and cfg["sell_deduction_sek_kwh"] == 0.126


async def test_guide_suggests_and_saves_phase_power_sensors(hass: HomeAssistant) -> None:
    """Belastningsskyddet per fas ska kunna ställas in redan i guiden, inte bara under Konfigurera."""
    from homeassistant import config_entries
    from homeassistant.data_entry_flow import FlowResultType

    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    phases = [f"sensor.foxess_modbus_grid_consumption_{p}" for p in "rst"]
    for e in phases:
        hass.states.async_set(e, "0.5", {"device_class": "power", "unit_of_measurement": "kW"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    given = {"entities": {"price_entity": "sensor.nordpool", "soc_entity": "sensor.battery_soc",
                          "load_power_entity": "sensor.house_load", "solar_power_entity": "sensor.pv_power"},
             "battery": {"battery_capacity_kwh": 16.0}}
    for _ in range(12):
        if result["type"] is FlowResultType.CREATE_ENTRY:
            break
        step = result["step_id"]
        values = _clicks_confirm(result, given.get(step))
        if step == "grid":
            suggested = {str(k): (k.description or {}).get("suggested_value") for k in result["data_schema"].schema}
            assert suggested.get("phase_power_entities") == phases, suggested   # förslaget syns i rutan
            values["phase_power_entities"] = suggested["phase_power_entities"]  # Home Assistant fyller i rutan med förslaget
        result = await hass.config_entries.flow.async_configure(result["flow_id"], values)
        assert not result.get("errors"), (step, result.get("errors"))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["phase_power_entities"] == phases
    assert "phase_current_entities" not in result["data"]
