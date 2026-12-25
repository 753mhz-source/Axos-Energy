"""Välkomstnotis (en gång): förklarar skuggläget och den frivilliga diagnostiken. Om användaren valde andra sensorer
än AXOS gissade erbjuds också ett färdigt GitHub-ärende.

Inget skickas automatiskt. Användaren öppnar länken, ser texten och trycker själv på "Submit".
Notisen visas högst en gång per installation.
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (CONF_LOAD_ENTITY, CONF_PRICE_ENTITY, CONF_SOC_ENTITY, CONF_SOLAR_ENTITY,
                    CONF_INVERTER, DOMAIN)
from .guess import guess_load, guess_price, guess_soc, guess_solar

_LOGGER = logging.getLogger(__name__)

REPO_URL = "https://github.com/753mhz-source/Axos-Energy"

LABELS = {CONF_PRICE_ENTITY: "Elpris", CONF_SOC_ENTITY: "Batterinivå",
          CONF_LOAD_ENTITY: "Husets effekt", CONF_SOLAR_ENTITY: "Solproduktion"}
GUESSERS = {CONF_PRICE_ENTITY: guess_price, CONF_SOC_ENTITY: guess_soc,
            CONF_LOAD_ENTITY: guess_load, CONF_SOLAR_ENTITY: guess_solar}


def mismatches(conf: dict, candidates: list) -> dict[str, tuple[str | None, str | None]]:
    """{fält: (valt, gissat)} för de fält där användaren valde något annat än gissningen."""
    result = {}
    for key, guesser in GUESSERS.items():
        chosen, guessed = conf.get(key), guesser(candidates)
        if chosen and chosen != guessed:
            result[key] = (chosen, guessed)
    return result


def _manifest_version() -> str:
    """Versionen står på ett enda ställe: manifest.json."""
    import json
    from pathlib import Path
    try:
        return str(json.loads((Path(__file__).parent / "manifest.json").read_text())["version"])
    except (OSError, ValueError, KeyError):
        return "okänd"


def issue_url(conf: dict, diff: dict[str, tuple[str | None, str | None]], version: str | None = None) -> str:
    version = version or _manifest_version()
    lines = [
        "AXOS Energy gissade fel sensor hos mig. Det här valde jag, och det här gissade AXOS:", "",
        "| Fält | Jag valde | AXOS gissade |", "|---|---|---|",
        *[f"| {LABELS[k]} | `{chosen}` | `{guessed or 'ingen gissning'}` |" for k, (chosen, guessed) in diff.items()],
        "", f"Växelriktare: {conf.get(CONF_INVERTER, '?')}", f"Home Assistant: {HA_VERSION}", f"AXOS Energy: {version}", "",
        "(Bifoga gärna diagnostikfilen: Inställningar > Enheter & tjänster > AXOS Energy > ⋮ > Ladda ner diagnostik.",
        "Den innehåller sensorernas namn, enhet och typ, aldrig värden eller nycklar.)",
    ]
    query = urlencode({"title": "Fel sensorgissning", "body": "\n".join(lines)})
    return f"{REPO_URL}/issues/new?{query}"


WELCOME = (
    "AXOS Energy är installerat och kör i **skuggläge**: den planerar ditt batteri men styr ingenting.\n\n"
    "**Hjälp oss göra AXOS bättre (frivilligt).** Gå till *Inställningar > Enheter & tjänster > AXOS Energy* och klicka på "
    "**Ladda ner diagnostikdata**. Då sparas en fil på din egen dator. **Inget skickas automatiskt.** Filen innehåller bara "
    "sensorernas namn, enhet och typ, aldrig värden eller nycklar. Vill du hjälpa oss, bifoga filen i ett ärende på "
    "[GitHub]({issues}). Vi vill gärna veta hur din installation ser ut, särskilt om du har en annan växelriktare."
)


def message(diff: dict[str, tuple[str | None, str | None]], url: str | None = None) -> str:
    text = WELCOME.format(issues=f"{REPO_URL}/issues/new")
    if diff and url:
        rows = "\n".join(f"- {LABELS[k]}: du valde `{c}`, AXOS gissade `{g or 'ingen gissning'}`"
                         for k, (c, g) in diff.items())
        text += (f"\n\n**Du valde andra sensorer än de AXOS gissade:**\n\n{rows}\n\n"
                 f"[Öppna ett färdigt ärende]({url}) med det här ifyllt. Du ser texten först och inget skickas automatiskt.")
    return text


async def async_maybe_notify(hass: HomeAssistant, entry: ConfigEntry) -> None:
    try:
        store = Store(hass, 1, f"{DOMAIN}_feedback")
        data = await store.async_load() or {"shown": []}
        if entry.entry_id in data["shown"]:
            return
        candidates = [(s.entity_id, dict(s.attributes)) for s in hass.states.async_all("sensor")]
        conf = {**entry.data, **entry.options}
        diff = mismatches(conf, candidates)
        persistent_notification.async_create(
            hass, message(diff, issue_url(conf, diff) if diff else None),
            title="AXOS Energy är installerat", notification_id=f"{DOMAIN}_feedback_{entry.entry_id}")
        data["shown"].append(entry.entry_id)
        await store.async_save(data)
    except Exception as err:  # noqa: BLE001 - återkoppling får aldrig störa installationen
        _LOGGER.debug("Kunde inte visa återkopplingsnotis: %s", err)
