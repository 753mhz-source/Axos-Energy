"""Priser från båda Nord Pool-integrationerna, och rader av alla tänkbara former."""
from datetime import date, datetime, timedelta, timezone

import pytest
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.prices import (CorePriceSource, core_nordpool_entry, guess_core_price,
                                                  to_quarters)
from tests.test_integration import DATA


def test_hourly_rows_become_quarters():
    rows = to_quarters([{"start": "2026-12-17T10:00:00+01:00", "end": "2026-12-17T11:00:00+01:00", "value": 1.5}])
    assert len(rows) == 4 and {r["value"] for r in rows} == {1.5}
    assert rows[1]["start"] == "2026-12-17T10:15:00+01:00"


def test_quarter_rows_are_kept_and_garbage_is_skipped():
    good = {"start": "2026-12-17T10:00:00+01:00", "end": "2026-12-17T10:15:00+01:00", "value": 1.0}
    rows = to_quarters([good, None, "x", {"start": "nej", "value": 1}, {"start": "2026-12-17T10:15:00+01:00"},
                        {"start": "2026-12-17T10:30:00+01:00", "value": float("nan")},
                        {"start": "2026-12-17T10:45:00", "value": 1.0},               # saknar tidszon
                        {"start": "2026-12-17T11:00:00+01:00", "end": "2026-12-17T11:07:00+01:00", "value": 2.0},
                        {"start": "2026-12-17T11:15:00+01:00", "value": 2.5}])        # saknar slut: en kvart
    assert [r["value"] for r in rows] == [1.0, 2.0, 2.5]


def test_not_a_list_gives_empty():
    assert to_quarters(None) == [] and to_quarters("x") == [] and to_quarters({"a": 1}) == []


def _fake_core(hass: HomeAssistant, tomorrow_available: bool, area="SE3"):
    nordpool = MockConfigEntry(domain="nordpool", data={"areas": [area]})
    nordpool.add_to_hass(hass)
    reg = er.async_get(hass)
    reg.async_get_or_create("sensor", "nordpool", "x1", suggested_object_id="nord_pool_se3_current_price",
                            config_entry=nordpool)
    calls = []

    async def handler(call: ServiceCall):
        day = date.fromisoformat(str(call.data["date"]))
        calls.append(day)
        if day != dt_util.now().date() and not tomorrow_available:
            raise HomeAssistantError("inga priser än")
        # Som riktiga Nord Pool: leveransdygnet räknas i CET (svensk tid), även över sommartidsskiftet.
        from zoneinfo import ZoneInfo
        cet = ZoneInfo("Europe/Stockholm")
        start = datetime(day.year, day.month, day.day, tzinfo=cet).astimezone(timezone.utc)
        nxt = day + timedelta(days=1)
        hours = round((datetime(nxt.year, nxt.month, nxt.day, tzinfo=cet).astimezone(timezone.utc) - start)
                      .total_seconds() / 3600)
        return {area: [{"start": (start + timedelta(hours=h)).isoformat(),
                        "end": (start + timedelta(hours=h + 1)).isoformat(), "price": 400.0 + 100 * (h % 3)}
                       for h in range(hours)]}

    hass.services.async_register("nordpool", "get_prices_for_date", handler, supports_response=SupportsResponse.ONLY)
    return "sensor.nord_pool_se3_current_price", calls


async def test_detects_and_guesses_core_integration(hass: HomeAssistant):
    entity, _ = _fake_core(hass, True)
    assert guess_core_price(hass) == entity
    found = core_nordpool_entry(hass, entity)
    assert found and found[1] == "SE3"
    assert core_nordpool_entry(hass, "sensor.nagot_annat") is None and core_nordpool_entry(hass, None) is None


async def test_core_prices_are_converted_to_sek_kwh_with_vat(hass: HomeAssistant):
    entity, calls = _fake_core(hass, True)
    source = CorePriceSource(hass)
    got = await source.get(entity, 1.25, datetime.now().astimezone())
    assert len(got["today"]) == 96 and len(got["tomorrow"]) == 96          # timmar blev kvartar
    assert {round(r["value"], 4) for r in got["today"]} == {0.5, 0.625, 0.75}   # 400/1000*1,25 osv
    await source.get(entity, 1.25, datetime.now().astimezone())
    assert len(calls) == 2                                                  # dagens och morgondagens, inte fler (cache)


async def test_tomorrow_missing_is_fine_and_retried(hass: HomeAssistant):
    entity, calls = _fake_core(hass, False)
    source = CorePriceSource(hass)
    now = datetime.now().astimezone()
    got = await source.get(entity, 1.25, now)
    assert got["tomorrow"] == [] and len(got["today"]) == 96
    await source.get(entity, 1.25, now + timedelta(minutes=5))
    assert len(calls) == 2                                                  # inte igen inom 15 minuter
    await source.get(entity, 1.25, now + timedelta(minutes=16))
    assert len(calls) == 3


async def test_core_price_failure_for_today_is_an_error_not_a_crash(hass: HomeAssistant):
    entity, _ = _fake_core(hass, True)

    async def broken(call):
        raise HomeAssistantError("nere")
    hass.services.async_remove("nordpool", "get_prices_for_date")
    hass.services.async_register("nordpool", "get_prices_for_date", broken, supports_response=SupportsResponse.ONLY)
    with pytest.raises(ValueError):
        await CorePriceSource(hass).get(entity, 1.25, datetime.now().astimezone())


async def test_whole_integration_plans_with_core_nordpool(hass: HomeAssistant):
    entity, _ = _fake_core(hass, True)
    hass.states.async_set(entity, "0.5", {"unit_of_measurement": "SEK/kWh"})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data={**DATA, "price_entity": entity})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.axos_batteriplan")
    assert state is not None and state.state in ("grid_charge", "self_use", "hold", "feed_in")
    assert len(state.attributes["slots"]) >= 48


async def test_hourly_prices_from_the_hacs_sensor_also_work(hass: HomeAssistant):
    now = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
    rows = [{"start": (now + timedelta(hours=h)).isoformat(), "end": (now + timedelta(hours=h + 1)).isoformat(),
             "value": 1.0 + h % 4} for h in range(30)]
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:12], "raw_tomorrow": rows[12:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(hass.states.get("sensor.axos_batteriplan").attributes["slots"]) >= 100   # timmar blev kvartar


async def test_missing_forecast_solar_is_told_once(hass: HomeAssistant):
    from homeassistant.components import persistent_notification
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": [], "raw_tomorrow": []})
    rows = __import__("tests.test_integration", fromlist=["price_rows"]).price_rows()
    hass.states.async_set("sensor.nordpool", "1.0", {"raw_today": rows[:48], "raw_tomorrow": rows[48:]})
    hass.states.async_set("sensor.battery_soc", "50", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.house_load", "800", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_power", "0", {"unit_of_measurement": "W"})
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert "axos_energy_no_solar_forecast" in persistent_notification._async_get_or_create_notifications(hass)
