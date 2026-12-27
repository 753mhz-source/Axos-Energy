"""Styr laddboxens på/av-brytare efter planen. Rör ingenting om kunden inte har bett om det.

Principer:
- Läs först, skriv bara vid ändring, aldrig oftare än var femte minut.
- AXOS slår bara AV laddningen när planen vill vänta på billigare kvartar. Hela tiden vet den att den gjorde det,
  och släpper alltid tillbaka (slår på) när styrningen stängs av, planen blir gammal, behovet är slut eller AXOS startas om.
- Behovet (kWh) och klar-tid är kundens: är behovet 0 rör AXOS aldrig laddboxen.
"""
from __future__ import annotations

import math

import logging
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.core import HomeAssistant

from .core.ev_settings import AVOID_PENALTY_SEK_KWH

_LOGGER = logging.getLogger(__name__)

MIN_INTERVAL_S = 300


def next_ready_by(now: datetime, ready: time) -> datetime:
    """Nästa tidpunkt då klockan är ready (idag om den inte passerat, annars imorgon)."""
    candidate = now.replace(hour=ready.hour, minute=ready.minute, second=0, microsecond=0)
    return candidate if candidate > now else candidate + timedelta(days=1)


class EvChargerControl:
    def __init__(self, hass: HomeAssistant, entity_id: str, store: Any = None) -> None:
        self.hass, self.entity_id = hass, entity_id
        self._store = store            # sparar "AXOS har pausat laddningen" över omstarter (annars kan bilen bli stående)
        self.we_turned_off = False
        self.paused_since: datetime | None = None
        self.last_unavailable: datetime | None = None   # laddboxens brytare har försvunnit: var försiktigare en tid
        self.vanished_while_paused = False
        self._last_write: datetime | None = None
        self.last_reason = ""
        # Säkerhetslagret: anropas innan AXOS slår på en laddbox som AXOS själv slagit av, vilken väg i koden det än
        # sker (planen, släpp, stopp vid målet, extra laddning, avstängd styrning). Returnerar det False väntar
        # påslaget (till exempel tills laddboxen visar minsta ström, eller säkringen räcker).
        self.before_on = None

    async def async_load(self) -> None:
        """Efter en omstart: kom ihåg att det var AXOS som pausade, så att laddningen kan slås på igen."""
        if not self._store:
            return
        saved = await self._store.async_load() or {}
        try:
            self.last_unavailable = datetime.fromisoformat(saved["last_unavailable"]) if saved.get("last_unavailable") else None
        except ValueError:
            self.last_unavailable = None
        if saved.get("entity_id") == self.entity_id and saved.get("paused_since"):
            try:
                self.paused_since = datetime.fromisoformat(saved["paused_since"])
                self.we_turned_off = True
            except ValueError:
                pass

    async def _save(self) -> None:
        if self._store:
            await self._store.async_save({"entity_id": self.entity_id,
                                          "last_unavailable": self.last_unavailable.isoformat() if self.last_unavailable else None,
                                          "paused_since": self.paused_since.isoformat() if self.paused_since else None})

    def _domain(self) -> str:
        return self.entity_id.split(".")[0]

    async def _call(self, on: bool) -> None:
        service = "turn_on" if on else "turn_off"
        await self.hass.services.async_call(self._domain(), service, {"entity_id": self.entity_id}, blocking=True)

    async def apply(self, now: datetime, want_on: bool, reason: str = "", force: bool = False) -> None:
        st = self.hass.states.get(self.entity_id)
        if st is None or st.state in ("unknown", "unavailable"):
            self.last_reason = "laddboxens brytare är inte tillgänglig"
            if self.last_unavailable is None or (now - self.last_unavailable).total_seconds() > 3600:
                self.last_unavailable = now
                await self._save()
            self.vanished_while_paused = self.we_turned_off
            return
        self.vanished_while_paused = False
        is_on = st.state == "on"
        self.last_reason = reason
        if is_on and want_on and self.we_turned_off:
            # Laddningen är på igen (AXOS slog på den och det syns nu): AXOS äger inte längre pausen.
            self.we_turned_off, self.paused_since = False, None
            await self._save()
            return
        if is_on == want_on:
            return
        # Att slå PÅ laddningen får aldrig vänta på skrivintervallet (bilen ska ladda); bara att pausa får det.
        # En paus för huvudsäkringen (force) väntar inte.
        if not want_on and not force and self._last_write and (now - self._last_write).total_seconds() < MIN_INTERVAL_S:
            return
        if want_on and not self.we_turned_off:
            return              # laddboxen var avstängd av kunden, inte av AXOS: rör den inte
        if want_on and self.before_on is not None and not await self.before_on(reason):
            return              # säkerhetslagret säger vänta
        await self._call(want_on)
        self._last_write = now
        if want_on:
            # Släpp bara ägarskapet när laddboxen faktiskt är på. Annars försöker AXOS igen nästa minut, i stället för
            # att glömma att det var AXOS som pausade och lämna bilen oladdad.
            after = self.hass.states.get(self.entity_id)
            if after is not None and after.state == "on":
                self.we_turned_off, self.paused_since = False, None
        else:
            self.we_turned_off = True
            self.paused_since = now
        await self._save()
        _LOGGER.info("Laddboxen %s: %s", "på" if want_on else "av", reason)

    async def release(self) -> None:
        """Släpp: om AXOS slog av laddningen slås den på igen direkt (ingen minimitid)."""
        if not self.we_turned_off:
            return
        st = self.hass.states.get(self.entity_id)
        if st is None or st.state in ("unknown", "unavailable"):
            return              # brytaren syns inte: behåll ägarskapet (sparat) och slå på när den kommer tillbaka
        if st.state == "off":
            if self.before_on is not None and not await self.before_on("släpper laddboxen"):
                return          # säkerhetslagret säger vänta: behåll ägarskapet och försök igen
            await self._call(True)
            st = self.hass.states.get(self.entity_id)
            if st is None or st.state != "on":
                return          # laddboxen tog inte emot det: behåll ägarskapet och försök igen
        self.we_turned_off = False
        self.paused_since = None
        await self._save()


