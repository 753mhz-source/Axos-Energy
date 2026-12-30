"""Flytt från HEOS (domänen heos_energy) till AXOS (axos_energy).

AXOS är samma program som HEOS under nytt namn. Den som redan kör HEOS ska inte behöva börja om: inställningarna och
allt HEOS har lärt sig (batteriets kapacitet, verkningsgrad, maxeffekt, bilens laddningar, solhistorik och
jämförelsens räknare) följer med.

Så går det till:
1. Installationsguiden ser att HEOS finns och frågar om den ska flytta inställningarna (config_flow.py).
2. Första gången AXOS startar kopieras HEOS sparade filer till AXOS egna namn. HEOS filer lämnas orörda, så det går
   alltid att gå tillbaka. Finns AXOS-filen redan skrivs den aldrig över.
3. AXOS startar i skuggläge och vägrar slå på styrningen så länge HEOS styr, så att två system aldrig styr samtidigt.

Förbrukningshistoriken behöver inte flyttas: den läses ur Home Assistants egen statistik, som inte hör till HEOS.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

_LOGGER = logging.getLogger(__name__)

OLD_DOMAIN = "heos_energy"
NEW_DOMAIN = "axos_energy"
# (gammalt namn, nytt namn, vad det är). {old} och {new} är installationernas id.
STORES = (
    ("heos_energy_model_{old}", "axos_energy_model_{new}", "kapacitet, verkningsgrad, maxeffekt och bilens laddningar"),
    ("heos_energy_comparison_{old}", "axos_energy_comparison_{new}", "jämförelsens räknare"),
    ("heos_energy_ev_charger_{old}", "axos_energy_ev_charger_{new}", "laddboxens paus"),
    ("heos_energy_driver_{old}", "axos_energy_driver_{new}", "växelriktarens ursprungliga urladdningsgräns"),
    ("heos_energy_feedback", "axos_energy_feedback", "att installationsnotisen visats"),
)
SOLAR_FILES = ("heos_solar_state.json", "axos_solar_state.json")


def rename_heos_keys(obj):
    """Jämförelsens räknare har ett fack per system, och HEOS fack hette "heos". I AXOS heter det "axos"."""
    if isinstance(obj, dict):
        out: dict = {}
        for k, v in obj.items():
            key = "axos" if k == "heos" else k
            v = rename_heos_keys(v)
            if key in out and isinstance(out[key], dict) and isinstance(v, dict):
                out[key] = {**v, **out[key]} if k == "heos" else {**out[key], **v}   # båda finns: slå ihop, AXOS vinner
            else:
                out[key] = v if key not in out or k != "heos" else out[key]
        return out
    if isinstance(obj, list):
        return [rename_heos_keys(v) for v in obj]
    return obj
MIGRATED_FROM = "migrated_from"
MIGRATION_DONE = "migration_done"


def heos_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    return list(hass.config_entries.async_entries(OLD_DOMAIN))


def heos_can_run(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Kan den här HEOS-posten över huvud taget styra? En avstängd post, eller en post vars kod inte längre finns
    installerad, kan aldrig skicka ett kommando. Den ska därför inte hindra AXOS från att styra (före 4.0.7 räknades
    den som "kanske styr" för alltid, så att AXOS tyst vägrade).

    En post som bara inte hunnit starta (till exempel strax efter en omstart) räknas fortfarande som att den kan styra,
    så att två system aldrig styr samtidigt."""
    if getattr(entry, "disabled_by", None):
        return False
    try:
        from homeassistant.config_entries import ConfigEntryState
        if entry.state in (ConfigEntryState.SETUP_ERROR, ConfigEntryState.MIGRATION_ERROR):
            return False
    except (ImportError, AttributeError):
        pass
    try:
        installed = Path(hass.config.path("custom_components", OLD_DOMAIN)).is_dir()
    except (AttributeError, OSError, TypeError):
        installed = True
    return installed


def heos_is_controlling(hass: HomeAssistant) -> str | None:
    """Entitetsnamnet på HEOS "Styr batteriet" om den är på, annars None."""
    registry = er.async_get(hass)
    for entry in heos_entries(hass):
        for ent in er.async_entries_for_config_entry(registry, entry.entry_id):
            # Bara batteribrytaren ("Styr batteriet" = <entry>_control). Bilens brytare (<entry>_ev_control) och
            # visningsbrytarna (<entry>_show_...) styr inte batteriet. Före 3.1.2 räknades de också, så att AXOS
            # vägrade starta för att HEOS knapp för billaddning var på.
            if ent.domain == "switch" and str(ent.unique_id) == f"{entry.entry_id}_control":
                state = hass.states.get(ent.entity_id)
                # På, eller okänt (HEOS laddades inte, så det går inte att veta om den fortfarande styr): båda
                # räknas som att HEOS kan styra. Två system får aldrig styra samma växelriktare.
                if state is None:
                    continue
                if state.state == "on":
                    return ent.entity_id                 # HEOS kör och styr: aldrig två system samtidigt
                if state.state in ("unavailable", "unknown") and heos_can_run(hass, entry):
                    return ent.entity_id                 # kan starta när som helst: räkna som att den styr
    return None


async def async_copy_from_heos(hass: HomeAssistant, old_id: str, new_id: str) -> list[str]:
    """Kopiera HEOS sparade filer till AXOS namn. Returnerar en lista över vad som flyttades (på svenska)."""
    moved: list[str] = []
    for old_name, new_name, what in STORES:
        old, new = Store(hass, 1, old_name.format(old=old_id)), Store(hass, 1, new_name.format(new=new_id))
        try:
            data = await old.async_load()
            if data is None or await new.async_load() is not None:
                continue
            if "comparison" in new_name:
                data = rename_heos_keys(data)
            await new.async_save(data)
            moved.append(what)
        except Exception as err:   # noqa: BLE001 - en trasig fil får inte stoppa AXOS, den börjar då om på den delen
            _LOGGER.warning("Kunde inte flytta %s från HEOS: %s", what, err)
    src = Path(hass.config.path(".storage", SOLAR_FILES[0]))
    dst = Path(hass.config.path(".storage", SOLAR_FILES[1]))

    def _copy_solar() -> bool:
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            return True
        return False

    try:
        if await hass.async_add_executor_job(_copy_solar):
            moved.append("solhistoriken")
    except Exception as err:   # noqa: BLE001
        _LOGGER.warning("Kunde inte flytta solhistoriken från HEOS: %s", err)
    return moved
