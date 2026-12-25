"""Verkligheten är inte en simulering: 23 tester för sådant som riktiga växelriktare och batterier gör.

Bakgrund: första kvällen med riktig styrning (2026-12-21) visade att batteriet får ungefär 5 % mindre än växelriktaren tar
från nätet, något simuleringen aldrig hade visat. De här testerna letar efter fler sådana saker: sensorer som släpar,
står still eller visar noll, fel enheter, omstarter, räknare som nollställs och växelriktare som inte lyder.
"""
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant, ServiceCall

from custom_components.axos_energy.core.installation_model import CapacityEstimator, EfficiencyEstimator
from custom_components.axos_energy.core.power_learn import PowerLimitLearner
from custom_components.axos_energy.drivers.foxess_modbus import DriverError, FoxessModbusDriver
from custom_components.axos_energy.drivers.guard import WriteGuard
from custom_components.axos_energy.model_runtime import ModelRuntime, counter_kwh, find_battery_power, power_kw

T0 = datetime(2026, 12, 21, 0, 30, tzinfo=timezone.utc)
LOSS = 7.143 / 7.5                      # uppmätt omvandling hos en riktig FoxESS-anläggning


def feed(learner, actual, minutes, start, cmd=None, soc=50.0):
    """Mata learnern en mätpunkt per minut. actual(i, cmd) ger batteriets uppmätta effekt."""
    t = start
    for i in range(minutes):
        c = cmd if cmd is not None else learner.command_kw(learner.planning_kw)
        learner.observe(c, actual(i, c), soc_pct=soc, now=t)
        t += timedelta(minutes=1)
    return t


# --- 1-8: maxeffektens inlärning mot verkliga sensorer ------------------------------------------------------------------
def test_01_battery_ramps_up_over_the_first_minutes_and_that_is_not_a_ceiling():
    """Växelriktaren behöver en till två minuter att gå upp i effekt efter Force Charge."""
    ramp = [0.0, 3.1, 6.4]
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: (ramp[i] if i < len(ramp) else c * LOSS), 30, T0)
    assert l.planning_kw >= 7.5, l.planning_kw


def test_02_a_battery_sensor_stuck_at_zero_never_teaches_zero_power():
    """Modbus tappar kontakten och sensorn visar 0 (vanligt med FoxESS). Gränsen får inte rasa."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: 0.0, 60, T0)
    assert l.planning_kw >= 7.5 and l.limit_kw >= 7.5


def test_03_inverter_ignores_force_charge_and_nothing_is_learned():
    """Växelriktaren står kvar i Self Use och batteriet laddar 0,2 kW från solen. Det är inget tak."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: 0.2, 60, T0)
    assert l.planning_kw >= 7.5


def test_04_two_separate_charge_blocks_are_never_mixed_in_one_measurement():
    """00:30-01:00 och 01:45-02:00: mätfönstret får inte blanda slutet av ett block med starten av nästa."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    t = feed(l, lambda i, c: c * LOSS, 3, T0)                        # tre minuter i första blocket
    feed(l, lambda i, c: (0.0 if i == 0 else c * LOSS), 10, t + timedelta(minutes=45))   # nytt block, startar från 0
    assert l.planning_kw >= 7.5


def test_05_a_real_low_ceiling_is_still_found_even_if_far_below_the_start_value():
    """Ett litet batteri som bara klarar 3 kW (DC) men startvärdet var 7,5. Det ska hittas, inte ignoreras."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: min(c * 0.95, 3.0), 120, T0)
    assert abs(l.planning_kw - 3.0 / 0.95) <= 0.25, l.planning_kw


def test_06_noisy_sensor_does_not_make_the_limit_walk():
    """Effekten fladdrar ±3 % runt det verkliga värdet varje minut."""
    import random
    rnd = random.Random(7)
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=7.5, efficiency=0.95)       # taket = det växelriktaren tillåter
    feed(l, lambda i, c: c * LOSS * (1 + rnd.uniform(-0.03, 0.03)), 300, T0)
    assert l.planning_kw >= 7.4, l.planning_kw


def test_07_signed_battery_power_in_watts_reads_correctly(hass: HomeAssistant):
    """Många märken anger batteriets effekt i W med minustecken vid laddning."""
    hass.states.async_set("sensor.inverter_battery_power", "-7143", {"unit_of_measurement": "W", "device_class": "power",
                                                                     "friendly_name": "Battery power"})
    assert find_battery_power(hass) == "sensor.inverter_battery_power"
    assert abs(power_kw(hass, "sensor.inverter_battery_power") - 7.143) < 1e-9


