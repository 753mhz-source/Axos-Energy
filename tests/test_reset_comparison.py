"""Knappen "Nollställ jämförelse": rensar bara jämförelsen, frågar först i kortet, och finns på alla språk."""
import json
from datetime import timedelta
from pathlib import Path

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.axos_energy.const import DOMAIN
from custom_components.axos_energy.core.comparison import ComparisonEngine
from tests.test_comparison import DATA, P, _states, run, win

ROOT = Path(__file__).parent.parent / "custom_components" / "axos_energy"


def test_reset_starts_over_from_now_and_keeps_currency():
    e = ComparisonEngine()
    e.state["currency"] = "SEK"
    end = run(e, 3, load=2.0)
    assert win(e, end)["hours"] > 2.5
    e.reset()
    assert e.dirty and e.state["days"] == {} and e.state["soc"] == {} and e.state["currency"] == "SEK"
    end2 = run(e, 1, load=2.0, start=end, soc=70.0)
    w = win(e, end2)
    assert 0.9 < w["hours"] < 1.05                          # bara tiden efter nollställningen räknas
    assert abs(w["systems"]["self_use"]["soc_pct"] - 70.0) < 25   # startar från batteriets nivå då


async def test_button_resets_only_the_comparison(hass: HomeAssistant) -> None:
    _states(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=DATA)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    c = hass.data[DOMAIN][entry.entry_id]
    from datetime import datetime
    now = datetime.now().astimezone()
    for i in range(1, 6):
        c._comparison_tick(now + timedelta(minutes=i))
    assert c.comparison.state["days"]
    learned_before = c.model.capacity.effective_kwh
    btn = next(s.entity_id for s in hass.states.async_all("button") if "nollstall" in s.entity_id)
    await hass.services.async_call("button", "press", {"entity_id": btn}, blocking=True)
    assert c.comparison.state["days"] == {} and c.model.capacity.effective_kwh == learned_before


def test_every_language_has_the_reset_phrases_and_the_card_asks_first():
    keys = ["Nollställ jämförelsen", "Är du säker?", "Avbryt", "Ja, nollställ"]
    for f in (ROOT / "frontend" / "i18n").glob("*.json"):
        book = json.loads(f.read_text(encoding="utf-8"))
        assert all(book.get(k, "").strip() for k in keys), f.name
    js = (ROOT / "frontend" / "axos-cards.js").read_text(encoding="utf-8")
    assert "Är du säker?" in js and 'data-r="yes"' in js
    dash = (ROOT / "dashboard_full.yaml").read_text(encoding="utf-8")
    assert "callService('button', 'press'" in dash and "Är du säker?" in dash and "AXT_U_reset_comparison" in dash
    assert "hold_action" not in dash                         # hålla inne fungerade inte överallt
    assert "axos_alla_jamforelse\n" not in dash.split("views:")[-1]   # dubbelkortet borta ur vyerna


def test_every_graph_can_be_enlarged():
    dash = (ROOT / "dashboard_full.yaml").read_text(encoding="utf-8")
    import yaml
    d = yaml.safe_load(dash)
    graphs = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("type") == "custom:apexcharts-card":
                graphs.append(o)
            [walk(v) for v in o.values()]
        elif isinstance(o, list):
            [walk(v) for v in o]
    walk(d["views"])
    tpl = d["apexcharts_card_templates"]["axos_zoom"]["apex_config"]["chart"]
    has = lambda c: any(i.get("class") == "axos-big" for i in c["toolbar"]["tools"]["customIcons"])
    assert has(tpl) and "14px" in tpl["events"]["mounted"]              # luft mellan luppen och knappen
    for g in graphs:                                                     # alla grafer: via mallen eller egna ikoner
        own = ((g.get("apex_config") or {}).get("chart") or {}).get("toolbar", {}).get("tools", {})
        assert ("axos_zoom" in (g.get("config_templates") or []) and "customIcons" not in own) or has(g["apex_config"]["chart"])
    assert "filter((i) => i.class !== 'axos-big')" in dash               # luppen finns kvar i den stora grafen
    for f in (ROOT / "frontend" / "i18n").glob("*.json"):
        assert json.loads(f.read_text(encoding="utf-8")).get("Förstora"), f.name