# ---------------------------------------------------------------------------------------------------------------
# Säkerhetslagret. Bilen ska ALLTID hinna bli klar. AXOS får skjuta upp laddningen för att spara pengar, men aldrig
# så att målet riskeras. Reglerna nedan är rena funktioner så att de kan testas i tusentals slumpade scenarier.
# ---------------------------------------------------------------------------------------------------------------
POWER_FACTOR = 0.85         # bilar når sällan full effekt (avtrappning, värme): räkna med 85 %
DEADLINE_MARGIN_MIN = 30    # planera som om klar-tiden vore 30 minuter tidigare
NEED_BUFFER = 1.05          # 5 % extra energi som säkerhetsmarginal
MIN_SLACK_H = 0.75          # AXOS pausar bara om det finns minst så här mycket tid över utöver det som krävs
MAX_PAUSE_H = 10.0          # och aldrig längre än så sammanhängande


CAUTIOUS_SLACK_H = 3.0      # efter att laddboxens brytare försvunnit: pausa bara med MYCKET tid över
CAUTIOUS_DAYS = 14


def slack_needed(last_unavailable: datetime | None, now: datetime) -> float:
    """Har brytaren försvunnit nyligen är den opålitlig: kräv då mycket mer tid över innan AXOS vågar pausa."""
    if last_unavailable is not None and (now - last_unavailable).total_seconds() < CAUTIOUS_DAYS * 86400:
        return CAUTIOUS_SLACK_H
    return MIN_SLACK_H


def required_hours(need_kwh: float, max_kw: float) -> float:
    """Så många timmar laddning som krävs för att nå målet, med säkerhetsmarginal för effekt och energi."""
    effective_kw = max(0.1, max_kw * POWER_FACTOR)
    return max(0.0, need_kwh * NEED_BUFFER) / effective_kw


def slack_hours(now: datetime, ready_by: datetime, need_kwh: float, max_kw: float,
                margin_min: float = DEADLINE_MARGIN_MIN) -> float:
    """Tid över innan laddningen MÅSTE vara igång. Negativt = hinner inte ens om den startar nu."""
    # Verklig tid (sekunder sedan 1970), inte väggklocka: natten då sommartid börjar är en timme kortare.
    available = (ready_by.timestamp() - now.timestamp()) / 3600 - margin_min / 60
    return available - required_hours(need_kwh, max_kw)


def decide(now: datetime, *, need_kwh: float, max_kw: float, ready_by: datetime | None, plan_ok: bool,
           plan_wants_charge: bool, paused_since: datetime | None, car_soc_pct: float | None = None,
           floor_pct: float = 0.0, charge_now: bool = False, min_slack_h: float = MIN_SLACK_H,
           margin_min: float = DEADLINE_MARGIN_MIN) -> tuple[str, str]:
    """Vad ska laddboxen göra? Returnerar ("release" | "on" | "pause", skäl).

    - release: AXOS rör inget; om AXOS hade pausat slås laddningen på igen (laddboxen gör det den alltid gör).
    - on:      laddningen ska gå nu.
    - pause:   laddningen får vänta på billigare tid. ENDAST när allt nedan är sant.
    """
    if charge_now:
        return "on", "kunden har bett om laddning direkt"
    if (car_soc_pct is not None and car_soc_pct == car_soc_pct and floor_pct > 0 and car_soc_pct < floor_pct):
        return "on", f"bilen är under miniminivån {floor_pct:g} %: laddar direkt"
    bad = not (math.isfinite(need_kwh) and math.isfinite(max_kw))
    if bad or need_kwh <= 0.05 or ready_by is None or max_kw <= 0:
        return "release", "inget behov att styra mot"
    if not plan_ok:
        return "release", "planen är gammal eller saknas: laddboxen får göra som vanligt"
    slack = slack_hours(now, ready_by, need_kwh, max_kw, margin_min)
    if slack <= 0:
        return "on", "det är dags: laddar för att hinna bli klar"
    if plan_wants_charge:
        return "on", "planen vill ladda nu (billig tid)"
    if slack < min_slack_h:
        return "on", "för lite tid över för att vänta längre"
    if paused_since is not None and (now - paused_since).total_seconds() / 3600 >= MAX_PAUSE_H:
        return "on", "har väntat länge nog"
    return "pause", f"väntar på billigare tid (tid över: {slack:.1f} h)"


