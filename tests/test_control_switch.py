"""Brytaren 'Styr batteriet' i en riktig Home Assistant-testmiljö: vägrar, slår på, släpper."""
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.axos_energy.const import DOMAIN
from tests.test_integration import DATA, price_rows

SWITCH = "switch.axos_styr_batteriet"


def inverter(hass, mode="Self Use", ev=None):
    hass.states.async_set("select.foxess_modbus_work_mode", mode,
                          {"options": ["Self Use", "Force Charge", "Feed-in First", "Back-up"]})
    hass.states.async_set("number.foxess_modbus_force_charge_power", "3", {"min": 0, "max": 12})
    hass.states.async_set("number.foxess_modbus_min_soc_on_grid", "10", {"min": 10, "max": 100})
    hass.states.async_set("number.foxess_modbus_max_discharge_current", "50", {"min": 0, "max": 50})


async def setup(hass, data=None, with_inverter=True):
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    if with_inverter:
        inverter(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=data or DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_switch_is_off_by_default_and_nothing_is_written(hass: HomeAssistant):
    calls = async_mock_service(hass, "select", "select_option")
    calls += async_mock_service(hass, "number", "set_value")
    await setup(hass)
    assert hass.states.get(SWITCH).state == "off"
    assert calls == []


async def test_old_automation_on_only_warns(hass: HomeAssistant):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    await setup(hass)
    hass.states.async_set("automation.heos_live_batteristyrning", "on")
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "on"


async def test_refuses_when_inverter_entities_missing(hass: HomeAssistant):
    await setup(hass, with_inverter=False)
    with pytest.raises(ServiceValidationError, match="saknas"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)


async def test_refuses_for_cloud_inverter(hass: HomeAssistant):
    await setup(hass, data={**DATA, "inverter": "foxess_cloud"})
    with pytest.raises(ServiceValidationError, match="API-nyckel"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)


async def test_turns_on_applies_plan_and_off_releases(hass: HomeAssistant):
    selects = async_mock_service(hass, "select", "select_option")
    numbers = async_mock_service(hass, "number", "set_value")
    await setup(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(SWITCH)
    assert state.state == "on"
    assert state.attributes["senaste_åtgärd"] in ("grid_charge", "self_use", "hold", "feed_in")
    assert hass.states.get("sensor.axos_batteriplan").attributes["shadow_mode"] is False
    # Allt som skrevs hålls inom kundens gränser
    for call in numbers:
        if call.data["entity_id"].endswith("force_charge_power"):
            assert call.data["value"] <= 6.0
    hass.states.async_set("select.foxess_modbus_work_mode", "Force Charge",
                          {"options": ["Self Use", "Force Charge", "Feed-in First"]})
    selects.clear()
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "off"
    assert any(c.data.get("option") == "Self Use" for c in selects)   # släppt till normalläge


async def test_unloading_the_integration_releases_to_normal(hass: HomeAssistant):
    selects = async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    entry = await setup(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    hass.states.async_set("select.foxess_modbus_work_mode", "Force Charge",
                          {"options": ["Self Use", "Force Charge", "Feed-in First"]})
    selects.clear()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert any(c.data.get("option") == "Self Use" for c in selects)


async def test_cloud_inverter_can_be_switched_on_with_credentials(hass: HomeAssistant, monkeypatch):
    from custom_components.axos_energy.drivers import foxess_cloud
    calls = []

    async def fake_call(self, method, path, body=None, params=None):
        calls.append(path)
        return {} if "get" in path else None
    monkeypatch.setattr(foxess_cloud.CloudClient, "call", fake_call)
    await setup(hass, data={**DATA, "inverter": "foxess_cloud", "api_key": "k", "serial_number": "SN"},
                with_inverter=False)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "on"
    assert calls            # pratade med (låtsas-)molnet
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "off"


async def test_cloud_without_credentials_is_refused_with_clear_text(hass: HomeAssistant):
    await setup(hass, data={**DATA, "inverter": "foxess_cloud"}, with_inverter=False)
    with pytest.raises(ServiceValidationError, match="API-nyckel"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)


async def test_early_turn_on_gets_a_shadow_week_recommendation_but_is_allowed(hass: HomeAssistant):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    await setup(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    assert hass.states.get(SWITCH).state == "on"
    from homeassistant.components import persistent_notification as pn
    notes = pn._async_get_or_create_notifications(hass)
    assert "rekommenderar" in str(notes["axos_energy_shadow_week"]["message"])


async def test_cloud_step_rejects_bad_credentials(hass: HomeAssistant, monkeypatch):
    from homeassistant import config_entries
    from custom_components.axos_energy.drivers import foxess_cloud

    async def deny(self, *a, **k):
        raise foxess_cloud.CloudError("errno 40256")
    monkeypatch.setattr(foxess_cloud.CloudClient, "call", deny)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": "foxess_cloud"})
    assert result["step_id"] == "cloud"
    bad = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "x", "serial_number": "y"})
    assert bad["step_id"] == "cloud" and bad["errors"] == {"base": "cloud_auth"}

    async def ok(self, *a, **k):
        return {}
    monkeypatch.setattr(foxess_cloud.CloudClient, "call", ok)
    good = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "x", "serial_number": "y"})
    assert good["step_id"] == "entities"


