"""Priskällorna: varje integration läses i sitt eget format (taget ur integrationens källkod) och blir kvartar."""
from datetime import datetime, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.helpers import entity_registry as er

from custom_components.axos_energy import price_sources as ps
from custom_components.axos_energy.core import planner

UTC = timezone.utc


def reg(hass, platform, object_id, unique_id, state="1", **attrs):
    domain = object_id.split(".")[0]
    ent = er.async_get(hass).async_get_or_create(domain, platform, unique_id, suggested_object_id=object_id.split(".")[1])
    hass.states.async_set(ent.entity_id, state, attrs)
    return ent.entity_id


def day_start(hass, days=0):
    from homeassistant.util import dt as dt_util
    local = dt_util.as_local(dt_util.utcnow()).replace(hour=0, minute=0, second=0, microsecond=0)
    return local + timedelta(days=days)


def hours(hass, n=48, value=lambda i: 0.1 * (i % 24)):
    s = day_start(hass)
    return [(s + timedelta(hours=i), value(i)) for i in range(n)]


async def read(hass, eid, vat=1.25):
    from homeassistant.util import dt as dt_util
    return await ps.async_read(hass, eid, vat, dt_util.as_local(dt_util.utcnow()))


async def test_epex_spot_market_price_without_vat(hass: HomeAssistant):
    data = [{"start_time": t.isoformat(), "end_time": (t + timedelta(hours=1)).isoformat(), "price_per_kwh": v}
            for t, v in hours(hass)]
    eid = reg(hass, "epex_spot", "sensor.epex_spot_data_market_price", "abc_MarketPrice",
              unit_of_measurement="€/kWh", data=data)
    got = await read(hass, eid)
    assert got.source == "EPEX Spot" and got.currency == "EUR" and got.kind == ps.INC_VAT
    assert len(got.today) == 96 and len(got.tomorrow) == 96          # timpriser blir kvartar
    assert got.today[4]["value"] == pytest.approx(0.1 * 1.25)        # momsen läggs på (källan är utan moms)


async def test_entsoe_prices_today_and_tomorrow_without_end_times(hass: HomeAssistant):
    s = day_start(hass)
    items = [{"time": str(s + timedelta(minutes=15 * i)), "price": 0.05} for i in range(96)]
    tom = [{"time": str(s + timedelta(days=1, minutes=15 * i)), "price": 0.07} for i in range(96)]
    eid = reg(hass, "entsoe", "sensor.average_electricity_price_today", "x_avg_price",
              unit_of_measurement="EUR/kWh", prices_today=items, prices_tomorrow=tom)
    got = await read(hass, eid, vat=1.0)
    assert got.currency == "EUR" and len(got.today) == 96 and len(got.tomorrow) == 96
    assert got.tomorrow[0]["value"] == pytest.approx(0.07)


async def test_entsoe_mwh_unit_is_scaled(hass: HomeAssistant):
    s = day_start(hass)
    eid = reg(hass, "entsoe", "sensor.entsoe_avg", "y_avg_price", unit_of_measurement="EUR/MWh",
              prices_today=[{"time": str(s + timedelta(hours=i)), "price": 80.0} for i in range(24)])
    got = await read(hass, eid, vat=1.0)
    assert got.today[0]["value"] == pytest.approx(0.08)


async def test_nordpool_hacs_cents_and_currency(hass: HomeAssistant):
    s = day_start(hass)
    raw = [{"start": s + timedelta(hours=i), "end": s + timedelta(hours=i + 1), "value": 50.0} for i in range(24)]
    eid = reg(hass, "nordpool", "sensor.nordpool_kwh_se3_sek", "np_hacs", unit_of_measurement="öre/kWh",
              raw_today=raw, raw_tomorrow=[], unit="kWh", currency="SEK", price_in_cents=True, region="SE3")
    got = await read(hass, eid)
    assert got.currency == "SEK" and got.today[0]["value"] == pytest.approx(0.5)    # öre → kronor, redan med moms


