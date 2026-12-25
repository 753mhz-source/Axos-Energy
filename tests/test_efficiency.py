"""AXOS lär sig batteriets verkliga verkningsgrad (tur och retur) ur energiräknarna."""
import math
import random
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.core.installation_model import EfficiencyEstimator
from tests.test_integration import DATA, price_rows

T0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
CAP = 16.0


class FakeBattery:
    """Ett batteri med känd verkningsgrad per håll. Räknare i kWh, nivå i hela procent, som en riktig växelriktare."""

    def __init__(self, eta, soc=50.0, cap=CAP, counter_step=0.1):
        self.eta, self.soc, self.cap, self.step = eta, soc, cap, counter_step
        self.stored = soc / 100 * cap
        self.charged = self.discharged = 1000.0

    def charge(self, kwh_in):
        self.stored += kwh_in * self.eta
        self.charged += kwh_in

    def discharge(self, kwh_out):
        self.stored -= kwh_out / self.eta
        self.discharged += kwh_out

    def read(self):
        soc = round(self.stored / self.cap * 100)
        return soc, round(self.charged / self.step) * self.step, round(self.discharged / self.step) * self.step


def run_cycles(est, battery, days, now=T0, seed=1):
    rng = random.Random(seed)
    for day in range(days):
        for hour in range(24):
            now = now + timedelta(hours=1)
            if hour == 2:
                battery.charge(min(rng.uniform(3, 4), (0.9 - battery.stored / battery.cap) * battery.cap / battery.eta))
            if hour in (17, 18, 19):
                battery.discharge(min(rng.uniform(1.3, 2.0), (battery.stored - 0.1 * battery.cap) * battery.eta))
            soc, ch, dis = battery.read()
            est.update(now, soc, ch, dis, CAP)
    return now


@pytest.mark.parametrize("eta", [0.90, 0.93, 0.96, 0.975])
def test_measures_the_true_efficiency_from_counters_and_rounded_soc(eta):
    est = EfficiencyEstimator(nominal=0.95)
    run_cycles(est, FakeBattery(eta), days=40)
    assert est.measurements >= 5
    assert est.round_trip == pytest.approx(eta * eta, abs=0.012)
    assert est.per_direction() == pytest.approx(eta, abs=0.007)
    assert est.status == "mätt"


def test_not_trusted_before_enough_measurements():
    est = EfficiencyEstimator(nominal=0.95)
    now = run_cycles(est, FakeBattery(0.93), days=4)
    assert est.measurements < est.min_estimates
    assert est.round_trip is None and est.per_direction() is None and est.status == "lär"


def test_closed_cycle_exact_math():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 100.0, 100.0, CAP)
    # 16 kWh in och 14,4 kWh ut, nivån tillbaka: tur och retur 90 %
    got = est.update(T0 + timedelta(days=1), 50, 116.0, 114.4, CAP)
    assert got == pytest.approx(0.9, abs=1e-9)


def test_level_drift_is_corrected_not_ignored():
    """Nivån slutar 4 procentenheter högre (0,64 kWh lagrat): utan korrigering ser batteriet sämre ut än det är."""
    eta = 0.95
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 100.0, 100.0, CAP)
    stored = 0.04 * CAP
    d_in, d_out = 16.0, 16.0 * eta * eta - stored * eta            # modellens sanning
    got = est.update(T0 + timedelta(days=1), 54, 100.0 + d_in, 100.0 + d_out, CAP)
    assert got == pytest.approx(eta * eta, abs=1e-6)


def test_window_waits_for_a_whole_cycle_and_for_the_level_to_return():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 100.0, 100.0, CAP)
    assert est.update(T0 + timedelta(hours=5), 50, 103.0, 102.0, CAP) is None      # för litet varv
    assert est.update(T0 + timedelta(hours=9), 80, 116.0, 102.0, CAP) is None      # nivån har inte kommit tillbaka
    assert est.measurements == 0
    assert est.update(T0 + timedelta(days=1), 50, 116.0, 114.4, CAP) == pytest.approx(0.9, abs=1e-9)


def test_impossible_measurements_are_thrown_away():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 100.0, 100.0, CAP)
    assert est.update(T0 + timedelta(days=1), 50, 116.0, 117.0, CAP) is None       # mer ut än in: omöjligt
    est.update(T0 + timedelta(days=2), 50, 140.0, 129.0, CAP)                    # 24 in, 12 ut = 50 %: orimligt lågt
    assert est.measurements == 0 and est.round_trip is None


def test_counter_reset_starts_over_without_a_bogus_measurement():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 1000.0, 1000.0, CAP)
    assert est.update(T0 + timedelta(days=1), 50, 5.0, 4.0, CAP) is None            # räknaren nollställd (5 in, 4 ut efter nollning)
    assert est.update(T0 + timedelta(days=2), 50, 21.0, 18.4, CAP) == pytest.approx(0.9, abs=1e-9)