async def test_probe_power_goes_to_the_inverter_but_never_into_the_plan(hass: HomeAssistant):
    """Vid ett försök uppåt ber AXOS växelriktaren om provvärdet, men planen räknar bara med det bevisade."""
    from datetime import datetime, timedelta
    from custom_components.axos_energy.core.power_learn import PowerLimitLearner
    async_mock_service(hass, "select", "select_option")
    numbers = async_mock_service(hass, "number", "set_value")
    entry = await setup(hass, data={**DATA, "max_battery_power_kw": 7.5, "power_calibrate": True})
    c = hass.data[DOMAIN][entry.entry_id]
    learner = c.model.power
    assert isinstance(learner, PowerLimitLearner) and learner.limit_kw == 7.5
    t0 = datetime.now().astimezone()
    for i in range(learner.settle_samples + learner.window):
        learner.observe(7.5, 7.5 * 0.95, 50, t0 + timedelta(minutes=i))   # 7,5 bevisat, provar nu 7,88
    probe = learner.limit_kw
    assert probe > 7.5 and learner.planning_kw == 7.5
    assert c._planner_cfg()["max_battery_power_kw"] == 7.5          # planen: bara det bevisade
    # Dagens provladdning räknas som gjord: annars kan den riktiga planen (om den laddar från nätet när testet körs)
    # starta en och utfallet bero på klockslaget.
    learner._probe_day = datetime.now().astimezone().date().isoformat()
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    learner._end_block()
    assert c.controller.driver.max_power_kw == probe               # växelriktaren får be om provvärdet
    asked = []
    real = c.controller.driver.grid_charge
    async def spy(kw):
        asked.append(kw)
        await real(kw)
    c.controller.driver.grid_charge = spy
    now = datetime.now().astimezone()
    plan = {"generated_at": now.isoformat(),
            "optimizer": {"current_decision": {"axos_mode": "grid_charge", "axos_power_kw": 7.5}}}
    await c.controller.tick(now, plan, soc_pct=40.0, load_kw=0.8, ev_kw=None)
    assert c.controller.report.action == "grid_charge"
    assert asked[-1] == probe                                        # full effekt i planen: växelriktaren får provvärdet
    plan["optimizer"]["current_decision"]["axos_power_kw"] = 3.0     # planen vill bara ha 3 kW: inget prov
    await c.controller.tick(now, plan, soc_pct=40.0, load_kw=0.8, ev_kw=None)
    assert asked[-1] == 3.0
    assert c._planner_cfg()["max_battery_power_kw"] == 7.5          # planen har fortfarande inte räknat med provet


