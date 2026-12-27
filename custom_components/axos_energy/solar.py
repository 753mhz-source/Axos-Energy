"""Solprognos från Forecast.Solar (inbyggd HA-integration) och observationer."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .core import planner

_LOGGER = logging.getLogger(__name__)

FORECAST_SOLAR = "forecast_solar"


def parse_forecast_response(response: Any) -> dict[str, float]:
    """Plocka ut {tidpunkt: watt} ur svaret, oavsett om det är inbäddat eller inte."""
    for _ in range(3):
        if isinstance(response, dict) and isinstance(response.get("response"), dict):
            response = response["response"]
    if not isinstance(response, dict):
        return {}
    watts = response.get("watts")
    return dict(watts) if isinstance(watts, dict) else {}


async def _forecast_solar_watts(hass: HomeAssistant) -> dict[str, float]:
    """Summan av alla Forecast.Solar-poster (varje post är en panelyta, till exempel öst och väst).

    En yta som inte svarar hoppas över; de andra används ändå.
    """
    entries = hass.config_entries.async_entries(FORECAST_SOLAR)
    if not entries:
        return {}
    arrays: list[dict[str, float]] = []
    for entry in entries:
        try:
            response = await hass.services.async_call(
                FORECAST_SOLAR, "get_forecast", {"config_entry": entry.entry_id},
                blocking=True, return_response=True)
        except Exception as err:  # noqa: BLE001 - solprognosen får aldrig stoppa planen
            _LOGGER.warning("Kunde inte hämta solprognosen från Forecast.Solar (%s): %s", entry.entry_id, err)
            continue
        clean = _clean(parse_forecast_response(response))
        if clean:
            arrays.append(clean)
    return sum_arrays(arrays)


def sum_arrays(arrays: list[dict[str, float]]) -> dict[str, float]:
    """Summan av flera panelytor, per verkligt ögonblick. Har ytorna olika tidpunkter räknas varje yta fram till
    den andras tidpunkter (inom sin egen prognos), så att samma ögonblick alltid får med alla ytor."""
    arrays = [a for a in arrays if a]
    if not arrays:
        return {}
    if len(arrays) == 1:
        return {planner._time(k).astimezone(timezone.utc).isoformat(): v for k, v in arrays[0].items()}
    spans = []
    for arr in arrays:
        times = [planner._time(k) for k in arr]
        spans.append((min(times), max(times)))
    stamps = sorted({planner._time(k).astimezone(timezone.utc) for arr in arrays for k in arr})
    out: dict[str, float] = {}
    for t in stamps:
        total = 0.0
        for arr, (lo, hi) in zip(arrays, spans):
            exact = next((v for k, v in arr.items() if planner._time(k) == t), None)
            if exact is not None:
                total += exact
            elif lo <= t <= hi:
                total += planner._solar_kw_at(t, arr) * 1000.0
        out[t.isoformat()] = total
    return out


def observation(now: datetime, watts: dict[str, float], actual_kw: float | None) -> dict[str, Any] | None:
    """En ny observation (prognos mot verklig produktion) för aktuell kvart, om båda finns."""
    if not watts or actual_kw is None:
        return None
    quarter = planner.current_quarter(now)
    forecast_kw = planner._solar_kw_at(quarter, watts)
    return {"start": quarter.isoformat(), "forecast_kw": round(forecast_kw, 4),
            "actual_kw": round(max(0.0, actual_kw), 4), "curtailed": False, "valid": True}


# ---------------------------------------------------------------------------------------------------------------------
# Open-Meteo som solkälla. Samma panelparametrar som Forecast.Solar: lutning, riktning (0 = norr, 90 = öst, 180 = syd)
# och toppeffekt. Hämtas automatiskt ur Forecast.Solar om den finns, annars anger du dem under Konfigurera.
# ---------------------------------------------------------------------------------------------------------------------
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
GAMMA_PER_C = -0.0035          # kiselpaneler tappar ca 0,35 % effekt per grad över 25
DEFAULT_LOSSES = 0.14          # kablar, växelriktare, smuts
CACHE_MINUTES = 30


@dataclass(frozen=True)
class Plane:
    kwp: float
    tilt: float
    azimuth: float             # 0 = norr, 90 = öst, 180 = syd, 270 = väst (som i Forecast.Solar)


def open_meteo_azimuth(azimuth_north: float) -> float:
    """Forecast.Solar: 0 = norr, 180 = syd. Open-Meteo: 0 = syd, -90 = öst, 90 = väst."""
    value = (azimuth_north - 180.0) % 360.0
    return value - 360.0 if value > 180.0 else value


def pv_kw(gti_w_m2: float, air_temp_c: float, kwp: float, losses: float) -> float:
    """Enkel PVWatts-lik modell: effekt = toppeffekt * instrålning/1000 * temperaturfaktor * (1 - förluster)."""
    g = max(0.0, gti_w_m2)
    cell = air_temp_c + g * 25.0 / 800.0
    return max(0.0, kwp * g / 1000.0 * (1 + GAMMA_PER_C * (cell - 25.0)) * (1 - losses))


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def panel_setup(hass: HomeAssistant, conf: dict[str, Any]) -> tuple[list[Plane], float | None]:
    """(paneler, växelriktarens max i kW). Kundens egna värden går före, annars läses de ur Forecast.Solar."""
    kwp = _positive(conf.get("solar_kwp"))
    own_inverter = _positive(conf.get("solar_inverter_kw"))
    if kwp is not None and conf.get("solar_tilt") is not None and conf.get("solar_azimuth") is not None:
        try:
            tilt, azimuth = float(conf["solar_tilt"]), float(conf["solar_azimuth"])
        except (TypeError, ValueError):
            tilt = azimuth = None
        if tilt is not None and 0 <= tilt <= 90 and 0 <= azimuth <= 360:
            return [Plane(kwp, tilt, azimuth)], own_inverter
    planes: list[Plane] = []
    inverter_w = 0.0
    for entry in hass.config_entries.async_entries(FORECAST_SOLAR):
        options = entry.options or {}
        watt_peak = _positive(options.get("modules power", options.get("modules_power")))
        try:
            tilt, azimuth = float(options["declination"]), float(options["azimuth"])
        except (KeyError, TypeError, ValueError):
            continue
        if watt_peak and 0 <= tilt <= 90 and 0 <= azimuth <= 360:
            planes.append(Plane(watt_peak / 1000.0, tilt, azimuth))
            inverter_w += _positive(options.get("inverter_size")) or 0.0
    return planes, own_inverter or (inverter_w / 1000.0 if inverter_w else None)


class OpenMeteoSource:
    """Hämtar och minns Open-Meteos prognos en stund, så att vi inte frågar oftare än nödvändigt."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._cache: tuple[datetime, tuple, dict[str, float]] | None = None

    async def watts(self, planes: list[Plane], inverter_kw: float | None, losses: float) -> dict[str, float]:
        if not planes:
            return {}
        now = dt_util.utcnow()
        key = (tuple(planes), inverter_kw, losses, round(self.hass.config.latitude, 2), round(self.hass.config.longitude, 2))
        if self._cache and self._cache[1] == key and now - self._cache[0] < timedelta(minutes=CACHE_MINUTES):
            return self._cache[2]
        total: dict[str, float] = {}
        session = async_get_clientsession(self.hass)
        tz = dt_util.get_time_zone(self.hass.config.time_zone) or dt_util.DEFAULT_TIME_ZONE
        try:
            for plane in planes:
                params = {"latitude": round(self.hass.config.latitude, 3), "longitude": round(self.hass.config.longitude, 3),
                          "hourly": "global_tilted_irradiance,temperature_2m", "tilt": plane.tilt,
                          "azimuth": open_meteo_azimuth(plane.azimuth), "timezone": self.hass.config.time_zone,
                          "forecast_days": 2}
                async with session.get(OPEN_METEO_URL, params=params, timeout=20) as response:
                    response.raise_for_status()
                    payload = await response.json()
                hourly = payload.get("hourly") or {}
                for stamp, gti, temp in zip(hourly.get("time", []), hourly.get("global_tilted_irradiance", []),
                                            hourly.get("temperature_2m", [])):
                    if gti is None or temp is None:
                        continue
                    try:
                        end = datetime.fromisoformat(stamp).replace(tzinfo=tz)
                        watts = pv_kw(float(gti), float(temp), plane.kwp, losses) * 1000.0
                    except (TypeError, ValueError):
                        continue
                    if not math.isfinite(watts):
                        continue
                    # Open-Meteo anger medelvärdet för timmen FÖRE tidsstämpeln: värdet hör hemma i timmens mitt.
                    mid = (end - timedelta(minutes=30)).isoformat()
                    total[mid] = total.get(mid, 0.0) + watts
        except Exception as err:  # noqa: BLE001 - nätverk, tolkning: solprognosen får aldrig stoppa planen
            _LOGGER.warning("Kunde inte hämta solprognosen från Open-Meteo: %s", err)
            return {}
        if inverter_kw:
            total = {k: min(v, inverter_kw * 1000.0) for k, v in total.items()}
        self._cache = (now, key, total)
        return total


