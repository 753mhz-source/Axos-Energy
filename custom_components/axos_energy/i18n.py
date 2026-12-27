"""Språk för det AXOS ritar själv (dashboarden). Guiden och Konfigurera översätts av Home Assistant (translations/).

Dashboardens texter är skrivna på svenska. Rubriker och seriernas namn byts ut när dashboarden byggs, med samma
frasböcker som korten använder (frontend/i18n/<språk>.json). Allt som korten ritar översätts i webbläsaren.
Saknas språket används engelska.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).parent / "frontend" / "i18n"


@lru_cache(maxsize=8)
def _load(lang: str) -> dict[str, str] | None:
    p = DIR / f"{lang}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def dashboard_phrases(language: str | None) -> dict[str, str] | None:
    """Frasbok för dashboarden: None betyder svenska (ingen ändring)."""
    lang = str(language or "sv")
    if lang.lower().startswith("sv"):
        return None
    # Regionala koder: zh-TW/zh-HK → traditionell kinesiska, zh-CN/zh-SG → förenklad, no → bokmål, sr-* latin.
    low = lang.replace("_", "-").lower()
    alias = {"zh-tw": "zh-Hant", "zh-hk": "zh-Hant", "zh-mo": "zh-Hant", "zh-cn": "zh-Hans", "zh-sg": "zh-Hans",
             "zh": "zh-Hans", "no": "nb", "pt-pt": "pt", "es-mx": "es-419", "es-ar": "es-419", "en-us": "en"}
    if low in alias:
        lang = alias[low]
    elif low.startswith("zh-hant"):
        lang = "zh-Hant"
    elif low.startswith("zh-hans"):
        lang = "zh-Hans"
    for candidate in (lang, lang.split("-")[0], "en"):
        book = _load(candidate)
        if book:
            return book
    return None
