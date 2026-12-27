"""Alla språk som Home Assistant har ska ha en frasbok för korten och dashboarden."""
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent / "custom_components" / "axos_energy"
BOOKS = ROOT / "frontend" / "i18n"
HA_LANGS = ("af ar bg bn bs ca cs cy da de el en en-GB eo es es-419 et eu fa fi fr fy ga gl gsw he hi hr hu hy id is "
            "it ja ka ko lb lt lv mk ml nb nl nn pl pt pt-BR ro ru sk sl sq sr sr-Latn ta te th tr uk ur vi zh-Hans "
            "zh-Hant").split()


def test_every_ha_language_has_a_complete_book():
    for lang in HA_LANGS:
        book = json.loads((BOOKS / f"{lang}.json").read_text(encoding="utf-8"))
        assert len(book) > 100 and {"Översikt", "Batteri", "Elpris", "LADDAR", "Idag", "Laddar från nätet"} <= set(book), lang
        assert all(isinstance(v, str) and v.strip() for v in book.values()), lang


def test_the_dashboard_headings_are_translated():
    de = json.loads((BOOKS / "de.json").read_text(encoding="utf-8"))
    ja = json.loads((BOOKS / "ja.json").read_text(encoding="utf-8"))
    assert de["Översikt"] == "Übersicht" and de["LADDAR"] == "LÄDT" and ja["Batteri"] == "バッテリー"
    # Varje vy i dashboarden har en rubrik som finns i böckerna.
    views = yaml.safe_load((ROOT / "dashboard_full.yaml").read_text(encoding="utf-8").replace("AXT_", "sensor.x_"))
    titles = [v.get("title") for v in views["views"] if v.get("title")]
    assert titles and all(t in de or t == "Live" for t in titles), titles


def test_the_cards_know_every_language():
    js = (ROOT / "frontend" / "axos-cards.js").read_text(encoding="utf-8")
    for lang in HA_LANGS:
        assert f'"{lang}"' in js, lang
