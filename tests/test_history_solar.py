from datetime import datetime, timedelta, timezone

from custom_components.axos_energy.history import rows_from_statistics
from custom_components.axos_energy.solar import observation, parse_forecast_response

T0 = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc).timestamp()


def test_statistics_become_load_rows_in_kw():
    stats = {"sensor.load": [{"start": T0 + 3600 * i, "mean": 1.0 + i} for i in range(3)]}
    rows = rows_from_statistics(stats, "sensor.load")
    assert [r["load_kw"] for r in rows] == [1.0, 2.0, 3.0]
    assert datetime.fromisoformat(rows[0]["start"]).utcoffset() is not None  # tidszonsmedveten, lokal tid


def test_ev_power_is_subtracted_and_never_negative():
    stats = {"sensor.load": [{"start": T0, "mean": 8.0}, {"start": T0 + 3600, "mean": 1.0}],
             "sensor.ev": [{"start": T0, "mean": 7.0}, {"start": T0 + 3600, "mean": 2.0}]}
    rows = rows_from_statistics(stats, "sensor.load", "sensor.ev")
    assert [r["load_kw"] for r in rows] == [1.0]  # andra raden skulle bli negativ och hoppas över


def test_rows_without_mean_are_skipped():
    stats = {"sensor.load": [{"start": T0, "mean": None}, {"start": T0 + 3600, "mean": 2.0}]}
    assert len(rows_from_statistics(stats, "sensor.load")) == 1


def test_parse_forecast_response_handles_nested_and_plain():
    watts = {"2026-12-14T10:00:00+01:00": 1500}
    assert parse_forecast_response({"watts": watts}) == watts
    assert parse_forecast_response({"context": {}, "response": {"watts": watts}}) == watts
    assert parse_forecast_response(None) == {}
    assert parse_forecast_response({"foo": 1}) == {}


def test_observation_pairs_forecast_with_actual():
    now = datetime(2026, 12, 14, 10, 7, tzinfo=timezone(timedelta(hours=1)))
    watts = {"2026-12-14T10:00:00+01:00": 2000, "2026-12-14T11:00:00+01:00": 2000}
    obs = observation(now, watts, 1.5)
    assert obs["forecast_kw"] == 2.0 and obs["actual_kw"] == 1.5
    assert obs["start"].startswith("2026-12-14T10:00")


def test_observation_needs_both_forecast_and_actual():
    now = datetime(2026, 12, 14, 10, 7, tzinfo=timezone(timedelta(hours=1)))
    assert observation(now, {}, 1.0) is None
    assert observation(now, {"2026-12-14T10:00:00+01:00": 1000}, None) is None