async def test_energi_data_service_ore(hass: HomeAssistant):
    s = day_start(hass)
    raw = [{"hour": s + timedelta(minutes=15 * i), "price": 150.0} for i in range(96)]
    eid = reg(hass, "energidataservice", "sensor.energi_data_service", "eds", unit_of_measurement="øre/kWh",
              raw_today=raw, raw_tomorrow=None, currency="DKK", unit="kWh", use_cent=True)
    got = await read(hass, eid)
    assert got.currency == "DKK" and len(got.today) == 96 and got.today[0]["value"] == pytest.approx(1.5)


async def test_frank_energie_market(hass: HomeAssistant):
    prices = [{"from": t, "till": t + timedelta(hours=1), "price": 0.12} for t, _ in hours(hass, 24)]
    eid = reg(hass, "frank_energie", "sensor.current_electricity_market_price", "fe_elec_market",
              unit_of_measurement="€/kWh", prices=prices)
    got = await read(hass, eid, vat=1.21)
    assert got.currency == "EUR" and got.today[0]["value"] == pytest.approx(0.12 * 1.21)


async def test_omie_hours_in_mwh(hass: HomeAssistant):
    today = {t: 90.0 for t, _ in hours(hass, 24)}
    eid = reg(hass, "omie", "sensor.omie_spot_price_es", "omie_spot_price_es", unit_of_measurement="EUR/MWh",
              today_hours=today, tomorrow_hours=None)
    got = await read(hass, eid, vat=1.0)
    assert got.today[0]["value"] == pytest.approx(0.09)


async def test_amber_all_in_with_feed_in(hass: HomeAssistant):
    def fc(v):
        return [{"start_time": t.isoformat(), "end_time": (t + timedelta(minutes=30)).isoformat(), "per_kwh": v}
                for t in (day_start(hass) + timedelta(minutes=30 * i) for i in range(48))]
    eid = reg(hass, "amberelectric", "sensor.home_general_forecast", "amb_general_forecasts",
              unit_of_measurement="$/kWh", forecasts=fc(0.30))
    reg(hass, "amberelectric", "sensor.home_feed_in_forecast", "amb_feed_in_forecasts",
        unit_of_measurement="$/kWh", forecasts=fc(0.05))
    got = await read(hass, eid)
    assert got.kind == ps.ALL_IN and got.currency == "AUD"
    live = got.as_live()
    assert live["today"][0]["value"] == pytest.approx(0.30) and live["today"][0]["sell"] == pytest.approx(0.05)
    cfg = {**planner.DEFAULTS, "price_all_in": 1.0}
    assert planner.buy_price(0.30, cfg) == pytest.approx(0.30)       # hela priset: inget läggs på


async def test_octopus_current_and_next_day_events(hass: HomeAssistant):
    def rates(day):
        s = day_start(hass, day)
        return [{"start": (s + timedelta(minutes=30 * i)).isoformat(),
                 "end": (s + timedelta(minutes=30 * (i + 1))).isoformat(), "value_inc_vat": 0.2} for i in range(48)]
    base = "event.octopus_energy_electricity_123_456"
    eid = reg(hass, "octopus_energy", f"{base}_current_day_rates", "o1", rates=rates(0))
    reg(hass, "octopus_energy", f"{base}_next_day_rates", "o2", rates=rates(1))
    got = await read(hass, eid)
    assert got.kind == ps.ALL_IN and got.currency == "GBP" and len(got.today) == 96 and len(got.tomorrow) == 96
    assert got.sell_today is None                                     # ingen exporttariff: försäljning räknas som 0
    assert planner.sell_price(0.2, {**planner.DEFAULTS, "price_all_in": 1.0}) == 0.0