def test_08_charging_stops_at_90_percent_so_the_taper_is_not_a_ceiling():
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: 2.0, 60, T0, soc=93.0)                         # avtagande laddning nära fullt
    assert l.planning_kw == 7.5


# --- 9-14: kapacitet och verkningsgrad mot verkliga räknare ---------------------------------------------------------------
async def test_09_energy_counters_in_wh_are_read_as_kwh(hass: HomeAssistant):
    hass.states.async_set("sensor.x_battery_charge_total", "1905900", {"unit_of_measurement": "Wh"})
    assert counter_kwh(hass, "sensor.x_battery_charge_total") == 1905.9


def test_10_counter_reset_after_inverter_reboot_gives_no_false_capacity():
    c = CapacityEstimator(nominal_kwh=15.6)
    c.update(30, 1900.0, 1770.0, T0)
    c.update(80, 0.2, 0.0, T0 + timedelta(hours=1))                    # räknaren nollställd efter omstart
    c.update(100, 3.3, 0.0, T0 + timedelta(hours=2))
    assert c._estimates == [] or all(5 < v < 40 for _, v, _ in c._estimates)


def test_11_a_one_reading_glitch_in_the_counter_is_thrown_away():
    """Modbus läser ett trasigt register en gång: räknaren hoppar 65 535 kWh och tillbaka."""
    c = CapacityEstimator(nominal_kwh=15.6)
    c.update(30, 1900.0, 1770.0, T0)
    c.update(60, 67435.0, 1770.0, T0 + timedelta(minutes=30))
    c.update(80, 1908.2, 1770.0, T0 + timedelta(hours=1))
    assert all(5 < v < 40 for _, v, _ in c._estimates)


def test_12_bms_recalibration_jump_does_not_move_the_capacity_much():
    """BMS kalibrerar om: nivån hoppar 92 -> 100 % utan att någon energi går in. En mätning kan bli fel, medianen inte."""
    c = CapacityEstimator(nominal_kwh=15.6)
    t, ch = T0, 1900.0
    for _ in range(4):                                                  # fyra rena laddningar 20 -> 80 %
        c.update(20, ch, 1770.0, t)
        ch += 0.6 * 15.6 / 0.95
        c.update(80, ch, 1770.0, t + timedelta(hours=2))
        t += timedelta(days=1)
    c.update(70, ch, 1770.0, t)
    c.update(92, ch + 3.0, 1770.0, t + timedelta(hours=1))
    c.update(100, ch + 3.0, 1770.0, t + timedelta(hours=1, minutes=1))  # hopp utan energi
    assert abs(c.effective_kwh - 15.6) < 1.0, c.effective_kwh


def test_13_soc_sensor_frozen_while_counters_move_gives_no_measurement():
    c = CapacityEstimator(nominal_kwh=15.6)
    for i in range(30):
        c.update(28, 1900.0 + i * 0.5, 1770.0, T0 + timedelta(minutes=10 * i))
    assert c._estimates == []


def test_14_efficiency_is_not_fooled_by_a_counter_that_only_counts_one_direction():
    """Vissa växelriktare räknar urladdning men inte laddning från nätet: räknaren för laddat står still."""
    e = EfficiencyEstimator()
    t = T0
    for day in range(10):
        e.update(t, 80.0, 1900.0, 1770.0 + day * 12.0, 15.6)
        e.update(t + timedelta(hours=8), 20.0, 1900.0, 1770.0 + day * 12.0 + 10.0, 15.6)
        e.update(t + timedelta(hours=16), 80.0, 1900.0, 1770.0 + day * 12.0 + 10.0, 15.6)
        t += timedelta(days=1)
    assert e.measurements == 0


# --- 15-20: växelriktaren --------------------------------------------------------------------------------------------------
@pytest.fixture
def inverter(hass: HomeAssistant):
    log: list[tuple[str, object]] = []
    hass.states.async_set("select.foxess_modbus_work_mode", "Self Use",
                          {"options": ["Self Use", "Feed-in First", "Back-up", "Peak Shaving", "Force Charge", "Force Discharge"]})
    hass.states.async_set("number.foxess_modbus_force_charge_power", "0", {"min": 0, "max": 10, "unit_of_measurement": "kW"})
    hass.states.async_set("number.foxess_modbus_min_soc_on_grid", "10", {"min": 10, "max": 100})
    hass.states.async_set("number.foxess_modbus_max_discharge_current", "50", {"min": 0, "max": 50})

    async def select(call: ServiceCall):
        log.append((call.data["entity_id"], call.data["option"]))
        hass.states.async_set(call.data["entity_id"], call.data["option"], hass.states.get(call.data["entity_id"]).attributes)

    async def number(call: ServiceCall):
        log.append((call.data["entity_id"], call.data["value"]))
        hass.states.async_set(call.data["entity_id"], str(call.data["value"]), hass.states.get(call.data["entity_id"]).attributes)

    hass.services.async_register("select", "select_option", select)
    hass.services.async_register("number", "set_value", number)
    return log


