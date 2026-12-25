import math
import random

import pytest

from custom_components.axos_energy.validate import check_battery, check_entities, sanitize_cfg
from custom_components.axos_energy.core import planner

OK = {"battery_capacity_kwh": 10, "soc_min_pct": 10, "soc_max_pct": 100, "max_battery_power_kw": 5}


def test_normal_values_pass():
    assert check_battery(OK) is None
    assert check_battery({**OK, "max_battery_power_kw": 0}) is None      # 0 = Auto


@pytest.mark.parametrize("cap", [-5, 0.1, 10000, float("nan"), "abc", None])
def test_bad_capacity(cap):
    assert check_battery({**OK, "battery_capacity_kwh": cap}) == "implausible_capacity"


@pytest.mark.parametrize("lo,hi", [(50, 50), (80, 20), (95, 100), (-1, 90), (10, 101), (None, 90)])
def test_bad_soc_window(lo, hi):
    assert check_battery({**OK, "soc_min_pct": lo, "soc_max_pct": hi}) == "soc_window"


@pytest.mark.parametrize("power", [-1, 150, float("inf"), 60])
def test_bad_power(power):
    assert check_battery({**OK, "max_battery_power_kw": power}) == "implausible_power"


def test_watts_entered_instead_of_kw_is_caught():
    assert check_battery({**OK, "max_battery_power_kw": 5000}) == "implausible_power"


def test_kwh_and_kw_swapped_is_caught():
    # 5 kWh batteri, 30 kW: femtioen blandas ofta ihop
    assert check_battery({**OK, "battery_capacity_kwh": 5, "max_battery_power_kw": 30}) == "implausible_power"


def test_same_entity_twice():
    assert check_entities({"soc_entity": "sensor.a", "load_power_entity": "sensor.a"}) == "same_entity"
    assert check_entities({"soc_entity": "sensor.a", "load_power_entity": "sensor.b"}) is None
    assert check_entities({"ev_power_entity": "sensor.a", "load_power_entity": "sensor.a"}) == "same_entity"


def test_sanitize_leaves_good_values_alone():
    cfg = {"battery_capacity_kwh": 16.6, "soc_min_pct": 10.0, "soc_max_pct": 90.0, "max_battery_power_kw": 6.3,
           "charge_efficiency": 0.95, "main_fuse_a": 20.0}
    assert sanitize_cfg(cfg) == cfg


def test_sanitize_fixes_nonsense_so_the_planner_still_runs():
    cfg = sanitize_cfg({"battery_capacity_kwh": -3, "soc_min_pct": 90, "soc_max_pct": 20,
                        "max_battery_power_kw": 1e6, "charge_efficiency": 7, "main_fuse_a": 0,
                        "degradation_sek_per_kwh": float("nan")})
    assert check_battery({**cfg, "max_battery_power_kw": cfg["max_battery_power_kw"]}) is None
    assert 0.5 <= cfg["charge_efficiency"] <= 1 and cfg["main_fuse_a"] >= 6
    assert "degradation_sek_per_kwh" not in cfg


def test_random_garbage_never_escapes_sanitize():
    rng = random.Random(7)
    junk = [float("nan"), float("inf"), -1e9, 1e9, 0, -1, 0.001, "x", None, 50, 100, 1]
    keys = list(planner.DEFAULTS)
    for _ in range(500):
        cfg = {k: rng.choice(junk) for k in rng.sample(keys, rng.randint(1, len(keys)))}
        out = sanitize_cfg(cfg)
        assert all(math.isfinite(v) for v in out.values())
        assert 0 <= out["soc_min_pct"] < out["soc_max_pct"] <= 100
        if "battery_capacity_kwh" in out:
            assert 0.5 <= out["battery_capacity_kwh"] <= 300


def test_capacity_zero_means_auto_and_is_accepted():
    assert check_battery({**OK, "battery_capacity_kwh": 0}) is None
    assert check_battery({**OK, "battery_capacity_kwh": 0, "max_battery_power_kw": 30}) is None


def test_battery_type_advice():
    from custom_components.axos_energy.validate import battery_type_note
    assert battery_type_note("lfp", 100) is None                  # LFP: 100 % är normalt
    assert battery_type_note(None, 100) is None
    assert "90" in battery_type_note("other_lithium", 100)
    assert battery_type_note("other_lithium", 90) is None         # redan skonsamt
    assert battery_type_note("unknown", 100) is not None