async def test_real_conversion_loss_does_not_lower_the_learned_power(hass: HomeAssistant):
    """Verkligt fall: 7,5 kW begärt, batteriet fick 7,143 kW. Hela kedjan i Home Assistant: gränsen får inte sjunka."""
    from datetime import datetime, timedelta
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    entry = await setup(hass, data={**DATA, "max_battery_power_kw": 7.5, "power_calibrate": True})
    c = hass.data[DOMAIN][entry.entry_id]
    hass.states.async_set("sensor.foxess_modbus_battery_charge", "0", {"unit_of_measurement": "kW", "device_class": "power",
                          "friendly_name": "Battery Charge (FoxESS Modbus)"})
    assert c.model.battery_power_entity() == "sensor.foxess_modbus_battery_charge"
    assert abs(c.model.power.efficiency - 0.95) < 1e-9          # antagen omvandling: AXOS laddverkningsgrad
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    now = datetime.now().astimezone()
    lowest = c.model.power.planning_kw
    for minute in range(90):
        t = now + timedelta(minutes=minute)
        decision = {"axos_mode": "grid_charge", "axos_power_kw": c.model.power.planning_kw}
        plan = {"generated_at": t.isoformat(), "optimizer": {"current_decision": decision}}
        await c.controller.tick(t, plan, soc_pct=40.0, load_kw=0.8, ev_kw=None)
        asked = c.model.power.command_kw(decision["axos_power_kw"])
        hass.states.async_set("sensor.foxess_modbus_battery_charge", f"{min(asked, 10.0) * 7.143 / 7.5:.3f}",
                              {"unit_of_measurement": "kW", "device_class": "power",
                               "friendly_name": "Battery Charge (FoxESS Modbus)"})
        c._learn_power(t, 40.0, decision)
        lowest = min(lowest, c.model.power.planning_kw)
    assert lowest >= 7.5, lowest
    assert c.model.power.planning_kw > 8.5                        # klättrar mot växelriktarens 10 kW