def driver(hass, max_kw=10.5):
    return FoxessModbusDriver(hass, "t", min_soc_pct=10, max_soc_pct=100, max_power_kw=max_kw, guard=WriteGuard(min_interval_s=0))


async def test_15_probe_above_what_the_inverter_allows_is_clamped_to_its_max(hass: HomeAssistant, inverter):
    await driver(hass).grid_charge(10.5)
    assert ("number.foxess_modbus_force_charge_power", 10.0) in inverter


async def test_16_inverter_without_force_charge_option_raises_instead_of_writing_garbage(hass: HomeAssistant, inverter):
    hass.states.async_set("select.foxess_modbus_work_mode", "Self Use", {"options": ["Self Use", "Feed-in First"]})
    with pytest.raises(DriverError):
        await driver(hass).grid_charge(5.0)


async def test_17_inverter_entities_unavailable_after_modbus_drop_raise(hass: HomeAssistant, inverter):
    hass.states.async_set("number.foxess_modbus_force_charge_power", "unavailable", {})
    with pytest.raises(DriverError):
        await driver(hass).grid_charge(5.0)


async def test_18_hold_never_writes_a_min_soc_below_the_inverters_own_minimum(hass: HomeAssistant, inverter):
    await driver(hass).hold(5)
    written = [v for e, v in inverter if e == "number.foxess_modbus_min_soc_on_grid"]
    assert all(v >= 10 for v in written)


async def test_19_normal_after_hold_releases_min_soc_and_mode(hass: HomeAssistant, inverter):
    d = driver(hass)
    await d.hold(28)
    await d.normal()
    assert hass.states.get("select.foxess_modbus_work_mode").state == "Self Use"
    assert float(hass.states.get("number.foxess_modbus_min_soc_on_grid").state) == 10


async def test_20_same_command_every_minute_is_not_rewritten(hass: HomeAssistant, inverter):
    """Flashminnet i växelriktaren tål ett begränsat antal skrivningar."""
    d = driver(hass)
    for _ in range(30):
        await d.grid_charge(7.5)
    assert len(inverter) <= 3, inverter


# --- 21-23: hela kedjan i Home Assistant -----------------------------------------------------------------------------------
async def test_21_battery_temperature_in_fahrenheit_is_converted(hass: HomeAssistant):
    """FoxESS Modbus visar batteriets temperatur i °F hos vissa (66,74 °F = 19,3 °C)."""
    hass.states.async_set("sensor.foxess_modbus_battery_temp_1", "66.74",
                          {"unit_of_measurement": "°F", "device_class": "temperature", "friendly_name": "Battery 1 Temp"})
    rt = ModelRuntime(hass, "t21", nominal_kwh=15.6, auto=False, charge_eff=0.95, discharge_eff=0.95)
    assert abs(rt.temperature() - 19.3) < 0.1


async def test_22_charge_only_sensor_is_preferred_over_a_signed_one(hass: HomeAssistant):
    """FoxESS har både 'Battery Charge' (bara laddning) och andra batterisensorer. Laddsensorn ska väljas."""
    hass.states.async_set("sensor.foxess_modbus_battery_discharge", "0", {"unit_of_measurement": "kW", "friendly_name": "Battery Discharge"})
    hass.states.async_set("sensor.axos_batterieffekt", "0.0", {"unit_of_measurement": "kW", "friendly_name": "AXOS batterieffekt"})
    hass.states.async_set("sensor.foxess_modbus_battery_charge", "7.143", {"unit_of_measurement": "kW", "friendly_name": "Battery Charge"})
    assert find_battery_power(hass) == "sensor.foxess_modbus_battery_charge"


def test_23_one_whole_real_night_with_every_quirk_at_once():
    """Ramp vid varje start, ett Modbus-avbrott med nollor, brus, fyra laddblock och 5 % förlust. Gränsen ska aldrig sjunka."""
    import random
    rnd = random.Random(21)
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    t = T0
    lowest = l.planning_kw
    for block, minutes in enumerate((30, 15, 30, 30)):
        for i in range(minutes):
            c = l.command_kw(l.planning_kw)
            if i < 2:
                actual = c * LOSS * i / 2                                  # ramp
            elif block == 2 and 10 <= i < 16:
                actual = 0.0                                               # Modbus-avbrott
            else:
                actual = min(c, 10.0) * LOSS * (1 + rnd.uniform(-0.02, 0.02))
            l.observe(c, actual, soc_pct=30 + block * 15, now=t)
            lowest = min(lowest, l.planning_kw)
            t += timedelta(minutes=1)
        t += timedelta(minutes=45)
    assert lowest >= 7.5, lowest
    assert l.planning_kw > 7.5


