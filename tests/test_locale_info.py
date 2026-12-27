"""Land, elområde, moms och priskälla räknas fram ur Home Assistant (förslag som användaren kan ändra)."""
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.axos_energy import locale_info as li


@pytest.mark.parametrize("city,country,lat,lon,zone", [
    ("Luleå", "SE", 65.58, 22.15, "SE1"), ("Skellefteå", "SE", 64.75, 20.95, "SE2"), ("Sundsvall", "SE", 62.39, 17.31, "SE2"),
    ("Stockholm", "SE", 59.33, 18.07, "SE3"), ("Göteborg", "SE", 57.71, 11.97, "SE3"), ("Jönköping", "SE", 57.78, 14.16, "SE3"),
    ("Malmö", "SE", 55.60, 13.00, "SE4"), ("Kalmar", "SE", 56.66, 16.36, "SE4"), ("Växjö", "SE", 56.88, 14.81, "SE4"),
    ("Aarhus", "DK", 56.16, 10.20, "DK1"), ("Odense", "DK", 55.40, 10.39, "DK1"), ("København", "DK", 55.68, 12.57, "DK2"),
    ("Oslo", "NO", 59.91, 10.75, "NO1"), ("Kristiansand", "NO", 58.15, 8.00, "NO2"), ("Stavanger", "NO", 58.97, 5.73, "NO2"),
    ("Bergen", "NO", 60.39, 5.32, "NO5"), ("Trondheim", "NO", 63.43, 10.39, "NO3"), ("Tromsø", "NO", 69.65, 18.96, "NO4"),
    ("Milano", "IT", 45.46, 9.19, "NORD"), ("Firenze", "IT", 43.77, 11.25, "CNOR"), ("Roma", "IT", 41.90, 12.50, "CSUD"),
    ("Napoli", "IT", 40.85, 14.27, "SUD"), ("Palermo", "IT", 38.12, 13.36, "SICI"), ("Cagliari", "IT", 39.22, 9.12, "SARD"),
    ("Berlin", "DE", 52.52, 13.40, "DE-LU"), ("Amsterdam", "NL", 52.37, 4.90, "NL"), ("Helsinki", "FI", 60.17, 24.94, "FI"),
])
def test_bidding_zone_from_coordinates(city, country, lat, lon, zone):
    assert li.bidding_zone(country, lat, lon) == zone, city


async def test_detect_reads_home_assistant(hass: HomeAssistant):
    hass.config.country, hass.config.currency = "DE", "EUR"
    hass.config.latitude, hass.config.longitude = 52.52, 13.40
    loc = li.detect(hass)
    assert (loc.country, loc.currency, loc.zone, loc.vat) == ("DE", "EUR", "DE-LU", 1.19)
    assert "EPEX Spot" in loc.sources and not loc.swedish
    assert li.defaults(loc)["energy_tax_inc_vat_sek_kwh"] == 0.0      # svensk energiskatt föreslås inte i Tyskland
    assert li.money_unit(loc.currency) == "EUR/kWh"


async def test_detect_falls_back_to_time_zone_and_keeps_swedish_defaults(hass: HomeAssistant):
    hass.config.country = None
    await hass.config.async_update(time_zone="Europe/Stockholm")
    hass.config.currency = "SEK"
    hass.config.latitude, hass.config.longitude = 55.6, 13.0
    loc = li.detect(hass)
    assert (loc.country, loc.zone) == ("SE", "SE4")
    assert li.defaults(loc) == {"vat_multiplier": 1.25, "energy_tax_inc_vat_sek_kwh": 0.45}
    assert li.money_unit("SEK") == "kr/kWh"


async def test_pick_price_entity_prefers_the_home_zone(hass: HomeAssistant):
    reg = er.async_get(hass)
    for zone in ("se3", "se4"):
        ent = reg.async_get_or_create("sensor", "nordpool", f"hacs_{zone}", suggested_object_id=f"nordpool_kwh_{zone}_sek")
        hass.states.async_set(ent.entity_id, "1", {"raw_today": [], "region": zone.upper(), "currency": "SEK"})
    loc = li.Locale("SE", "SEK", "Europe/Stockholm", "SE4", 1.25, [])
    assert li.pick_price_entity(hass, loc) == "sensor.nordpool_kwh_se4_sek"


