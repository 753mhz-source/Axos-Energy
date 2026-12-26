"""Nytt i AXOS: när en uppdatering har nya inställningar säger AXOS till en gång, med var man ställer in dem.

Den som installerar AXOS från början går igenom guiden och ser allt där. Den som uppdaterar ser aldrig guiden igen,
så utan den här notisen skulle nya funktioner (som effektavgiften i 3.2) förbli okända.
"""
from __future__ import annotations

from typing import Any, Callable

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

WHERE = "Inställningar → Enheter och tjänster → AXOS Energy → Konfigurera"

# (nyckel, gäller när, rubrik, text). Nyckeln visas en gång per installation.
NEWS: list[tuple[str, Callable[[dict[str, Any]], bool], str, str]] = [
    ("3.2-effektavgift",
     lambda conf: not conf.get("peak_enabled"),
     "Nytt i AXOS: effektavgift",
     "AXOS kan nu kapa effekttoppar. Har ditt nätbolag en effektavgift, alltså en avgift per kW för månadens "
     "högsta timmar, fyller du i deras regler under " + WHERE + " (avsnittet Effektavgift): pris per kW, antal "
     "toppar, en per dygn, vardagar och timmar, nattandel och en egen maxnivå. Reglerna står på nätbolagets "
     "webbplats, och du kan ändra dem när som helst om nätbolaget ändrar sig. Har du ingen effektavgift behöver du "
     "inte göra något."),
]


async def async_show_news(hass: HomeAssistant, entry_id: str, conf: dict[str, Any], *, fresh_install: bool) -> list[str]:
    """Visa nyheter som inte visats förut. Returnerar nycklarna som visades (för tester)."""
    store = Store(hass, 1, f"axos_energy_news_{entry_id}")
    try:
        saved = await store.async_load() or {}
    except Exception:   # noqa: BLE001 - nyheter får aldrig stoppa AXOS
        saved = {}
    seen = set(saved.get("seen", []))
    shown: list[str] = []
    for key, applies, title, text in NEWS:
        if key in seen:
            continue
        seen.add(key)
        if fresh_install:
            continue                     # en ny installation har just gått igenom guiden och sett allt
        try:
            relevant = applies(conf)
        except Exception:   # noqa: BLE001
            relevant = False
        if relevant:
            persistent_notification.async_create(hass, text, title=title, notification_id=f"axos_energy_news_{key}")
            shown.append(key)
    if seen != set(saved.get("seen", [])):
        try:
            await store.async_save({"seen": sorted(seen)})
        except Exception:   # noqa: BLE001
            pass
    return shown
