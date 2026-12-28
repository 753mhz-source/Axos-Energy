"""Styrningen: tar planens beslut och gör något av det, försiktigt.

Ren logik runt en drivrutin, utan Home Assistant, så att allt går att testa med en låtsasdrivrutin.

Säkerhetsprinciper:
- Planen får inte vara gammal. Är den det går växelriktaren tillbaka till normalläge (Self Use).
- Billaddningsskyddet går före planen när bilen laddar (utom när planen själv laddar från nätet).
- Alla fel i drivrutinen fångas. Tre fel i rad gör att AXOS släpper styrningen och säger det högt.
- Avstängning eller omstart släpper alltid till normalläge.
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from .core.ev_protect import EvProtector
from .drivers.base import Driver

_LOGGER = logging.getLogger(__name__)

MAX_PLAN_AGE_S = 20 * 60
MAX_PLAN_FUTURE_S = 120        # en plan som säger sig vara gjord i framtiden litar AXOS inte på (klockfel)
SLOT = timedelta(minutes=15)
MAX_FAILURES = 3
RESUME_FIRST_MIN = 10
RESUME_MAX_MIN = 60


@dataclass
class Report:
    """Vad styrningen gjorde senast och varför. Visas som attribut på sensorn."""
    action: str = "ingen"
    reason: str = ""
    ev_active: bool = False
    failures: int = 0
    gave_up: bool = False
    resume_at: datetime | None = None      # när AXOS försöker ta tillbaka styrningen efter att ha gett upp
    fuse_limited: bool = False             # belastningsskyddet sänkte eller stoppade laddningen den här minuten
    rescue: bool = False                   # skyddsnätet laddar upp ett batteri som hamnat under lägsta nivån
    peak_limited: bool = False             # effektavgiften: laddningen sänktes eller batteriet hjälpte huset den här minuten


def plan_age_s(generated_at: Any, now: datetime) -> float | None:
    try:
        moment = datetime.fromisoformat(str(generated_at))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=now.tzinfo)
        return abs((now - moment).total_seconds())
    except (TypeError, ValueError):
        return None


def current_decision(plan: dict[str, Any] | None, now: datetime) -> dict[str, Any] | None:
    """Beslutet för kvarten som pågår just nu. En kvart som inte börjat än eller redan passerat utförs aldrig."""
    opt = (plan or {}).get("optimizer") if isinstance(plan, dict) else None
    if not isinstance(opt, dict):
        return None
    slots = opt.get("plan")
    candidates = slots if isinstance(slots, list) and slots else [opt.get("current_decision")]
    for slot in candidates:
        if not isinstance(slot, dict):
            continue
        start = slot.get("start")
        if start is None:
            return slot if slot is opt.get("current_decision") else None   # gammalt format utan tid
        try:
            moment = datetime.fromisoformat(str(start))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=now.tzinfo)
        except (TypeError, ValueError):
            continue
        if moment <= now < moment + SLOT:
            return slot
    return None


def plan_from_future(generated_at: Any, now: datetime) -> bool:
    try:
        moment = datetime.fromisoformat(str(generated_at))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=now.tzinfo)
        return (moment - now).total_seconds() > MAX_PLAN_FUTURE_S
    except (TypeError, ValueError):
        return True


class AxosController:
    def __init__(self, driver: Driver, ev: EvProtector, *, soc_min_pct: float, soc_max_pct: float,
                 min_grid_charge_kw: float = 1.0, max_plan_age_s: float = MAX_PLAN_AGE_S) -> None:
        self.driver = driver
        self.ev = ev
        self.soc_min = soc_min_pct
        self.soc_max = soc_max_pct
        self.min_grid_charge_kw = min_grid_charge_kw
        # Valfritt: gör om planens laddeffekt till den effekt som begärs (inlärningens provvärde vid full effekt).
        self.power_for_command: Callable[[float], float] | None = None
        # Belastningsskyddet: tak för nätladdningen just nu (kW), och om huset redan tar mer än säkringen klarar.
        self.fuse_cap_kw: float | None = None
        self.house_over_fuse: bool = False
        # Effektavgiften: tak för nätladdningen så att periodens topp hålls under gränsen, och om huset ensamt går över.
        self.peak_cap_kw: float | None = None
        self.house_over_peak: bool = False
        self.peak_limit_kw: float | None = None
        # Skyddsnät: hamnar batteriet minst 1 procentenhet under lägsta nivån laddas det direkt upp till 2 över den,
        # oavsett pris. Batteriet drar lite ström själv (styrning, värme) som inte går genom växelriktaren, och kan
        # också rätta sin nivå nedåt. Planen räknar med det, men det här fångar det planen inte kunde förutse.
        self.rescue_below = 1.0
        self.rescue_margin = 2.0
        self._rescuing = False
        self.max_plan_age_s = max_plan_age_s
        self._lock = asyncio.Lock()             # en styrrunda i taget
        self._release_gen = 0                   # ökar vid varje släpp: en pågående runda ser att den ska släppa igen
        # Kan växelriktaren stå i laddning från nätet? Okänt räknas som ja: vid start (den kan stå kvar i laddning
        # sedan före omstarten) och efter en misslyckad skrivning (stoppet kanske inte gick fram). Att i onödan
        # skriva normalläge kostar inget: drivrutinen skriver inte det som redan står i växelriktaren.
        self._charging = True
        self._soc_missing = 0                   # så många rundor i rad utan batterinivå
        self.report = Report()
        self._failures = 0
        self._release_pending = False          # vi har gett upp men växelriktaren kanske fortfarande står i ett styrt läge
        self._verify_release = False           # släppt, men inte bekräftat av växelriktaren än
        self._last_release_try: datetime | None = None
        # Efter att ha gett upp försöker AXOS ta tillbaka styrningen av sig själv: först efter 10 minuter, sedan med
        # dubbel väntetid varje gång det misslyckas igen (högst en timme). Ett kort Modbus-avbrott ska inte kosta
        # en hel natts laddning. Väntetiden går tillbaka till 10 minuter efter en timme utan fel.
        self._backoff_min = RESUME_FIRST_MIN
        self._ok_since: datetime | None = None

    async def tick(self, now: datetime, plan: dict[str, Any] | None, *, soc_pct: float | None,
                   load_kw: float, ev_kw: float | None, buy_price: float | None = None,
                   battery_value: float | None = None) -> Report:
        """Anropas ungefär varje minut. Gör aldrig något farligt, vad indata än innehåller."""
        async with self._lock:
            gen = self._release_gen
            report = await self._locked_tick(now, plan, soc_pct, load_kw, ev_kw, buy_price, battery_value)
            if gen != self._release_gen:
                # Styrningen stängdes av medan rundan pågick: rundan kan ha skrivit laddning efter släppet.
                # Släpp igen, så att släppet alltid vinner.
                if await self._try_release():
                    self.report = Report(action="släppt", reason="styrningen är av")
                else:
                    self._release_pending = True
                    self.report = Report(action="fel", reason="kunde inte släppa växelriktaren: försöker igen")
                return self.report
            return report

    async def _locked_tick(self, now, plan, soc_pct, load_kw, ev_kw, buy_price, battery_value) -> Report:
        await self._check_release()
        if self._release_pending and not self.report.gave_up:
            # Styrningen är avstängd men släppet har inte gått fram: försök igen (var femte minut), inget annat.
            await self._retry_release(now)
            return self.report
        if self._verify_release and not self.report.gave_up:
            return self.report                  # avstängd: väntar bara på att växelriktaren bekräftar släppet
        if self.report.gave_up:
            await self._retry_release(now)
            if self._release_pending or self.report.resume_at is None or now < self.report.resume_at:
                return self.report
            self.report.gave_up, self.report.resume_at = False, None
            self._verify_release = False               # AXOS tar över igen: släppet ska inte längre kontrolleras
            self._failures = MAX_FAILURES - 1          # ett nytt fel direkt efter ger upp igen, med längre väntetid
            _LOGGER.warning("AXOS försöker ta tillbaka styrningen efter avbrottet")
        check = getattr(self.driver, "unconfirmed", None)
        problem = check() if callable(check) else None      # drivrutinens egen klocka, samma som vid skrivningen
        try:
            await self._tick(now, plan, soc_pct, load_kw, ev_kw, buy_price, battery_value)
            if problem:
                # Kommandot är skickat igen om det behövdes, men förra gången fastnade det inte: räknas som ett fel.
                # Tre i rad och AXOS släpper växelriktaren och försöker igen senare.
                raise RuntimeError(problem)
            self._failures = 0
            if self._ok_since is None:
                self._ok_since = now
            elif (now - self._ok_since).total_seconds() >= 3600:
                self._backoff_min = RESUME_FIRST_MIN
        except Exception as err:   # noqa: BLE001 - drivrutinen får aldrig fälla Home Assistant
            self._charging = True                  # vet inte vad som gick fram: kan fortfarande ladda
            self._ok_since = None
            self._failures += 1
            _LOGGER.warning("Styrningen misslyckades (%s/%s): %s", self._failures, MAX_FAILURES, err)
            self.report.action, self.report.reason = "fel", str(err)
            if self._failures >= MAX_FAILURES:
                self.report.gave_up = True
                self._release_pending = not await self._try_release()
                self._last_release_try = now
                self.report.resume_at = now + timedelta(minutes=self._backoff_min)
                self._backoff_min = min(RESUME_MAX_MIN, self._backoff_min * 2)
        self.report.failures = self._failures
        self.report.ev_active = self.ev.active
        return self.report

    async def _check_release(self) -> None:
        """Efter ett släpp: har växelriktaren verkligen gått till normalläge? Ett släpp som tyst ignorerats syns
        45 sekunder senare, och då görs det om (var femte minut) tills det fastnar."""
        if not self._verify_release:
            return
        check = getattr(self.driver, "unconfirmed", None)
        problem = check() if callable(check) else None
        if problem:
            self._release_pending = True
            self.report.action, self.report.reason = "fel", f"släppet gick inte fram: {problem}"
        elif not getattr(self.driver, "awaiting_confirmation", lambda: False)():
            self._verify_release = False        # bekräftat

    def _effective(self, requested: float) -> float:
        """Den effekt växelriktaren faktiskt fick (registrets största värde och steg kan ge mindre än begärt)."""
        got = getattr(self.driver, "last_charge_kw", None)
        try:
            return float(got) if got is not None and math.isfinite(float(got)) else requested
        except (TypeError, ValueError):
            return requested

    @property
    def verifying_release(self) -> bool:
        """Släppt, men växelriktaren har inte bekräftat det än."""
        return self._verify_release

    @property
    def release_pending(self) -> bool:
        """AXOS har gett upp men växelriktaren kan fortfarande stå i ett styrt läge: släppet måste försökas igen."""
        return self._release_pending

    async def _try_release(self) -> bool:
        """Släpp till normalläge. True om det lyckades."""
        try:
            await self.driver.limit_discharge(None)
        except Exception:   # noqa: BLE001
            pass
        try:
            await self.driver.release()          # går igenom även om AXOS nyss skrev något
            self._charging = False
            self._verify_release = callable(getattr(self.driver, "unconfirmed", None))
            return True
        except Exception as err:   # noqa: BLE001
            _LOGGER.error("Kunde inte släppa styrningen heller (%s): växelriktaren behåller sitt senaste läge", err)
            return False

    async def _retry_release(self, now: datetime) -> None:
        """Efter att ha gett upp: fortsätt försöka släppa växelriktaren (var femte minut) tills det lyckas.

        Annars kan den bli stående i ett styrt läge (t.ex. batteriet låst) trots att felet försvunnit."""
        if not self._release_pending:
            return
        if self._last_release_try is not None and (now - self._last_release_try).total_seconds() < 300:
            return
        self._last_release_try = now
        if await self._try_release():
            self._release_pending = False
            self.report.action, self.report.reason = "släppt", "växelriktaren är släppt till normalläge igen"

    async def release(self) -> None:
        """Släpp allt: normalläge och ursprunglig urladdningsgräns. Körs vid avstängning och omstart.

        Går igenom direkt. En styrrunda som pågår samtidigt släpper igen när den är klar, så att den inte kan lämna
        laddning efter släppet. Misslyckas släppet sägs det, och det försöks igen tills det går."""
        self._release_gen += 1                  # en pågående styrrunda märker detta och släpper igen när den är klar
        self.ev.active, self.ev.target = False, None
        self._last_release_try = None           # misslyckas det försöks det igen nästa runda, sedan var femte minut
        if await self._try_release():
            self._release_pending = False
            self.report = Report(action="släppt", reason="styrningen är av")
        else:
            self._release_pending = True
            self.report = Report(action="fel", reason="kunde inte släppa växelriktaren: försöker igen")

    async def _tick(self, now, plan, soc_pct, load_kw, ev_kw, buy_price, battery_value) -> None:
        r = self.report
        if soc_pct is None or not math.isfinite(soc_pct) or not 0 <= soc_pct <= 100:
            self._soc_missing += 1
            cap_now = self.fuse_cap_kw
            if self._charging and (self.house_over_fuse or (cap_now is not None and not cap_now >= max(0.05, self.min_grid_charge_kw))):
                # Säkringen först: ryms ingen laddning stoppas den direkt, utan att vänta på batterinivån.
                await self.driver.normal()
                self._charging = False
                r.action, r.reason = "normal", "säkringen: nätladdningen stoppad (batterinivån saknas just nu)"
                return
            stale = plan_from_future((plan or {}).get("generated_at"), now) or current_decision(plan, now) is None \
                or (plan_age_s((plan or {}).get("generated_at"), now) or 1e9) > self.max_plan_age_s
            if self._charging and (self._soc_missing >= 2 or stale):
                # Utan batterinivå vet AXOS inte när det ska sluta: laddning från nätet får inte fortsätta i blindo.
                await self.driver.normal()
                self._charging = False
                r.action, r.reason = "normal", "batterinivån saknas: laddningen från nätet stoppas tills den syns igen"
                return
            r.action, r.reason = "inget", "batterinivån saknas just nu, lämnar växelriktaren som den är"
            return
        self._soc_missing = 0
        r.rescue = False
        if soc_pct <= self.soc_min - self.rescue_below or (self._rescuing and soc_pct < self.soc_min + self.rescue_margin):
            target = self.soc_min + self.rescue_margin
            power = float(getattr(self.driver, "max_power_kw", None) or 3.0)
            rescue_cap = self.fuse_cap_kw
            if rescue_cap is not None and not math.isfinite(rescue_cap):
                rescue_cap = 0.0
            # Effekttaxan är ekonomi och får ge vika för skyddsnätet; säkringen är säkerhet och gäller alltid.
            if rescue_cap is not None:
                if not getattr(self.driver, "power_control", True) and rescue_cap < power:
                    power = 0.0                  # full effekt ryms inte och effekten går inte att sänka
                else:
                    power = min(power, rescue_cap)
            if power >= max(self.min_grid_charge_kw, float(getattr(self.driver, "min_power_kw", 0.0) or 0.0)):
                self._rescuing = r.rescue = True
                await self.driver.limit_discharge(None)
                await self.driver.grid_charge(power)
                self._charging = True
                r.action, r.reason = "grid_charge", (f"skyddsnät: batteriet ligger på {soc_pct:.0f} %, under lägsta nivån "
                                                     f"{self.soc_min:.0f} %, och laddas upp till {target:.0f} %")
                return
        self._rescuing = False
        generated = (plan or {}).get("generated_at") if isinstance(plan, dict) else None
        decision = current_decision(plan, now) if plan else None
        age = plan_age_s(generated, now) if plan else None
        ev_action = self.ev.update(now, soc_pct, load_kw, ev_kw=ev_kw,
                                   buy_price=buy_price, battery_value=battery_value)
        if not decision or age is None or age > self.max_plan_age_s or plan_from_future(generated, now):
            self._charging = False
            if self.ev.active and self.ev.cfg.mode != "limit" and not self.house_over_fuse:
                # Bilen laddar fortfarande: batteriet ska inte laddas ur i bilen bara för att planen är gammal.
                level = self.ev.target if self.ev.target is not None else math.ceil(soc_pct)
                await self.driver.hold(int(level))
                r.action, r.reason = "hold", f"planen saknas eller är gammal, men bilen laddar: batteriet hålls på {int(level)} %"
                return
            await self.driver.normal()
            if self.ev.active and self.ev.cfg.mode == "limit" and self.ev._last_limit is not None:
                # Bilen laddar fortfarande: urladdningsgränsen ligger kvar även när planen är gammal.
                await self.driver.limit_discharge(self.ev._last_limit)
                r.action, r.reason = "normal", ("planen saknas eller är för gammal: växelriktaren går på egen automatik, "
                                                "men urladdningen begränsas medan bilen laddar")
                return
            await self.driver.limit_discharge(None)
            r.action, r.reason = "normal", "planen saknas eller är för gammal, växelriktaren går på egen automatik"
            return

        mode = str(decision.get("axos_mode", "hold"))
        try:
            power = float(decision.get("axos_power_kw") or 0.0)
        except (TypeError, ValueError):
            power = 0.0
        if not math.isfinite(power):
            power = 0.0

        if ev_action.kind == "release":
            await self.driver.limit_discharge(None)
        elif ev_action.kind == "limit" and ev_action.discharge_a is not None:
            await self.driver.limit_discharge(ev_action.discharge_a)

        # Bilen laddar och skyddet är aktivt: batteriet får inte urladdas, men en planerad nätladdning
        # av batteriet är ofarlig (den laddar, den urladdar inte) och får gå före.
        if self.ev.active and self.ev.cfg.mode != "limit" and mode != "grid_charge" and not self.house_over_fuse:
            level = self.ev.target if self.ev.target is not None else math.ceil(soc_pct)
            await self.driver.hold(int(level))
            self._charging = False
            r.action, r.reason = "hold", f"bilen laddar: batteriet hålls på {int(level)} %"
            return

        # Golvet för håll och försäljning följer nuvarande nivå, även över maxnivån: annars kan batteriet
        # släppa ner till maxnivån (och i Feed-in First ut på nätet).
        level = int(min(max(math.ceil(soc_pct), self.soc_min), 100))
        r.fuse_limited = False
        r.peak_limited = False
        self._charging = False
        min_kw = max(self.min_grid_charge_kw, float(getattr(self.driver, "min_power_kw", 0.0) or 0.0))
        if mode == "grid_charge" and soc_pct < self.soc_max - 1 and power >= min_kw:
            if self.power_for_command is not None:
                try:
                    power = float(self.power_for_command(power))
                except (TypeError, ValueError):
                    power = math.nan
                if not math.isfinite(power) or power < 0:
                    # Omräkningen gav inget användbart: skicka aldrig ett trasigt värde till växelriktaren.
                    power = float(decision.get("axos_power_kw") or 0.0)
                elif power < min_kw:
                    # Noll (eller under växelriktarens minsta effekt) är ett riktigt stopp: provladdningens budget för
                    # blocket är slut. Ingen laddning; batteriet hålls på sin nivå så att det inte laddas ur i ett
                    # billigt läge som planen ville ladda i. Ett värde under minsta effekten skickas aldrig.
                    target = max(int(math.ceil(soc_pct)), int(self.soc_min))
                    self.driver.hold_shortfall = None
                    await self.driver.hold(target)
                    why = "blockets laddning är redan köpt (provladdningens budget slut)"
                    if getattr(self.driver, "hold_shortfall", None):
                        r.action, r.reason = "self_use", f"{why}; batteriet kunde inte hållas: {self.driver.hold_shortfall}"
                    elif getattr(self.driver, "can_hold", True):
                        r.action, r.reason = "hold", f"{why}, batteriet hålls på {target} %"
                    else:
                        r.action, r.reason = "self_use", f"{why}; växelriktaren saknar håll-läge och går på egen automatik"
                    return
            power = min(power, float(getattr(self.driver, "max_power_kw", power) or power))
            if not getattr(self.driver, "power_control", True):
                # Växelriktaren laddar med full effekt oavsett vad AXOS ber om: ett tak under full effekt betyder
                # att laddningen inte ryms alls.
                power = float(getattr(self.driver, "max_power_kw", power) or power)
            fuse_cap, peak_cap = self.fuse_cap_kw, self.peak_cap_kw
            # Ett trasigt tak (NaN, oändligt) betyder att vi inte vet: ingen laddning, aldrig obegränsad.
            if fuse_cap is not None and not math.isfinite(fuse_cap):
                fuse_cap = 0.0
            if peak_cap is not None and not math.isfinite(peak_cap):
                peak_cap = 0.0
            by_peak = peak_cap is not None and peak_cap < power and (fuse_cap is None or peak_cap < fuse_cap)
            cap = peak_cap if by_peak else fuse_cap
            if cap is not None and cap < power:
                r.fuse_limited, r.peak_limited = not by_peak, by_peak
                why = (f"effektavgiften: timmens topp ska hållas under {self.peak_limit_kw:.1f} kW" if by_peak
                       else "huvudsäkringen: huset tar nästan allt säkringen klarar")
                if cap < min_kw:
                    if self.ev.active and self.ev.cfg.mode != "limit" and not self.house_over_fuse:
                        # Bilen laddar: pausa laddningen men låt inte batteriet laddas ur i bilen.
                        target = self.ev.target if self.ev.target is not None else math.ceil(soc_pct)
                        await self.driver.hold(int(target))
                        r.action, r.reason = "hold", f"{why}, så laddningen pausas; bilen laddar, batteriet hålls på {int(target)} %"
                        return
                    # Ingen laddning ryms: låt batteriet hjälpa huset i stället.
                    await self.driver.normal()
                    r.action, r.reason = "self_use", f"{why}, så laddningen pausas och batteriet hjälper huset"
                    return
                if not getattr(self.driver, "power_control", True):
                    # Laddeffekten går inte att sänka: hellre ingen laddning än för mycket.
                    if self.ev.active and self.ev.cfg.mode != "limit" and not self.house_over_fuse:
                        target = self.ev.target if self.ev.target is not None else math.ceil(soc_pct)
                        await self.driver.hold(int(target))
                        r.action, r.reason = "hold", (f"{why}; växelriktaren kan inte ladda långsammare, så laddningen "
                                                      f"pausas; bilen laddar, batteriet hålls på {int(target)} %")
                        return
                    await self.driver.normal()
                    r.action, r.reason = "self_use", f"{why}; växelriktaren kan inte ladda långsammare, så laddningen pausas"
                    return
                power = cap
                self.driver.last_charge_kw = None
                await self.driver.grid_charge(power)
                self._charging = True
                power = self._effective(power)
                r.action, r.reason = "grid_charge", (f"laddar {power:.1f} kW (sänkt: "
                                                     f"{'effektavgiften' if by_peak else 'skyddar huvudsäkringen'})")
                return
            self.driver.last_charge_kw = None
            await self.driver.grid_charge(power)
            self._charging = True
            power = self._effective(power)
            r.action, r.reason = "grid_charge", f"laddar från nätet med {power:.1f} kW enligt planen"
        elif self.house_over_peak and not self.house_over_fuse and soc_pct > self.soc_min and mode != "feed_in":
            # Huset ensamt skulle ge en ny dyr topp: batteriet hjälper till, även om planen ville spara det.
            r.peak_limited = True
            await self.driver.normal()
            limit = f" under {self.peak_limit_kw:.1f} kW" if self.peak_limit_kw else ""
            r.action, r.reason = "self_use", f"effektavgiften: batteriet hjälper huset så att timmens topp hålls{limit}"
        elif self.house_over_fuse and soc_pct > self.soc_min:
            # Huset tar mer än säkringen klarar även utan laddning: batteriet hjälper till, oavsett planen.
            r.fuse_limited = True
            await self.driver.normal()
            r.action, r.reason = "self_use", "huvudsäkringen: huset tar mer än säkringen klarar, batteriet hjälper till"
        elif mode == "feed_in":
            await self.driver.feed_in(level)
            r.action, r.reason = "feed_in", "säljer solöverskottet enligt planen"
        elif mode == "self_use" and soc_pct > self.soc_min:
            await self.driver.normal()
            r.action, r.reason = "self_use", "batteriet täcker huset enligt planen"
        else:
            self.driver.hold_shortfall = None
            await self.driver.hold(level)
            if getattr(self.driver, "hold_shortfall", None):
                # Golvet gick inte att ställa så högt (eller bekräftades inte): säg inte att batteriet hålls.
                r.action, r.reason = "self_use", f"planen ville spara batteriet, men {self.driver.hold_shortfall}"
            elif getattr(self.driver, "can_hold", True):
                r.action, r.reason = "hold", "batteriet sparas enligt planen"
            else:
                r.action, r.reason = "self_use", ("planen ville spara batteriet, men växelriktaren saknar håll-läge och "
                                                  "lägsta nivå: den går på egen automatik")
        # normal() släpper urladdningsgränsen; i limit-läge ska den ligga kvar medan bilen laddar.
        if self.ev.active and self.ev.cfg.mode == "limit" and self.ev._last_limit is not None:
            await self.driver.limit_discharge(self.ev._last_limit)
