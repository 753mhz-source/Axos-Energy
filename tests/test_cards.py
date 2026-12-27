"""AXOS egna dashboard-kort: filen följer med, är giltig JavaScript, och dashboarden använder bara kort som finns."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from homeassistant.core import HomeAssistant

from custom_components.axos_energy import _async_register_cards

ROOT = Path(__file__).parent.parent
JS = ROOT / "custom_components" / "axos_energy" / "frontend" / "axos-cards.js"
DASH = ROOT / "dashboard" / "axos-kort.yaml"


def test_the_cards_ship_with_the_integration():
    assert JS.exists() and JS.stat().st_size > 5000


@pytest.mark.skipif(shutil.which("node") is None, reason="node saknas")
def test_the_cards_are_valid_javascript():
    subprocess.run(["node", "--check", str(JS)], check=True)


def test_every_card_used_in_the_dashboard_is_defined():
    defined = set(re.findall(r'\["(axos-[a-z-]+)", Axos', JS.read_text(encoding="utf-8")))
    used = set(re.findall(r"custom:(axos-[a-z-]+)", DASH.read_text(encoding="utf-8")))
    assert used and used <= defined, used - defined


def test_the_dashboard_is_valid_yaml_and_every_view_has_the_menu():
    data = yaml.safe_load(DASH.read_text(encoding="utf-8"))
    for view in data["views"]:
        types = [c["type"] for c in view["cards"][0]["cards"]]
        assert types[0] == "custom:axos-header-card" and types[-1] == "custom:axos-nav-card", view["path"]
    paths = {v["path"] for v in data["views"]}
    nav = data["views"][0]["cards"][0]["cards"][-1]["items"]
    assert {i["path"] for i in nav} == paths


def test_the_cards_only_read_axos_entities_that_exist():
    js = JS.read_text(encoding="utf-8")
    used = set(re.findall(r'"((?:sensor|switch)\.axos_[a-z_]+)"', js))
    known = {"sensor.axos_batteriplan", "switch.axos_styr_batteriet", "sensor.axos_jamforelse", "sensor.axos_inlarda_varden"}
    assert used == known, used ^ known


def test_the_coffee_button_is_hidden_until_there_is_a_real_link():
    js = JS.read_text(encoding="utf-8")
    assert 'const AXOS_COFFEE_URL = "";' in js or re.search(
        r'const AXOS_COFFEE_URL = "https://(?:www\.buymeacoffee\.com|ko-fi\.com|github\.com/sponsors)/[A-Za-z0-9_-]+";', js)


async def test_without_the_web_interface_axos_starts_anyway(hass: HomeAssistant):
    await _async_register_cards(hass)                 # frontend är inte laddad i testmiljön: gör ingenting, kraschar inte
    assert not hass.data.get("axos_energy_cards")


def test_the_feedback_card_points_to_the_same_repo_as_the_integration():
    import json
    js = JS.read_text(encoding="utf-8")
    manifest = json.loads((ROOT / "custom_components" / "axos_energy" / "manifest.json").read_text())
    assert f'const AXOS_REPO_URL = "{manifest["documentation"]}";' in js
    assert '["axos-feedback-card", AxosFeedbackCard' in js


@pytest.mark.skipif(shutil.which("node") is None, reason="node saknas")
def test_the_feedback_links_carry_only_the_versions(tmp_path):
    js = JS.read_text(encoding="utf-8")
    start, end = js.index("const FEEDBACK = ["), js.index("class AxosFeedbackCard")
    script = tmp_path / "f.mjs"
    script.write_text('const C = {cyan:"", yellow:"", orange:""}; const AXOS_VERSION = "9.9.9"; '
                      'const AXOS_REPO_URL = "https://example.org/r"; const st = () => null;\n' + js[start:end] +
                      '\nconsole.log(FEEDBACK.map((f) => feedbackUrl(f, {config: {version: "2026.12.2"}})).join("\\n"));')
    out = subprocess.run(["node", str(script)], check=True, capture_output=True, text=True).stdout.split("\n")
    from urllib.parse import parse_qs, urlparse
    for url in filter(None, out):
        q = parse_qs(urlparse(url).query)
        assert url.startswith("https://example.org/r/issues/new?")
        assert q["title"][0] in ("Fråga: ", "Idé: ", "Fel: ")
        assert "AXOS Energy 9.9.9 · Home Assistant 2026.12.2" in q["body"][0]
        assert "sensor." not in q["body"][0]


@pytest.mark.skipif(shutil.which("node") is None, reason="node saknas")
def test_cards_follow_the_language_and_leave_markup_alone(tmp_path):
    js = JS.read_text(encoding="utf-8")
    start, end = js.index("const AXOS_LANGS = ["), js.index("function st(hass, id)")
    book = (JS.parent / "i18n" / "en.json").read_text(encoding="utf-8")
    script = tmp_path / "l.mjs"
    script.write_text("globalThis.localStorage = {getItem: () => null, setItem: () => {}};\n"
                      "globalThis.window = globalThis; globalThis.CustomEvent = class {}; globalThis.dispatchEvent = () => {};\n"
                      "globalThis.document = {querySelector: () => null}; globalThis.fetch = () => new Promise(() => {});\n"
                      "const AXOS_VERSION = 't';\n" + js[start:end] + r'''
const P = (lang, country) => JSON.stringify(axosPair({locale: {language: lang}, config: {country}}));
console.log(P("sv", "SE"), P("de", "DE"), P("en", "DE"), P("en", "US"), P("en", "XX"), P("pt-BR", "BR"), P("xx", "SE"));
AXOS_BOOKS.en = axosCompile(''' + book + r''');
const html = '<div class="card"><h2>Planen</h2><span style="color:red">Laddar från nätet (imorgon)</span><td class="dim">Elpris nu</td><div>Dag</div><i>Avdrag</i></div>';
AXOS_LANG = "sv"; console.log(translateHtml(html));
AXOS_LANG = "en"; console.log(translateHtml(html));
''')
    out = subprocess.run(["node", str(script)], check=True, capture_output=True, text=True).stdout.split("\n")
    assert out[0] == '["sv","en"] ["de","en"] ["en","de"] ["en",null] ["en",null] ["pt-BR","en"] ["en","sv"]'
    assert "Planen" in out[1] and "Laddar från nätet" in out[1]                  # svenska: orört
    en = out[2]
    assert "<h2>The plan</h2>" in en and "Charging from the grid (tomorrow)" in en and "Price now" in en
    assert '<span style="color:red">' in en and "<div>Day</div>" in en and "<i>Avdrag</i>" in en    # hela ord


def test_the_header_has_a_language_flag():
    js = JS.read_text(encoding="utf-8")
    assert 'class="flag"' in js and "setAxosLang(" in js and "🇸🇪" in js and "🇬🇧" in js and "AXOS_COUNTRY_LANG" in js


def test_dashboard_cards_ship_with_the_integration():
    """3.8.0: korten som dashboarden byggs av och diagrammotorn följer med, med licenstexterna."""
    import json
    front = JS.parent
    dash = (front / "axos-dash.js").read_text(encoding="utf-8")
    for name in ("axos-tile-card", "axos-graph-card", "axos-style-card"):
        assert f'"{name}"' in dash
    head = (front / "vendor" / "apexcharts.min.js").read_text(encoding="utf-8")[:200]
    assert "ApexCharts v3.50.0" in head and "MIT" in head
    assert "MIT" in (front / "vendor" / "apexcharts.LICENSE").read_text()
    assert "MIT" in (front / "vendor" / "apexcharts-card.LICENSE").read_text()
    if shutil.which("node"):
        subprocess.run(["node", "--check", str(front / "axos-dash.js")], check=True)
