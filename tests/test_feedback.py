from urllib.parse import parse_qs, urlparse

from custom_components.axos_energy.feedback import issue_url, message, mismatches
from tests.test_guess import HOME

GOOD = {"price_entity": "sensor.nordpool_kwh_se3_sek_3_10_025",
        "soc_entity": "sensor.foxess_modbus_battery_soc_1",
        "load_power_entity": "sensor.foxess_modbus_load_power",
        "solar_power_entity": "sensor.foxess_modbus_foxess_modbus_pv_power_foxess_modbus"}


def test_no_notification_when_user_accepts_the_guess():
    assert mismatches(GOOD, HOME) == {}


def test_reports_only_the_fields_user_changed():
    conf = {**GOOD, "load_power_entity": "sensor.my_own_meter"}
    diff = mismatches(conf, HOME)
    assert diff == {"load_power_entity": ("sensor.my_own_meter", "sensor.foxess_modbus_load_power")}


def test_issue_url_is_prefilled_and_contains_no_values_or_keys():
    conf = {**GOOD, "load_power_entity": "sensor.my_own_meter", "inverter": "foxess_modbus", "api_key": "hemlig"}
    url = issue_url(conf, mismatches(conf, HOME))
    parsed = urlparse(url)
    assert parsed.path.endswith("/issues/new")
    body = parse_qs(parsed.query)["body"][0]
    assert "sensor.my_own_meter" in body and "sensor.foxess_modbus_load_power" in body
    assert "hemlig" not in body and "api_key" not in body


def test_message_links_to_the_issue():
    diff = {"load_power_entity": ("sensor.a", None)}
    text = message(diff, "https://example.test/x")
    assert "https://example.test/x" in text and "ingen gissning" in text


def test_welcome_text_says_nothing_is_sent_automatically_and_asks_for_help():
    text = message({})
    assert "Inget skickas automatiskt" in text and "Ladda ner diagnostikdata" in text
    assert "Hjälp oss" in text and "skuggläge" in text
    assert "valde andra sensorer" not in text  # ingen avvikelse att visa


def test_issue_url_reports_the_version_from_manifest():
    import json
    from pathlib import Path
    manifest = json.loads((Path(__file__).parent.parent / "custom_components" / "axos_energy" / "manifest.json").read_text())
    conf = {"inverter": "foxess_modbus", "soc_entity": "sensor.x"}
    from urllib.parse import unquote
    assert manifest["version"] in unquote(issue_url(conf, {"soc_entity": ("sensor.x", "sensor.y")}))