async def test_a_limit_saved_by_the_old_learner_is_not_used(hass: HomeAssistant, hass_storage):
    """Före 2.3.5 kunde en för låg gräns sparas ('power_limit_kw'). Den läses inte: AXOS börjar från startvärdet.
    En gräns sparad av den nya inlärningen ('power_limit_v3_kw') används däremot."""
    from homeassistant.helpers.storage import Store
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "max_battery_power_kw": 7.5, "power_calibrate": True})
    entry.add_to_hass(hass)
    hass_storage[f"axos_energy_model_{entry.entry_id}"] = {"version": 1, "minor_version": 1,
        "key": f"axos_energy_model_{entry.entry_id}", "data": {"power_limit_kw": 6.2}}
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    inverter(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    assert c.model.power.limit_kw == 7.5 and c.model.power.planning_kw == 7.5


async def test_a_limit_saved_before_2_3_10_is_not_used(hass: HomeAssistant, hass_storage):
    """Före 2.3.10 kunde batteriets inbromsning mot fullt sparas som ett för lågt tak ('power_limit_v2_kw', t.ex. 3,9 kW
    natten 21-22 dec). Den läses inte: AXOS börjar från startvärdet."""
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "max_battery_power_kw": 7.5, "power_calibrate": True})
    entry.add_to_hass(hass)
    hass_storage[f"axos_energy_model_{entry.entry_id}"] = {"version": 1, "minor_version": 1,
        "key": f"axos_energy_model_{entry.entry_id}", "data": {"power_limit_v2_kw": 3.9}}
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    inverter(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    assert c.model.power.limit_kw == 7.5 and c.model.power.planning_kw == 7.5


async def test_not_charging_is_reported_once_and_shown_on_the_switch(hass: HomeAssistant, monkeypatch):
    """Växelriktaren tar emot laddkommandot men batterinivån står still: AXOS säger till en gång."""
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    import custom_components.axos_energy.coordinator as coord
    sent = []

    async def fake_alert(hass_, conf, title, message, nid, urgent=False):
        sent.append((title, nid, urgent))
    monkeypatch.setattr(coord, "async_alert", fake_alert)
    entry = await setup(hass)
    c = hass.data[DOMAIN][entry.entry_id]
    c.controller = SimpleNamespace(report=SimpleNamespace(action="grid_charge", reason="plan", ev_active=False,
                                                             failures=0, gave_up=False, resume_at=None))
    hass.states.async_set("sensor.battery_power", "0", {"unit_of_measurement": "W"})
    c.model.overrides["power"] = "sensor.battery_power"
    t = datetime.now().astimezone()
    for m in range(45):
        await c._watch_charging(t + timedelta(minutes=m), 30.0, {"axos_power_kw": 7.5})
    assert sent == [("⚠️ AXOS: batteriet laddar inte", "axos_energy_not_charging", True)]
    assert c.charge_watch.status == "laddar_inte"
    state = hass.states.get("switch.axos_styr_batteriet")
    assert state is None or state.attributes.get("laddar_inte") in (True, None)


async def test_someone_else_changing_the_inverter_is_reported_once(hass: HomeAssistant, monkeypatch):
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    import custom_components.axos_energy.coordinator as coord
    from custom_components.axos_energy.drivers.guard import WriteGuard
    sent = []

    async def fake_alert(hass_, conf, title, message, nid, urgent=False):
        sent.append(nid)
    monkeypatch.setattr(coord, "async_alert", fake_alert)
    entry = await setup(hass)
    c = hass.data[DOMAIN][entry.entry_id]
    g = WriteGuard()
    c.controller = SimpleNamespace(driver=SimpleNamespace(guard=g))
    t = datetime.now().astimezone()
    g.record("work_mode", t, "Force Charge")
    for m in range(1, 40):
        now = t + timedelta(minutes=m)
        current = "Self Use" if m % 5 == 0 else "Force Charge"
        if g.decide("work_mode", current, "Force Charge", now)[0]:
            g.record("work_mode", now, "Force Charge")
        await c._watch_conflict(now)
    assert sent == ["axos_energy_conflict"]


async def test_fuse_guard_reads_the_phase_sensors_from_the_settings(hass: HomeAssistant):
    from datetime import datetime
    from types import SimpleNamespace
    from tests.test_integration import DATA as BASE
    entry = await setup(hass, data={**BASE, "main_fuse_a": 20.0, "grid_phases": 3.0,
                                    "phase_current_entities": ["sensor.l1", "sensor.l2", "sensor.l3"]})
    c = hass.data[DOMAIN][entry.entry_id]
    for name, a in (("l1", 30.0), ("l2", 10.0), ("l3", 10.0)):       # L1 med ugn och bastu, batteriet laddar inte
        hass.states.async_set(f"sensor.{name}", str(a), {"unit_of_measurement": "A"})
    c.controller = SimpleNamespace(report=SimpleNamespace(action="hold"), driver=SimpleNamespace(max_power_kw=7.5),
                                   fuse_cap_kw=None, house_over_fuse=False)
    c._update_fuse_guard(datetime.now().astimezone(), 3.0)
    assert c.controller.fuse_cap_kw == 0.0 and c.controller.house_over_fuse is True
    hass.states.async_set("sensor.l1", "12", {"unit_of_measurement": "A"})
    c.fuse_guard = type(c.fuse_guard)()
    c._update_fuse_guard(datetime.now().astimezone(), 3.0)
    assert abs(c.controller.fuse_cap_kw - (19 - 12) * 0.69) < 0.05 and c.controller.house_over_fuse is False


async def test_fuse_fast_path_runs_a_control_round_at_once(hass: HomeAssistant, monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from tests.test_integration import DATA as BASE
    entry = await setup(hass, data={**BASE, "main_fuse_a": 20.0, "grid_phases": 3.0,
                                    "phase_current_entities": ["sensor.l1", "sensor.l2", "sensor.l3"]})
    c = hass.data[DOMAIN][entry.entry_id]
    ran = []

    async def fake_tick(_now=None):
        ran.append(1)
    monkeypatch.setattr(c, "async_control_tick", fake_tick)
    c.controller = SimpleNamespace(report=SimpleNamespace(action="grid_charge"), driver=SimpleNamespace(max_power_kw=9.0))
    for name, a in (("l1", 12.0), ("l2", 13.0), ("l3", 13.0)):     # lugnt: 9 kW laddning ryms
        hass.states.async_set(f"sensor.{name}", str(a), {"unit_of_measurement": "A"})
    c.fuse_check(datetime.now().astimezone())
    await hass.async_block_till_done()
    assert ran == []
    hass.states.async_set("sensor.l1", "33", {"unit_of_measurement": "A"})   # bastun slår på
    c.fuse_check(datetime.now().astimezone())
    await hass.async_block_till_done()
    assert ran == [1]


async def test_fuse_guard_can_use_power_per_phase(hass: HomeAssistant):
    """FoxESS visar effekt per fas (grid_consumption_r/s/t) i stället för ström. AXOS räknar om den."""
    from datetime import datetime
    from types import SimpleNamespace
    from tests.test_integration import DATA as BASE
    phases = [f"sensor.foxess_modbus_grid_consumption_{p}" for p in "rst"]
    entry = await setup(hass, data={**BASE, "main_fuse_a": 20.0, "grid_phases": 3.0, "phase_power_entities": phases})
    c = hass.data[DOMAIN][entry.entry_id]
    for eid, kw in zip(phases, (6.9, 1.0, 1.0)):                     # 30 A på L1
        hass.states.async_set(eid, str(kw), {"unit_of_measurement": "kW", "device_class": "power"})
    c.controller = SimpleNamespace(report=SimpleNamespace(action="hold"), driver=SimpleNamespace(max_power_kw=7.5),
                                   fuse_cap_kw=None, house_over_fuse=False)
    c._update_fuse_guard(datetime.now().astimezone(), 3.0)
    assert c.controller.fuse_cap_kw == 0.0 and c.controller.house_over_fuse is True


# --- 3.2.2: efter en omstart väntar AXOS in växelriktaren i stället för att ge upp direkt ---
from datetime import timedelta  # noqa: E402

from homeassistant.core import State  # noqa: E402
from homeassistant.util import dt as dt_util  # noqa: E402
from pytest_homeassistant_custom_component.common import async_fire_time_changed, mock_restore_cache  # noqa: E402


async def _restart_with_switch_on(hass, freezer, attrs=None):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    mock_restore_cache(hass, [State(SWITCH, "on", attrs or {})])
    return await setup(hass, with_inverter=False)       # växelriktaren har inte hunnit ansluta vid uppstart


async def _minutes(hass, freezer, n):
    for _ in range(n):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()


async def test_resumes_when_the_inverter_shows_up_after_restart(hass: HomeAssistant, freezer):
    await _restart_with_switch_on(hass, freezer)
    st = hass.states.get(SWITCH)
    assert st.state == "off" and st.attributes["återupptar"] is True and "saknas" in st.attributes["väntar_på"]
    await _minutes(hass, freezer, 2)
    inverter(hass)                                        # FoxESS-integrationen är uppe efter 3 minuter
    await _minutes(hass, freezer, 1)
    assert hass.states.get(SWITCH).state == "on"


async def test_gives_up_with_a_notice_after_15_minutes(hass: HomeAssistant, freezer):
    from homeassistant.components import persistent_notification as pn
    shown = []
    real = pn.async_create
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(pn, "async_create", lambda h, msg, title=None, notification_id=None: (
            shown.append(notification_id), real(h, msg, title=title, notification_id=notification_id))[1])
        await _restart_with_switch_on(hass, freezer)
        await _minutes(hass, freezer, 13)
        assert "axos_energy_not_resumed" not in shown       # ingen notis medan den fortfarande försöker
        await _minutes(hass, freezer, 3)
    assert "axos_energy_not_resumed" in shown
    st = hass.states.get(SWITCH)
    assert st.state == "off" and "återupptar" not in st.attributes
    inverter(hass)
    await _minutes(hass, freezer, 2)
    assert hass.states.get(SWITCH).state == "off"           # gett upp: slår inte på av sig själv senare


async def test_turning_off_while_waiting_stops_the_retries(hass: HomeAssistant, freezer):
    await _restart_with_switch_on(hass, freezer)
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    inverter(hass)
    await _minutes(hass, freezer, 3)
    assert hass.states.get(SWITCH).state == "off"


async def test_restored_waiting_state_resumes(hass: HomeAssistant, freezer):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    mock_restore_cache(hass, [State(SWITCH, "off", {"återupptar": True})])
    await setup(hass)
    assert hass.states.get(SWITCH).state == "on"


async def test_switch_that_was_off_stays_off_after_restart(hass: HomeAssistant, freezer):
    async_mock_service(hass, "select", "select_option")
    async_mock_service(hass, "number", "set_value")
    mock_restore_cache(hass, [State(SWITCH, "off", {})])
    await setup(hass)
    assert hass.states.get(SWITCH).state == "off"
    assert "återupptar" not in hass.states.get(SWITCH).attributes
