"""Open-Meteo som solkälla: samma panelparametrar som Forecast.Solar, hämtade eller angivna."""
from datetime import datetime, timedelta

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.solar import (OpenMeteoSource, Plane, async_solar_watts, blend, open_meteo_azimuth,
                                                 panel_setup, pv_kw)


def test_azimuth_conversion_matches_open_meteo_convention():
    assert open_meteo_azimuth(180) == 0          # söder
    assert open_meteo_azimuth(90) == -90         # öster
    assert open_meteo_azimuth(270) == 90         # väster
    assert open_meteo_azimuth(0) in (180, -180)  # norr
    assert open_meteo_azimuth(100) == -80


def test_pv_model_basics():
    assert pv_kw(1000, 25, 5.0, 0.14) == pytest.approx(5.0 * 1.0 * (1 - 0.0035 * 31.25) * 0.86)   # cell 56,25 grader
    assert pv_kw(0, 10, 5.0, 0.14) == 0.0
    assert pv_kw(-50, 10, 5.0, 0.14) == 0.0
    assert pv_kw(800, 30, 0, 0.14) == 0.0


def _fs_entry(hass, planes):
    for i, (tilt, az, w, inv) in enumerate(planes):
        MockConfigEntry(domain="forecast_solar", entry_id=f"fs{i}",
                        options={"declination": tilt, "azimuth": az, "modules power": w, **({"inverter_size": inv} if inv else {})}
                        ).add_to_hass(hass)


def test_panel_setup_reads_forecast_solar_and_prefers_own_values(hass: HomeAssistant):
    _fs_entry(hass, [(35, 73, 2150, None), (35, 253, 2150, None)])
    planes, inv = panel_setup(hass, {})
    assert planes == [Plane(2.15, 35, 73), Plane(2.15, 35, 253)] and inv is None
    planes, inv = panel_setup(hass, {"solar_kwp": 8, "solar_tilt": 20, "solar_azimuth": 270, "solar_inverter_kw": 6})
    assert planes == [Plane(8.0, 20, 270)] and inv == 6.0


@pytest.mark.parametrize("conf", [{"solar_kwp": 8, "solar_tilt": 95, "solar_azimuth": 180},
                                  {"solar_kwp": 8, "solar_tilt": "x", "solar_azimuth": 180},
                                  {"solar_kwp": -3, "solar_tilt": 20, "solar_azimuth": 180},
                                  {"solar_kwp": float("nan"), "solar_tilt": 20, "solar_azimuth": 180}])
def test_garbage_own_panel_values_are_ignored(hass: HomeAssistant, conf):
    assert panel_setup(hass, conf)[0] == []


def _payload(hours=48):
    start = datetime(2026, 12, 17, 1, 0)
    t = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(hours)]
    return {"hourly": {"time": t, "global_tilted_irradiance": [0 if (h % 24) < 8 or (h % 24) > 16 else 400 for h in range(hours)],
                       "temperature_2m": [2.0] * hours}}


async def test_open_meteo_fetch_gives_watts_in_hour_middles_and_caps_inverter(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", json=_payload())
    hass.config.latitude, hass.config.longitude, hass.config.time_zone = 59.3, 18.0, "Europe/Stockholm"
    source = OpenMeteoSource(hass)
    watts = await source.watts([Plane(8.0, 30, 180)], 1.0, 0.14)
    assert watts and max(watts.values()) == 1000.0                           # kapad av växelriktaren, 1 kW
    first = sorted(watts)[0]
    assert first.endswith(":30:00+01:00")                                    # timmens mitt, med tidszon
    await source.watts([Plane(8.0, 30, 180)], 1.0, 0.14)
    assert aioclient_mock.call_count == 1                                    # andra anropet kom från minnet
    assert "azimuth=0" in str(aioclient_mock.mock_calls[0][1])               # syd = 0 hos Open-Meteo


async def test_two_planes_are_summed(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", json=_payload())
    hass.config.time_zone = "Europe/Stockholm"
    one = await OpenMeteoSource(hass).watts([Plane(4.0, 30, 90)], None, 0.14)
    two = await OpenMeteoSource(hass).watts([Plane(4.0, 30, 90), Plane(4.0, 30, 270)], None, 0.14)
    k = sorted(one)[10]
    assert two[k] == pytest.approx(2 * one[k])


@pytest.mark.parametrize("answer", [{"status": 500}, {"json": {"nope": 1}}, {"json": {"hourly": {"time": ["x"], "global_tilted_irradiance": [1], "temperature_2m": [1]}}},
                                    {"json": {"hourly": {"time": ["2026-12-17T10:00"], "global_tilted_irradiance": [None], "temperature_2m": [1]}}},
                                    {"exc": TimeoutError()}])
async def test_open_meteo_failures_never_raise(hass: HomeAssistant, aioclient_mock, answer):
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", **answer)
    assert await OpenMeteoSource(hass).watts([Plane(5.0, 30, 180)], None, 0.14) == {}


def test_blend_averages_and_falls_back():
    a = {"2026-12-17T10:00:00+01:00": 1000.0, "2026-12-17T11:00:00+01:00": 2000.0}
    b = {"2026-12-17T09:00:00+01:00": 0.0, "2026-12-17T12:00:00+01:00": 3000.0}
    out = blend(a, b)
    assert out["2026-12-17T10:00:00+01:00"] == pytest.approx((1000 + 1000) / 2)    # b interpolerad: 1000 W kl 10
    assert blend({}, b) == b and blend(a, {}) == a and blend({}, {}) == {}


async def test_source_selection_and_fallbacks(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", json=_payload())
    hass.config.time_zone = "Europe/Stockholm"
    own = {"solar_kwp": 6, "solar_tilt": 30, "solar_azimuth": 180}
    # Ingen Forecast.Solar: standardkällan faller tillbaka på Open-Meteo när panelerna är angivna
    assert await async_solar_watts(hass, own)
    # Ingen Forecast.Solar och inga paneler: tomt (AXOS larmar då)
    assert await async_solar_watts(hass, {}) == {}
    # Open-Meteo vald men utan paneler och utan Forecast.Solar: tomt
    assert await async_solar_watts(hass, {"solar_source": "open_meteo"}) == {}
    # Open-Meteo vald och paneler angivna
    assert await async_solar_watts(hass, {**own, "solar_source": "open_meteo"})