def test_stale_window_is_dropped_after_two_weeks():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est.update(T0, 50, 100.0, 100.0, CAP)
    est.update(T0 + timedelta(days=15), 90, 101.0, 100.5, CAP)                     # nivån aldrig tillbaka: fönstret kastas
    assert est._anchor[0] == T0 + timedelta(days=15) and est.measurements == 0


def test_planner_value_is_clamped_near_the_configured_one():
    est = EfficiencyEstimator(nominal=0.95, min_estimates=1)
    est._estimates = [(T0, 0.99)]            # per håll 0,995: precis på gränsen
    est._now = T0
    assert est.per_direction() == pytest.approx(0.995, abs=1e-6)
    est._estimates = [(T0, 0.999)]
    assert est.per_direction() == 0.995 and est.status == "begränsad"
    est._estimates = [(T0, 0.72)]            # per håll 0,849: över nedre gränsen 0,85? nej, strax under
    assert est.per_direction() == pytest.approx(0.85, abs=1e-6) and est.status == "begränsad"


def test_state_roundtrip_and_garbage_state():
    est = EfficiencyEstimator(nominal=0.95)
    run_cycles(est, FakeBattery(0.94), days=30)
    saved = est.to_state()
    other = EfficiencyEstimator(nominal=0.95)
    other.restore(saved)
    other._now = est._now
    assert other.measurements == est.measurements and other.round_trip == est.round_trip
    assert other._anchor == est._anchor
    for garbage in ({"estimates": [["inte-ett-datum", "x"]]}, {"anchor": ["x"]}, {"estimates": 7}, None, {}):
        broken = EfficiencyEstimator(nominal=0.95)
        broken.restore(garbage)
        assert broken.round_trip is None


# ---------------------------------------------------------------------------------------------------------------
# Hela integrationen: i skuggläge, utan att AXOS styr något
# ---------------------------------------------------------------------------------------------------------------
TOTAL = {"unit_of_measurement": "kWh", "state_class": "total_increasing", "device_class": "energy"}


def _put(hass, soc, charged, discharged):
    rows = price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", str(soc), {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.foxess_modbus_battery_charge_total", str(charged), {**TOTAL, "friendly_name": "Battery Charge Total"})
    hass.states.async_set("sensor.foxess_modbus_battery_discharge_total", str(discharged), {**TOTAL, "friendly_name": "Battery Discharge Total"})


async def test_integration_learns_efficiency_in_shadow_mode_and_the_planner_uses_it(hass: HomeAssistant, freezer):
    _put(hass, 50, 1000.0, 1000.0)
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "battery_capacity_kwh": 16.0,
                                                  "charge_efficiency": 0.95, "discharge_efficiency": 0.95})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    assert c.controller is None
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert attrs["efficiency_status"] == "lär" and attrs["efficiency_measurements"] == 0
    assert c._planner_cfg()["charge_efficiency"] == 0.95                       # inget mätt än: det inskrivna gäller
    charged, discharged = 1000.0, 1000.0
    for day in range(1, 8):                                                    # sju varv à 20 kWh in, 17,3 ut: tur och retur 86,5 %
        freezer.tick(timedelta(days=1))
        charged += 20.0
        discharged += 17.3
        _put(hass, 50, charged, discharged)
        await c.async_refresh()
        await hass.async_block_till_done()
    assert c.controller is None
    attrs = hass.states.get("sensor.axos_batteriplan").attributes
    assert attrs["efficiency_measurements"] == 7
    assert attrs["efficiency_status"] == "mätt"
    assert attrs["efficiency_round_trip_pct"] == pytest.approx(86.5, abs=0.1)
    cfg = c._planner_cfg()
    assert cfg["charge_efficiency"] == cfg["discharge_efficiency"] == pytest.approx(math.sqrt(0.865), abs=1e-3)
    assert c.model.capacity.charge_efficiency == cfg["charge_efficiency"]      # kapacitetsmätningen använder samma värde
    assert c.comparison_params()["charge_eff"] == cfg["charge_efficiency"]     # och jämförelsen
    plan = hass.states.get("sensor.axos_batteriplan")
    assert plan.state in ("hold", "self_use", "grid_charge", "feed_in")        # planeringen fungerar med det uppmätta värdet


async def test_integration_persists_the_efficiency_between_restarts(hass: HomeAssistant, freezer):
    _put(hass, 50, 1000.0, 1000.0)
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "battery_capacity_kwh": 16.0})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    charged, discharged = 1000.0, 1000.0
    for _ in range(6):
        freezer.tick(timedelta(days=1))
        charged, discharged = charged + 20.0, discharged + 17.3
        _put(hass, 50, charged, discharged)
        await c.async_refresh()
    await c.model.async_save(datetime.now().astimezone(), force=True)
    saved = await c.model._store.async_load()
    assert len(saved["efficiency"]["estimates"]) == 6
    c.model.efficiency.restore(None)
    assert c.model.efficiency.measurements == 0
    c.model.efficiency.restore(saved["efficiency"])
    assert c.model.efficiency.measurements == 6 and c.model.efficiency.per_direction() is not None
