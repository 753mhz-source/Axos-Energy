"""Skeva sensorvärden: inget får krascha eller ge orimliga planer."""
import math

import pytest
from homeassistant.core import HomeAssistant

from custom_components.axos_energy.const import (CONF_EV_ENTITY, CONF_LOAD_ENTITY, CONF_PRICE_ENTITY,
                                                  CONF_SOC_ENTITY)
from custom_components.axos_energy.data import _kw, _num, build_live_input

CONF = {CONF_PRICE_ENTITY: "sensor.price", CONF_SOC_ENTITY: "sensor.soc",
        CONF_LOAD_ENTITY: "sensor.load", CONF_EV_ENTITY: "sensor.ev"}


def setup(hass, soc="50", load="1.0", ev=None, unit="kW"):
    hass.states.async_set("sensor.price", "1", {"raw_today": [], "raw_tomorrow": []})
    hass.states.async_set("sensor.soc", soc, {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.load", load, {"unit_of_measurement": unit})
    if ev is not None:
        hass.states.async_set("sensor.ev", ev, {"unit_of_measurement": unit})


@pytest.mark.parametrize("bad", ["nan", "NaN", "inf", "-inf", "1e999", "--", "abc", "", "unknown", "unavailable", "None"])
def test_garbage_numbers_are_treated_as_missing(hass: HomeAssistant, bad):
    hass.states.async_set("sensor.x", bad, {"unit_of_measurement": "kW"})
    assert _num(hass, "sensor.x") is None
    assert _kw(hass, "sensor.x") is None


def test_watt_and_kilowatt_and_megawatt_are_all_converted(hass):
    for unit, raw, expected in (("W", "1500", 1.5), ("kW", "1.5", 1.5), ("MW", "0.0015", 1.5), ("w", "1500", 1.5)):
        hass.states.async_set("sensor.x", raw, {"unit_of_measurement": unit})
        assert _kw(hass, "sensor.x") == pytest.approx(expected), unit


@pytest.mark.parametrize("soc", ["-5", "101", "250", "nan", "0.5"])
def test_soc_outside_0_to_100_is_rejected_or_clamped_sanely(hass, soc):
    setup(hass, soc=soc)
    try:
        live = build_live_input(hass, CONF)
    except ValueError:
        return                                   # avvisas tydligt: bra
    assert 0 <= live["measurements"]["soc_pct"] <= 100


def test_ev_sensor_larger_than_house_load_does_not_zero_the_load(hass):
    # Laddboxen mäts utanför husets lastsensor: 7 kW bil, 1 kW hus. Lasten får inte bli 0.
    setup(hass, load="1.0", ev="7.0")
    live = build_live_input(hass, CONF)
    assert live["measurements"]["load_kw"] == pytest.approx(1.0)


def test_ev_included_in_house_load_is_subtracted(hass):
    setup(hass, load="8.0", ev="7.0")
    assert build_live_input(hass, CONF)["measurements"]["load_kw"] == pytest.approx(1.0)


@pytest.mark.parametrize("ev", ["-3", "nan", "99999", "abc"])
def test_garbage_ev_sensor_is_ignored(hass, ev):
    setup(hass, load="2.0", ev=ev)
    live = build_live_input(hass, CONF)
    assert live["measurements"]["ev_kw"] == 0.0
    assert live["measurements"]["load_kw"] == pytest.approx(2.0)


@pytest.mark.parametrize("load", ["-4", "nan", "1e9"])
def test_garbage_house_load_is_missing_or_sane(hass, load):
    setup(hass, load=load)
    try:
        live = build_live_input(hass, CONF)
    except ValueError:
        return
    assert 0 <= live["measurements"]["load_kw"] <= 100