def test_the_actual_outcome_is_shown_but_never_wins():
    from datetime import datetime, timedelta, timezone
    from tests.test_comparison import P
    T = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    e = ComparisonEngine()
    soc = 50.0
    for i in range(0, 121):
        soc += 0.05 if i else 0.0
        e.tick(T + timedelta(minutes=i), load_kw=1.0, solar_kw=0.0, buy=0.5, sell=0.1, mode="self_use", power_kw=0.0,
               plan_age_s=10.0, real_soc=soc, p=P, actual_grid_kw=0.2, actual_battery_kw=-0.8)
    w = e.summary(T + timedelta(minutes=121), P, False)["windows"]["total"]
    a = w["systems"]["actual"]
    assert abs(a["import_kwh"] - 0.4) < 0.01 and abs(a["buy_sek"] - 0.2) < 0.01
    assert a["adjusted_net_cost_sek"] < a["net_cost_sek"]                 # nivån steg: värd något
    assert w["cheapest"] != "actual"
    # Utan mätvärde från nätet räknas ingen rad.
    e2 = ComparisonEngine()
    for i in range(0, 30):
        e2.tick(T + timedelta(minutes=i), load_kw=1.0, solar_kw=0.0, buy=0.5, sell=0.1, mode="self_use", power_kw=0.0,
                plan_age_s=10.0, real_soc=50.0, p=P)
    assert "actual" not in e2.summary(T + timedelta(minutes=30), P, False)["windows"]["total"]["systems"]
    for f in (ROOT / "frontend" / "i18n").glob("*.json"):
        assert json.loads(f.read_text(encoding="utf-8")).get("Verkligt utfall"), f.name


def test_actual_outcome_that_started_late_is_not_compared():
    # 1 jan 2027 (Brian): verkligt utfall hade räknats några minuter, de andra i dagar. Kortet visade 0,35 kr och
    # "550 kr billigare än Self Use". Nu markeras det som ofullständigt och jämförs inte.
    from datetime import datetime, timedelta, timezone
    from custom_components.axos_energy.core.comparison import ComparisonEngine
    e = ComparisonEngine()
    p = {"capacity_kwh": 10.0, "discharge_eff": 0.95, "charge_eff": 0.95, "max_charge_kw": 5.0,
         "max_discharge_kw": 5.0, "max_power_kw": 5.0, "degradation_sek_kwh": 0.1, "soc_min_pct": 10.0,
         "soc_max_pct": 100.0}
    t0 = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
    for m in range(0, 600):
        now = t0 + timedelta(minutes=m)
        kw = {"actual_grid_kw": 1.0, "actual_battery_kw": 0.0} if m >= 540 else {}
        e.tick(now, load_kw=1.0, solar_kw=0.0, buy=1.0, sell=0.1, mode="self_use", power_kw=0.0, plan_age_s=60,
               real_soc=50.0, p=p, **kw)
    rows = e.summary(t0 + timedelta(minutes=600), p, False)["windows"]["total"]["systems"]
    assert "actual" in rows
    assert rows["actual"]["partial"] is True and 0.5 < rows["actual"]["hours"] < 1.5
    assert rows["self_use"].get("partial") is None


def test_the_actual_outcome_row_can_be_renamed():
    # 1 jan 2027: raden visar den styrning som faktiskt körs (hos Brian Heartbeat), så den ska kunna heta så.
    from types import SimpleNamespace
    from custom_components.axos_energy.sensor import AxosComparisonSensor
    s = AxosComparisonSensor.__new__(AxosComparisonSensor)
    for conf, want in (({"compare_actual_name": "Heartbeat"}, "Heartbeat"), ({"compare_actual_name": "  "}, "Verkligt utfall"),
                       ({}, "Verkligt utfall")):
        s.coordinator = SimpleNamespace(conf=conf, comparison_other_name=lambda: "EMHASS")
        assert s._names()["actual"] == want
    for f in ("strings.json", "translations/sv.json", "translations/en.json", "translations/en-GB.json"):
        d = json.loads((ROOT / f).read_text(encoding="utf-8"))["options"]["step"]["compare"]
        assert d["data"]["compare_actual_name"] and d["data_description"]["compare_actual_name"], f


def test_days_saved_before_coverage_tracking_are_estimated():
    # Dagar från före 4.0.13 saknar timmar för verkligt utfall. Ett helt dygns värden ska räknas som med, några
    # minuters värden inte (Joakims data sedan 28 dec ska inte bli "inte jämförbart").
    from custom_components.axos_energy.core.comparison import ComparisonEngine
    full = {"h": 24.0, "t": {"no_battery": {"import_kwh": 30.0, "export_kwh": 0.0},
                             "actual": {"import_kwh": 28.0, "export_kwh": 0.5}}}
    few = {"h": 24.0, "t": {"no_battery": {"import_kwh": 30.0, "export_kwh": 0.0},
                            "actual": {"import_kwh": 0.2, "export_kwh": 0.0}}}
    assert ComparisonEngine._actual_hours(full, "t", False) == 24.0
    assert ComparisonEngine._actual_hours(few, "t", False) < 1.0
    full["ha"] = 3.0                                       # uppmätt går alltid före uppskattat
    assert ComparisonEngine._actual_hours(full, "t", False) == 3.0