def _clean(forecast: dict[str, float] | None) -> dict[str, float]:
    out = {}
    for stamp, watts in (forecast or {}).items():
        try:
            planner._time(stamp)
            value = float(watts)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:     # negativ solel finns inte: raden är trasig
            out[stamp] = value
    return out


def blend(first: dict[str, float], second: dict[str, float]) -> dict[str, float]:
    """Medelvärde av två prognoser där båda täcker tiden; där bara den ena täcker gäller den. Trasiga rader bort."""
    first, second = _clean(first), _clean(second)
    if not first or not second:
        return dict(first or second)

    def span(forecast: dict[str, float]) -> tuple:
        times = [planner._time(s) for s in forecast]
        return min(times), max(times) + timedelta(hours=1)

    f_span, s_span = span(first), span(second)
    out = {}
    for stamp in sorted(set(first) | set(second), key=planner._time):
        t = planner._time(stamp)
        in_f, in_s = f_span[0] <= t < f_span[1], s_span[0] <= t < s_span[1]
        a = first[stamp] if stamp in first else planner._solar_kw_at(t, first) * 1000.0
        b = second[stamp] if stamp in second else planner._solar_kw_at(t, second) * 1000.0
        if in_f and in_s:
            out[stamp] = (a + b) / 2.0
        elif in_f:
            out[stamp] = a
        else:
            out[stamp] = b
    return out


async def async_solar_watts(hass: HomeAssistant, conf: dict[str, Any] | None = None,
                            open_meteo: OpenMeteoSource | None = None) -> dict[str, float]:
    """Solprognosen som {tidpunkt: watt}. Källa efter inställning: Forecast.Solar (standard), Open-Meteo eller medel.

    Saknas den valda källan används den andra om den går att använda.
    """
    conf = conf or {}
    source = conf.get("solar_source", "forecast_solar")
    open_meteo = open_meteo or OpenMeteoSource(hass)
    losses = _positive(conf.get("solar_losses_pct"))
    losses = (losses / 100.0) if losses is not None and losses < 100 else DEFAULT_LOSSES
    planes, inverter_kw = panel_setup(hass, conf)

    async def meteo() -> dict[str, float]:
        return await open_meteo.watts(planes, inverter_kw, losses)

    if source == "open_meteo":
        return await meteo() or await _forecast_solar_watts(hass)
    fs = await _forecast_solar_watts(hass)
    if source == "average":
        return blend(fs, await meteo())
    return fs or await meteo()