def best_block_start(rows: list[dict[str, Any]], now: datetime, ready_by: datetime, hours: float) -> datetime | None:
    """Starttid för det billigaste SAMMANHÄNGANDE laddblocket som hinner bli klart före ready_by.

    rows är planens kvartar ({"start", "buy_price_sek_kwh"}). Returnerar None om underlaget inte räcker (då gäller
    den vanliga planen). Vid lika pris väljs den tidigaste starten.
    """
    needed = max(1, int(-(-hours * 4 // 1)))               # antal kvartar, avrundat uppåt
    usable: list[tuple[datetime, float]] = []
    for row in sorted(rows, key=lambda r: r.get("start", "")):
        try:
            start = datetime.fromisoformat(row["start"])
            price = float(row["buy_price_sek_kwh"]) + (AVOID_PENALTY_SEK_KWH if row.get("ev_avoid") else 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if price != price or start.tzinfo is None:
            continue
        if start + timedelta(minutes=15) <= now or start + timedelta(minutes=15) > ready_by:
            continue
        usable.append((start, price))
    runs: list[list[tuple[datetime, float]]] = []        # sammanhängande bitar (ett hål delar upp dem)
    for item in usable:
        if runs and item[0] - runs[-1][-1][0] == timedelta(minutes=15):
            runs[-1].append(item)
        else:
            runs.append([item])
    best: tuple[float, datetime] | None = None
    for run in runs:
        for i in range(0, len(run) - needed + 1):
            cost = sum(p for _, p in run[i:i + needed])
            if best is None or cost < best[0] - 1e-9:
                best = (cost, run[i][0])
    return best[1] if best else None


TARGET_HYSTERESIS_PCT = 2.0         # efter stopp vid målet: ladda inte igen förrän nivån sjunkit så här mycket
SOC_MAX_AGE_S = 12 * 3600           # är bilens nivå äldre än så litar AXOS inte på den: släpp, bilen laddar som vanligt


def target_hold(*, holding: bool, soc: float | None, target_pct: float, sensor_live: bool, sensor_age_s: float | None,
                bonus_on: bool = False, bonus_price: float = 0.0, price_now: float | None = None,
                bonus_target_pct: float = 100.0) -> tuple[bool, str]:
    """Ska AXOS pausa laddningen därför att bilen nått målet? Returnerar (pausa, skäl).

    Fail-safe: vid minsta osäkerhet returneras False, alltså att bilen laddar som vanligt. AXOS stoppar bara när
    - bilens nivå är känd, färsk och bevisat levande (den har ändrats under en laddning AXOS sett),
    - nivån nått målet (eller redan håller på att hållas vid målet, med liten hysteres så att det inte pendlar),
    - och inte extra laddning vid billig el gäller just nu.
    """
    if soc is None or soc != soc or not (0.0 <= soc <= 100.0):
        return False, "bilens nivå är okänd"
    if sensor_age_s is None or sensor_age_s > SOC_MAX_AGE_S or sensor_age_s < -60:
        return False, "bilens nivå är för gammal för att lita på"
    if bonus_on and price_now is not None and price_now == price_now and price_now <= bonus_price and soc < bonus_target_pct:
        return False, f"billig el ({price_now:.2f} kr/kWh): laddar extra upp till {bonus_target_pct:g} %"
    if holding:
        if soc >= target_pct - TARGET_HYSTERESIS_PCT:
            return True, f"bilen har nått målet {target_pct:g} %: laddningen är pausad"
        return False, "nivån har sjunkit under målet: laddar igen"
    if sensor_live and soc >= target_pct:
        return True, f"bilen har nått målet {target_pct:g} %: pausar laddningen"
    if soc >= target_pct:
        return False, "AXOS har inte sett bilens nivå ändras under laddning än: laddar som vanligt tills den är säker"
    return False, "målet är inte nått"