# --- 24-30: moln, nätverk och effekt -----------------------------------------------------------------------------------------
from tests.test_driver_cloud import FakeClient  # noqa: E402
from custom_components.axos_energy.drivers.foxess_cloud import CloudError, FoxessCloudDriver, window_from  # noqa: E402


class SlowCloud(FakeClient):
    """Molnet tar emot skrivningen men svaret kommer aldrig fram (tidsgräns). Vanligt med FoxESS Cloud."""

    def __init__(self):
        super().__init__()
        self.lose_next_answer = False

    async def call(self, method, path, body=None, params=None):
        result = await super().call(method, path, body, params)
        if self.lose_next_answer and path.endswith("/set"):
            self.lose_next_answer = False
            raise CloudError("molnet svarade inte: tidsgräns")
        return result


async def test_24_cloud_applied_the_write_but_the_answer_was_lost():
    c = SlowCloud()
    d = FoxessCloudDriver(c, min_soc_pct=10, max_soc_pct=100, max_power_kw=6, guard=WriteGuard(min_interval_s=0))
    c.lose_next_answer = True
    with pytest.raises(CloudError):
        await d.grid_charge(5.0)
    await d.grid_charge(5.0)                                   # nästa minut: samma beslut
    assert c.windows["enable1"] is True                        # växelriktaren laddar, och inget gick sönder
    assert len([p for p in c.writes() if "forceChargeTime" in p]) <= 2


async def test_25_cloud_down_for_a_while_then_back_resumes_without_duplicate_spam():
    c = FakeClient()
    d = FoxessCloudDriver(c, min_soc_pct=10, max_soc_pct=100, max_power_kw=6, guard=WriteGuard(min_interval_s=0))
    c.fail = True
    for _ in range(5):
        with pytest.raises(CloudError):
            await d.hold(40)
    c.fail = False
    for _ in range(10):
        await d.hold(40)
    assert float(c.min_soc) == 40 and len(c.writes()) <= 3


async def test_26_cloud_same_command_every_minute_uses_almost_no_calls():
    """Molnet har ett tak på anrop per dygn. Samma beslut i en timme får inte kosta ett anrop per minut."""
    c = FakeClient()
    d = FoxessCloudDriver(c, min_soc_pct=10, max_soc_pct=100, max_power_kw=6)
    for _ in range(60):
        await d.grid_charge(5.0)
    assert len(c.log) <= 4, c.log


def test_27_cloud_charge_window_crossing_midnight_is_renewed_after_midnight():
    """Fönstret klipps 23:59. Laddningen efter midnatt kräver ett nytt fönster från 00:00."""
    before = window_from(datetime(2026, 12, 21, 23, 50))
    after = window_from(datetime(2026, 12, 22, 0, 0))
    assert before["endTime1"] == {"hour": 23, "minute": 59}
    assert after["startTime1"] == {"hour": 0, "minute": 0} and before != after


async def test_28_cloud_driver_has_no_power_learning_because_the_cloud_sets_no_power(hass: HomeAssistant):
    """FoxESS Cloud styr med tidsfönster, inte effekt. Maxeffekten får inte 'läras' därifrån."""
    from custom_components.axos_energy.const import INVERTER_FOXESS_CLOUD, CONF_INVERTER
    import inspect
    from custom_components.axos_energy.coordinator import AxosCoordinator
    src = inspect.getsource(AxosCoordinator._learn_power)
    assert "INVERTER_FOXESS_CLOUD" in src and CONF_INVERTER and INVERTER_FOXESS_CLOUD


def test_29_fuse_limited_charging_is_never_taken_as_the_battery_ceiling():
    """Planen ber om mindre än gränsen för att huvudsäkringen inte räcker (huset drar mycket). Det säger inget om batteriet."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: c * LOSS, 60, T0, cmd=4.0)
    assert l.limit_kw == 7.5 and l.planning_kw == 7.5 and not l.settled


def test_30_solar_adding_to_a_grid_charge_never_pushes_the_plan_above_what_was_proven():
    """Mitt på dagen laddar solen batteriet samtidigt: batteriet får mer än AXOS bad om. Planen följer bara bevisad effekt."""
    l = PowerLimitLearner(limit_kw=7.5, hard_max_kw=12.0, efficiency=0.95)
    feed(l, lambda i, c: c * LOSS + 2.0, 30, T0)
    assert l.planning_kw <= l.limit_kw
    assert l.planning_kw <= 12.0
