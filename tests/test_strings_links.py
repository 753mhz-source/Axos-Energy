"""Guidens texter: inga adresser direkt i översättningarna (Hassfest kräver det), och varje länk finns."""
import json
import re
from pathlib import Path

from custom_components.axos_energy.config_flow import URLS

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "axos_energy"


def test_no_urls_in_translations_and_every_link_exists():
    for name in ("strings.json", "translations/sv.json"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.findall(r"https?://", text), name
        for key in set(re.findall(r"\{(url_[a-z_]+)\}", text)):
            assert key in URLS, (name, key)
            assert URLS[key].startswith("https://")
