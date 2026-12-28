"""AXOS – batteriplanering för solceller i Home Assistant."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
# OBS: plattformsfilerna datetime.py och time.py skriver över namnen datetime/time i det här paketet.
# Därför importeras de under andra namn här.
from datetime import datetime as _datetime, timedelta

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval

import json
import logging

from homeassistant.components import persistent_notification

from . import migrate
from .const import CONF_LOAD_ENTITY, CONF_PHASE_CURRENTS, CONF_PHASE_POWERS, CONF_PRICE_ENTITY, DOMAIN
from .coordinator import AxosCoordinator
from .feedback import async_maybe_notify

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["sensor", "binary_sensor", "switch", "number", "time", "datetime", "date", "select", "button"]


def platforms_for(coordinator: AxosCoordinator) -> list[str]:
    """Reglaget "Vilken bil laddas" finns bara när fler än en bil är inställd."""
    return PLATFORMS                     # select finns alltid (dashboardens val); bilväljaren bara med flera bilar


CARDS_URL = "/axos_energy/axos-cards.js"
DASH_URL = "/axos_energy/axos-dash.js"


async def _async_register_cards(hass: HomeAssistant) -> None:
    """AXOS egna dashboard-kort följer med integrationen: inget behöver installeras från HACS.

    Får aldrig stoppa integrationen: går det inte (till exempel utan webbgränssnitt) fortsätter AXOS utan korten."""
    if hass.data.get(f"{DOMAIN}_cards") or "frontend" not in hass.config.components:
        return
    try:
        from pathlib import Path
        from homeassistant.components.frontend import add_extra_js_url
        from homeassistant.components.http import StaticPathConfig
        version = json.loads((Path(__file__).parent / "manifest.json").read_text(encoding="utf-8"))["version"]
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARDS_URL, str(Path(__file__).parent / "frontend" / "axos-cards.js"), False),
             # Frasböckerna för korten och dashboarden (ett språk i taget hämtas när det behövs).
             StaticPathConfig("/axos_energy/i18n", str(Path(__file__).parent / "frontend" / "i18n"), True),
             # Korten som den fullständiga dashboarden byggs av, och diagrammotorn (ApexCharts 3.50, MIT).
             StaticPathConfig(DASH_URL, str(Path(__file__).parent / "frontend" / "axos-dash.js"), False),
             StaticPathConfig("/axos_energy/vendor", str(Path(__file__).parent / "frontend" / "vendor"), True)])
        add_extra_js_url(hass, f"{CARDS_URL}?v={version}")
        add_extra_js_url(hass, f"{DASH_URL}?v={version}")
        hass.data[f"{DOMAIN}_cards"] = True
    except Exception as err:   # noqa: BLE001
        _LOGGER.warning("AXOS-korten kunde inte laddas, standardkorten fungerar ändå: %s", err)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await _async_register_cards(hass)
    if entry.data.get(migrate.MIGRATED_FROM) and not entry.data.get(migrate.MIGRATION_DONE):
        await _async_finish_migration(hass, entry)
    coordinator = AxosCoordinator(hass, entry)
    await coordinator.model.async_load()
    await coordinator.async_load_comparison()
    await coordinator.async_load_peaks()
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    if {**entry.data, **entry.options}.get("dashboard_panel", True):
        from . import dashboard
        coordinator.dashboard_panel = await dashboard.async_register(hass, {**entry.data, **entry.options})
    try:
        from .news import async_show_news
        # En installation som gått igenom guiden med effektavgiftens kapitel har redan sett nyheterna.
        await async_show_news(hass, entry.entry_id, {**entry.data, **entry.options},
                              fresh_install="peak_enabled" in entry.data)
    except Exception as err:   # noqa: BLE001 - nyheter får aldrig stoppa AXOS
        _LOGGER.debug("Nyheterna kunde inte visas: %s", err)

    async def _price_changed(event: Event) -> None:
        # Nya priser (morgondagens kommer vid lunch): räkna om direkt.
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old is None or new is None:
            return
        if len(old.attributes.get("raw_tomorrow") or []) != len(new.attributes.get("raw_tomorrow") or []):
            await coordinator.async_request_refresh()

    conf = {**entry.data, **entry.options}
    entry.async_on_unload(async_track_state_change_event(
        hass, [conf[CONF_PRICE_ENTITY]], _price_changed))
    # Styrningen tickar varje minut (bilskyddet behöver det). Den gör ingenting medan strömbrytaren är av.
    entry.async_on_unload(async_track_time_interval(
        hass, coordinator.async_control_tick, timedelta(seconds=60)))
    # Belastningsskyddets snabbspår: husets last och fasströmmar följs direkt, inte bara en gång i minuten.
    fuse_sources = [e for e in [conf.get(CONF_LOAD_ENTITY), *(conf.get(CONF_PHASE_CURRENTS) or []),
                                *(conf.get(CONF_PHASE_POWERS) or [])] if e]
    if fuse_sources:
        @callback
        def _fuse_changed(_event: Event) -> None:
            coordinator.fuse_check(dt_util.now())
        entry.async_on_unload(async_track_state_change_event(hass, fuse_sources, _fuse_changed))

    async def _on_stop(_event: Event) -> None:
        await coordinator.async_set_control(False)       # släpp till normalläge när HA stängs
        await coordinator.async_set_ev_control(False)

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    entry.async_on_unload(entry.add_update_listener(_reload))
    await hass.config_entries.async_forward_entry_setups(entry, platforms_for(coordinator))
    await async_maybe_notify(hass, entry)
    return True


async def _async_finish_migration(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Första starten efter flytt från HEOS: kopiera det HEOS lärt sig och berätta vad som hände."""
    moved = await migrate.async_copy_from_heos(hass, entry.data[migrate.MIGRATED_FROM], entry.entry_id)
    hass.config_entries.async_update_entry(entry, data={**entry.data, migrate.MIGRATION_DONE: True})
    what = ", ".join(moved) if moved else "inga sparade filer hittades, AXOS lär sig från början"
    persistent_notification.async_create(
        hass,
        "AXOS har tagit över inställningarna från HEOS och flyttat: " + what + ".\n\n"
        "AXOS står i skuggläge. Gör så här:\n"
        "1. Stäng av Styr batteriet i HEOS.\n"
        "2. Slå på Styr batteriet i AXOS. AXOS vägrar så länge HEOS styr, så att två system aldrig styr samtidigt.\n"
        "3. Byt entitetsnamnen i din dashboard från sensor.heos_... till sensor.axos_...\n"
        "4. När allt fungerar kan du ta bort HEOS under Inställningar → Enheter och tjänster. HEOS egna filer "
        "lämnas orörda tills dess, så du kan alltid gå tillbaka.",
        title="AXOS: flytten från HEOS är klar", notification_id="axos_energy_migrated")


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = hass.data[DOMAIN].get(entry.entry_id)
    if coordinator:
        # Hårdvaran släpps först, oavsett om något annat går att spara: ett sparfel får aldrig lämna en order kvar.
        for release in (coordinator.async_set_control, coordinator.async_set_ev_control):
            try:
                await release(False)             # släpp alltid till normalläge vid avladdning/omladdning
            except Exception:   # noqa: BLE001 - ett fel i den ena släppningen får inte stoppa den andra
                pass
        for save in (lambda: coordinator.model.async_save(_datetime.now().astimezone(), force=True),
                     lambda: coordinator.async_save_comparison(force=True),
                     lambda: coordinator.async_save_peaks(force=True),
                     lambda: coordinator.async_save_energy(force=True),
                     lambda: coordinator._install_store.async_save(coordinator.install_check.to_dict())):
            try:
                await save()
            except Exception:   # noqa: BLE001 - det som inte gick att spara får inte stoppa avladdningen
                pass
        retry = getattr(coordinator, "_release_retry", None)
        ev_retry = getattr(coordinator, "_ev_release_retry", None)
        # Bara ett släpp som gick fel räknas här. Ett släpp som väntar på växelriktarens svar (nästa avläsning, ofta
        # 10–30 s) får inte stoppa en omladdning: då skulle varje omstart av AXOS fastna.
        inverter_open = retry is not None and getattr(retry, "release_pending", False)
        ev_open = ev_retry is not None and getattr(ev_retry, "we_turned_off", False)
        if inverter_open or ev_open:
            # Växelriktaren eller laddboxen är inte bekräftat släppt: AXOS stannar kvar och fortsätter försöka, i
            # stället för att försvinna och lämna en laddning från nätet på eller bilen pausad.
            what = "växelriktaren" if inverter_open else "laddboxen"
            try:
                from homeassistant.components import persistent_notification
                persistent_notification.async_create(
                    hass, f"AXOS kunde inte bekräfta att {what} är släppt. AXOS fortsätter försöka och tas bort först "
                    "när det har gått. Kontrollera anslutningen.",
                    title=f"AXOS: {what} är inte släppt", notification_id="axos_energy_unload_release")
            except Exception:   # noqa: BLE001
                pass
            return False
    ok = await hass.config_entries.async_unload_platforms(entry, platforms_for(coordinator) if coordinator else PLATFORMS)
    if ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if getattr(coordinator, "dashboard_panel", False):
            from . import dashboard
            dashboard.async_remove(hass)
    return ok
