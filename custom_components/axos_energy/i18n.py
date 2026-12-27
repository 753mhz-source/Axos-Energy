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
    for candidate in (lang, lang.split("-")[0], "en"):
        book = _load(candidate)
        if book:
            return book
    return None
