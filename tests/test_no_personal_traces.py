"""Inga personliga spår i det som publiceras: privata IP-adresser, e-postadresser eller hemadresser i Home Assistant.

Namn kontrolleras utan att stå i koden: sätt AXOS_PRIVATE_WORDS="ord1,ord2" i miljön innan en release.
"""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}
TEXT = {".py", ".md", ".yaml", ".yml", ".json", ".js", ".txt", ".toml", ".ini", ".cfg"}
PRIVATE_IP = re.compile(r"\b(?:192\.168|10)\.\d{1,3}\.\d{1,3}(?:\.\d{1,3})?\b|\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
ALLOWED_EMAIL = ("noreply", "example.")


def files():
    for p in ROOT.rglob("*"):
        if p.is_file() and p.suffix in TEXT and not SKIP_DIRS & set(p.relative_to(ROOT).parts):
            yield p


def test_no_private_ip_addresses():
    hits = [f"{p.relative_to(ROOT)}: {m.group()}" for p in files()
            for m in PRIVATE_IP.finditer(p.read_text(encoding="utf-8", errors="ignore"))]
    assert not hits, hits[:10]


def test_no_email_addresses():
    hits = [f"{p.relative_to(ROOT)}: {m.group()}" for p in files()
            for m in EMAIL.finditer(p.read_text(encoding="utf-8", errors="ignore"))
            if not any(a in m.group().lower() for a in ALLOWED_EMAIL)]
    assert not hits, hits[:10]


def test_no_private_words_when_given():
    words = [w.strip().lower() for w in os.environ.get("AXOS_PRIVATE_WORDS", "").split(",") if w.strip()]
    hits = [f"{p.relative_to(ROOT)}: {w}" for p in files()
            for w in words if w in p.read_text(encoding="utf-8", errors="ignore").lower()]
    assert not hits, hits[:10]