async def test_tibber_service(hass: HomeAssistant):
    s = day_start(hass)

    async def handler(call):
        return {"prices": {"Hemma": [{"start_time": (s + timedelta(minutes=15 * i)).isoformat(), "price": 1.1}
                                     for i in range(192)]}}
    hass.services.async_register("tibber", "get_prices", handler, supports_response=SupportsResponse.ONLY)
    eid = reg(hass, "tibber", "sensor.electricity_price_hemma", "tib", unit_of_measurement="SEK/kWh")
    got = await read(hass, eid)
    assert got.currency == "SEK" and len(got.today) == 96 and len(got.tomorrow) == 96
    assert got.today[0]["value"] == pytest.approx(1.1)                # Tibbers totalpris har redan moms


async def test_energyzero_service_without_vat(hass: HomeAssistant):
    calls = []

    async def handler(call):
        calls.append(dict(call.data))
        return {"prices": [{"timestamp": str(t), "price": 0.1} for t, _ in hours(hass, 48)]}
    hass.services.async_register("energyzero", "get_energy_prices", handler, supports_response=SupportsResponse.ONLY)
    eid = reg(hass, "energyzero", "sensor.energyzero_today_energy_current_hour_price", "ez")
    got = await read(hass, eid, vat=1.21)
    assert calls and calls[0]["incl_vat"] is False
    assert got.today[0]["value"] == pytest.approx(0.121)


async def test_pvpc_hourly_attributes(hass: HomeAssistant):
    attrs = {f"price_{h:02d}h": 0.2 for h in range(24)}
    eid = reg(hass, "pvpc_hourly_pricing", "sensor.esios_pvpc", "pvpc", unit_of_measurement="€/kWh", **attrs)
    got = await read(hass, eid, vat=1.0)
    assert got.today and all(r["value"] == pytest.approx(0.2) for r in got.today)


async def test_broken_rows_are_skipped_not_fatal(hass: HomeAssistant):
    s = day_start(hass)
    data = [{"start_time": "kaputt", "end_time": None, "price_per_kwh": 1}, None,
            {"start_time": s.isoformat(), "end_time": (s + timedelta(hours=1)).isoformat(), "price_per_kwh": "nan"},
            {"start_time": s.isoformat(), "end_time": (s + timedelta(hours=1)).isoformat(), "price_per_kwh": 0.1}]
    eid = reg(hass, "epex_spot", "sensor.epex_market", "z_MarketPrice", unit_of_measurement="€/kWh", data=data)
    got = await read(hass, eid, vat=1.0)
    assert len(got.today) == 4


async def test_unknown_unit_gives_no_rows_instead_of_a_guess():
    assert ps.per_kwh_factor("EUR/kWh") == (1.0, "EUR")
    assert ps.per_kwh_factor("öre/kWh") == (0.01, "SEK")
    assert ps.per_kwh_factor("ct/kWh") == (0.01, "EUR")
    assert ps.per_kwh_factor("£/MWh") == (0.001, "GBP")
    assert ps.per_kwh_factor("kW") == (None, None)


async def test_discover_lists_installed_sources_best_first(hass: HomeAssistant):
    reg(hass, "epex_spot", "sensor.epex_market_price", "q_MarketPrice", unit_of_measurement="€/kWh", data=[])
    reg(hass, "entsoe", "sensor.entsoe_average", "q_avg_price", unit_of_measurement="EUR/kWh", prices_today=[])
    found = ps.discover(hass)
    assert [label for _, label in found] == ["EPEX Spot", "ENTSO-E"]


async def test_currency_mismatch_stops_planning_with_clear_text(hass: HomeAssistant):
    from custom_components.axos_energy.coordinator import AxosCoordinator
    hass.config.currency = "SEK"
    fake = type("C", (), {"hass": hass})()
    with pytest.raises(ValueError, match="EUR"):
        AxosCoordinator._check_currency(fake, ps.PriceData(currency="EUR", source="EPEX Spot"))
    AxosCoordinator._check_currency(fake, ps.PriceData(currency="SEK", source="Tibber"))