def test_dashboard_units_follow_the_currency():
    from custom_components.axos_energy.dashboard import build_full_config, money_text
    assert money_text("45 öre/kWh · 12 kr", "EUR") == "45 ct/kWh · 12 €"
    assert money_text("45 öre/kWh · 12 kr", "SEK") == "45 öre/kWh · 12 kr"
    assert money_text("krona kraft", "GBP") == "krona kraft"          # bara hela ord
    import json
    eur = json.dumps(build_full_config({}, {}, None, None, "EUR"), ensure_ascii=False)
    sek = json.dumps(build_full_config({}, {}, None, None, "SEK"), ensure_ascii=False)
    assert '"unit": "kr"' in sek and '"unit": "€"' in eur and '"unit": "kr"' not in eur


def test_energy_tax_defaults_and_hints():
    from custom_components.axos_energy.locale_info import Locale, defaults, tax_hint
    south = Locale("SE", "SEK", "Europe/Stockholm", "SE3", 1.25, [], 59.3)
    north = Locale("SE", "SEK", "Europe/Stockholm", "SE1", 1.25, [], 65.6)
    middle = Locale("SE", "SEK", "Europe/Stockholm", "SE2", 1.25, [], 62.4)
    eur = Locale("SE", "EUR", "Europe/Stockholm", "SE3", 1.25, [], 59.3)
    de = Locale("DE", "EUR", "Europe/Berlin", "DE-LU", 1.19, [], 52.5)
    assert defaults(south)["energy_tax_inc_vat_sek_kwh"] == 0.45
    assert defaults(north)["energy_tax_inc_vat_sek_kwh"] == 0.33
    assert defaults(middle)["energy_tax_inc_vat_sek_kwh"] == 0.45 and "12 öre" in tax_hint(middle)
    assert defaults(eur)["energy_tax_inc_vat_sek_kwh"] == 0.0
    assert defaults(de)["energy_tax_inc_vat_sek_kwh"] == 0.0 and "not prefilled" in tax_hint(de, "en")


def test_currency_change_clears_stored_money():
    from custom_components.axos_energy.core.energy_day import EnergyDay
    e = EnergyDay(currency="SEK")
    e.today["buy_sek"], e.today["import_kwh"] = 12.0, 30.0
    e.months["2026-11"] = {"buy_sek": 400.0, "import_kwh": 900.0}
    e2 = EnergyDay.from_dict(e.to_dict())
    e2.set_currency("EUR")
    assert e2.today["buy_sek"] == 0 and e2.today["import_kwh"] == 30.0 and e2.months["2026-11"]["buy_sek"] == 0
    e3 = EnergyDay.from_dict(e.to_dict()); e3.set_currency("SEK")
    assert e3.today["buy_sek"] == 12.0


def test_default_wear_follows_currency():
    from custom_components.axos_energy.core.money import default_wear
    assert default_wear("SEK") == 0.25 and 0.02 <= default_wear("EUR") <= 0.025 and default_wear("HUF") > 5


def test_price_times_become_local_for_the_load_forecast(tmp_path):
    """Samma ögonblick i UTC eller lokal tid ger samma lastprognos (klockslaget räknas i hemmets tid)."""
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from custom_components.axos_energy.core import planner
    tz = ZoneInfo("Europe/Berlin")
    t = datetime(2026, 7, 8, 8, 0, tzinfo=tz)
    history = []
    for d in range(1, 29):
        a = (t - timedelta(days=d)).replace(hour=8)
        history += [{"start": a.isoformat(), "load_kw": 6}, {"start": a.replace(hour=6).isoformat(), "load_kw": 0.5}]
    out = []
    for start in (t, t.astimezone(timezone.utc)):
        live = {"mode": "simulation", "control_writes_enabled": False, "time_zone": "Europe/Berlin",
                "measurements": {"soc_pct": 50, "load_kw": 6},
                "prices": {"today": [{"start": start.isoformat(), "value": 0.2}], "tomorrow": []},
                "solar_forecast": {"watts": {}}}
        res = planner.build_simulation(live, history, [], tmp_path / "s.json", t, {"energy_tax_inc_vat_sek_kwh": 0})
        out.append(res["assumptions"]["load_forecast_kwh"])
    assert out[0] == out[1] == 1.5


def test_wear_and_peak_limits_follow_currency():
    from custom_components.axos_energy.validate import check_peak, check_wear
    from custom_components.axos_energy.core.money import default_wear, valid_currency
    assert check_wear({"degradation_sek_per_kwh": default_wear("HUF")}, "HUF") is None
    assert check_wear({"degradation_sek_per_kwh": 5}, "SEK") == "implausible_wear"
    peak = {"peak_enabled": True, "peak_price_kw": 2000, "peak_count": 3, "peak_start_h": 7, "peak_end_h": 19,
            "peak_months": ["1"]}
    assert check_peak(peak, "HUF") is None and check_peak(peak, "SEK") == "peak_price"
    assert valid_currency("eur") == "EUR" and valid_currency("ZZZ") is None
