"""Lär sig batteriets verkliga maxeffekt (auto-läge).

Ren logik utan Home Assistant. Idén: begär AXOS full effekt och batteriet
levererar det, prova lite högre. Levererar batteriet mindre än begärt har vi hittat
det verkliga taket. Så hittas t.ex. 6,3 kW även om kunden skrev 6 kW.

Begärd effekt är vad växelriktaren tar från nätet, uppmätt effekt är vad batteriet får. Mellan dem finns
växelriktarens omvandlingsförlust (ofta 3-6 %). Därför jämförs uppmätt effekt med begärd effekt gånger
verkningsgraden (efficiency), och gränsen räknas alltid i begärd effekt. Stämmer antagandet om förlusten inte,
märks det: sjunker den uppmätta effekten i samma takt som den begärda är det förlust, inte ett tak, och då
lär sig AXOS förlusten i stället för att sänka gränsen (se observe).

Bara mätpunkter där AXOS faktiskt begärde den nuvarande gränsen räknas, och inte
när batteriet börjar bli fullt (över 78 %): då bromsar batteriet laddningen själv, i kyla redan långt under 90 %.

AXOS sänker aldrig på ett enda mätfönster. En sänkning kräver två fönster i rad som visar samma tak. Sjunker
effekten från fönster till fönster (batteriet bromsar mot fullt) är det inget tak, och då lärs ingenting.

Inlärningen blir aldrig "färdig": när taket är hittat lyssnar AXOS vidare och sänker direkt om
batteriet börjar leverera mindre (åldrande), och provar uppåt igen med jämna mellanrum
(reprobe_days, en vecka) ifall batteriet blivit bättre, t.ex. efter en uppgradering eller när det blivit varmare.

Sänks gränsen tydligt (mer än toleransen under det batteriet senast klarade, t.ex. en mycket kall natt i ett
kallförråd) provar AXOS uppåt igen redan nästa dygn (reprobe_after_drop_days). Är batteriet fortfarande trögt
då, landar den på samma värde utan någon ny sänkning, och nästa omprov sker efter en vecka igen.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class PowerLimitLearner:
    limit_kw: float                  # nuvarande gräns (start: manuellt eller detekterat värde)
    hard_max_kw: float               # absolut tak (t.ex. det växelriktaren själv tillåter)
    step: float = 0.05               # så mycket provar vi uppåt varje gång (5 %)
    tolerance: float = 0.03          # levererat inom 3 % av begärt räknas som "klarade det"
    window: int = 5                  # antal mätpunkter innan ett beslut tas
    ignore_soc_above: float = 78.0   # över detta bromsar batteriet själv mot fullt (i kyla långt under 90 %)
    _samples: deque = field(default_factory=lambda: deque(maxlen=64))
    reprobe_days: int = 7            # så ofta provar vi uppåt igen efter att taket hittats
    reprobe_after_drop_days: int = 1 # efter en tydlig sänkning (t.ex. en kall natt) provar vi redan nästa dygn
    settled: bool = False            # True när vi hittat taket; då provar vi inte uppåt förrän nästa omprov
    _settled_at: datetime | None = None
    _last_ok_kw: float | None = None # högsta effekt (begärd) som batteriet senast bevisligen klarade
    efficiency: float = 1.0          # uppmätt batterieffekt / begärd effekt när inget tak finns (omvandlingsförlust)
    _fail: tuple[float, float] | None = None   # (begärd kW, uppmätt/begärd) vid senaste misslyckade fönster
    settle_samples: int = 2          # de första minuterna efter en ny begäran räknas inte: växelriktaren går upp i effekt
    gap_minutes: float = 3.0         # längre uppehåll än så = ett nytt laddblock, mätningen börjar om
    not_delivering: float = 0.3      # under 30 % av väntad effekt är inget tak utan ett fel (sensor 0, lyder inte, avbrott)
    ignored_windows: int = 0         # så många mätfönster som kastats för att batteriet inte levererade alls
    _last_obs_at: datetime | None = None
    _last_cmd: float | None = None
    _skip: int = 0
    _wait_days: int | None = None    # väntetid till nästa omprov (sätts när taket hittas)
    _pending_drop: tuple[float, float] | None = None   # (begärd kW, levererat kW) i ett första fönster under gränsen
    confirm_match: float = 0.10      # två fönster visar "samma tak" om de skiljer högst 10 %
    taper_drop: float = 0.06         # sjunker effekten mer än så inom ett fönster bromsar batteriet: inget tak
    tapered_windows: int = 0         # så många fönster som kastats för att effekten sjönk under mätningen
    same_night_hours: float = 8.0    # klarade batteriet mer tidigare i natt vid lägre nivå är en sänkning inbromsning
    _ok_at: tuple[datetime, float, float] | None = None   # (tid, nivå, begärd kW) för senaste godkända fönster
    _before_drop_kw: float | None = None   # vad batteriet klarade före senaste sänkningen: provas först vid omprov
    probe_minutes: float = 30.0      # provladdning: så länge per dygn laddar AXOS med provvärdet
    probe_max_soc: float = 65.0      # bara långt under där batteriet bromsar själv
    _probe_until: datetime | None = None
    _probe_day: str | None = None
    _probing: bool = False
    _probe_budget: float = 0.0       # kWh som får begäras i resten av laddblocket
    _probe_last: tuple | None = None # (tid, begärd kW) vid förra anropet
    _block_end: datetime | None = None   # laddblockets slut (provet och sänkningen efteråt gäller till dess)
    _throttle_kw: float | None = None    # efter provet: högsta effekt resten av blocket
    _probe_step_s: float = 90.0      # längsta tid mellan anropen (nästa steg måste rymmas i budgeten)

    def reset(self) -> None:
        """Börja lära om (t.ex. efter byte av batteri eller när kunden ändrar värdet)."""
        self.settled = False
        self._settled_at = None
        self._last_ok_kw = None
        self._wait_days = None
        self._fail = None
        self._pending_drop = None
        self._ok_at = None
        self._before_drop_kw = None
        self._samples.clear()
        self._skip = 0

    @property
    def planning_kw(self) -> float:
        """Effekten planen räknar med: bara det batteriet bevisligen klarat, aldrig ett pågående provvärde.

        Innan något är uppmätt gäller startvärdet (det kunden skrev in eller det som hämtades).
        """
        if self._last_ok_kw is not None and self._last_ok_kw < self.limit_kw:
            return self._last_ok_kw
        return self.limit_kw

    def command_kw(self, planned_kw: float) -> float:
        """Effekten AXOS ber växelriktaren om. Vill planen ha full effekt, eller pågår en provladdning, ber AXOS om
        provvärdet, så att inlärningen kan prova uppåt utan att planen räknar med att det lyckas."""
        if self._probing and planned_kw > 0:
            return max(planned_kw, self.limit_kw)
        if self._throttle_kw is not None and planned_kw > 0:
            return min(planned_kw, self._throttle_kw)       # efter en provladdning: blockets budget gäller
        if planned_kw >= self.planning_kw * 0.98:
            return max(planned_kw, self.limit_kw)
        return planned_kw

    def _probe_due(self, now: datetime) -> bool:
        if not self.settled:
            return self.limit_kw < self.hard_max_kw
        return self._settled_at is not None and now - self._settled_at >= timedelta(days=self.next_reprobe_days)

    def probe_window(self, now: datetime, soc_pct: float | None, planned_kw: float,
                     planned_kwh_ahead: float, block_end: datetime | None = None) -> bool:
        """Provladdning. Planen vill sällan ha full effekt en vinter med jämna priser (den sprider laddningen över
        de billiga kvartarna), och då lär sig AXOS aldrig taket. Därför laddar AXOS högst en gång per dygn, i
        början av en planerad nätladdning, med provvärdet i högst en halvtimme.

        Energibudgeten gäller hela laddblocket, inte bara provet: AXOS begär aldrig mer energi i blocket än planen
        tänkte köpa där (planned_kwh_ahead när provet börjar, bara tid som är kvar). Varje anrop räknar av det som
        begärts sedan förra anropet. Provet fortsätter bara om nästa steg med provvärdet ryms; efter provet sänks
        laddningen resten av blocket så att summan aldrig går över (planen räknas om var femtonde minut och ser då
        den högre nivån). Provet avbryts direkt när planen slutar nätladda, när batterinivån är okänd eller över 65 %,
        och när budgeten är slut. Säkringen och effektavgiften begränsar som vanligt (då lärs inget)."""
        if self._block_end is not None:
            if self._probe_last is not None:
                t0, kw0 = self._probe_last
                dt = max(0.0, (now - t0).total_seconds())
                self._probe_budget -= kw0 * dt / 3600
                if dt > 0:      # nästa steg antas bli minst lika långt som det längsta hittills (försiktigt)
                    self._probe_step_s = max(self._probe_step_s, min(dt, 300.0))
            # En ny plan som vill ladda mindre i resten av blocket gäller (budgeten blir aldrig större).
            self._probe_budget = max(0.0, min(self._probe_budget, max(0.0, planned_kwh_ahead)))
            if now >= self._block_end or planned_kw <= 0 or planned_kwh_ahead <= 0 or soc_pct is None:
                self._end_block()
                return False
            step_h = self._probe_step_s / 3600
            # Under provet ber AXOS om det största av planens effekt och provvärdet (se command_kw): det är det som
            # räknas av från budgeten, även när en ny plan vill ha mer än det gamla provvärdet.
            probe_kw = max(planned_kw, self.limit_kw)
            probing = (self._probe_until is not None and now < self._probe_until
                       and soc_pct <= self.probe_max_soc
                       and self._probe_budget >= probe_kw * step_h - 1e-9)
            if probing:
                self._probing, self._throttle_kw = True, None
                self._probe_last = (now, probe_kw)
                return True
            # Efter provet: planens effekt så länge blockets budget räcker, sedan bara det som är kvar (till slut
            # ingenting). Nästa plan ser den högre nivån och fördelar om resten.
            self._probe_until, self._probing = None, False
            self._throttle_kw = (planned_kw if self._probe_budget >= planned_kw * step_h
                                 else max(0.0, self._probe_budget / step_h))
            self._probe_last = (now, self._throttle_kw)
            return False
        self._probing = False
        day = now.date().isoformat()
        if (planned_kw <= 0 or soc_pct is None or soc_pct > self.probe_max_soc or self._probe_day == day
                or planned_kw >= self.planning_kw * 0.98 or not self._probe_due(now) or self.limit_kw <= 0):
            return False
        budget = min(self.probe_minutes / 60 * self.limit_kw, planned_kwh_ahead)
        minutes = budget / self.limit_kw * 60.0
        if minutes < 10:                                  # för lite planerad laddning för ett helt mätfönster
            return False
        self._probe_day = day
        self._probe_until = now + timedelta(minutes=minutes)
        self._probe_budget = max(0.0, planned_kwh_ahead)  # hela blockets energi
        self._block_end = block_end or (now + timedelta(hours=planned_kwh_ahead / planned_kw))
        self._probe_step_s = 90.0       # styrningen går varje minut; marginal för ett sent anrop
        self._probe_last = (now, max(planned_kw, self.limit_kw))
        self._probing, self._throttle_kw = True, None
        return True

    def _end_block(self) -> None:
        self._probe_until, self._probing, self._probe_last = None, False, None
        self._block_end, self._throttle_kw = None, None

    @property
    def next_reprobe_days(self) -> int:
        """Antal dygn mellan att taket hittades och nästa försök uppåt."""
        return self._wait_days if self._wait_days is not None else self.reprobe_days

    def observe(self, commanded_kw: float, actual_kw: float, soc_pct: float,
                now: datetime | None = None) -> bool:
        """Mata in en mätpunkt. Returnerar True om gränsen ändrades (även när ett omprov höjer den), så att
        växelriktarens tak följer med."""
        before = self.limit_kw
        changed = self._observe(commanded_kw, actual_kw, soc_pct, now)
        return changed or self.limit_kw != before

    def _observe(self, commanded_kw: float, actual_kw: float, soc_pct: float, now: datetime | None) -> bool:
        if (self.settled and now is not None and self._settled_at is not None
                and now - self._settled_at >= timedelta(days=self.next_reprobe_days)):
            self.settled, self._settled_at = False, None      # dags att prova uppåt igen
            if self._before_drop_kw is not None:              # efter en sänkning: prova direkt det batteriet klarade före
                self.limit_kw = min(self.hard_max_kw, max(self.limit_kw, self._before_drop_kw))
                self._before_drop_kw = None
        if now is not None:
            new_block = (self._last_obs_at is None
                         or now - self._last_obs_at > timedelta(minutes=self.gap_minutes)
                         or self._last_cmd is None
                         or abs(commanded_kw - self._last_cmd) > 0.02 * max(commanded_kw, 0.1))
            self._last_obs_at, self._last_cmd = now, commanded_kw
            if new_block:                                      # nytt laddblock eller ny effekt: låt växelriktaren gå upp först
                self._samples.clear()
                self._skip = self.settle_samples
        if self._skip > 0:
            self._skip -= 1
            return False
        if commanded_kw < self.limit_kw * 0.98 or soc_pct > self.ignore_soc_above:
            self._samples.clear()
            return False
        eff_now = min(1.0, max(0.5, self.efficiency))
        if actual_kw < commanded_kw * eff_now * self.not_delivering:
            # En enstaka nolla eller ett avbrott mitt i en laddning (Modbus hackar): hela fönstret kastas och
            # mätningen börjar om när värdena är tillbaka, efter en kort insvängning.
            if self._samples:
                self.ignored_windows += 1
            self._samples.clear()
            self._skip = self.settle_samples
            return False
        self._samples.append(max(0.0, actual_kw))
        if len(self._samples) < self.window:
            return False
        win = list(self._samples)[-self.window:]
        mean = sum(win) / self.window
        self._samples.clear()
        eff = min(1.0, max(0.5, self.efficiency))
        delivered = mean / eff                                 # uppmätt effekt omräknad till begärd effekt
        if delivered < commanded_kw * self.not_delivering:
            # Nästan inget kom fram: sensorn står på 0, Modbus hackar eller växelriktaren lyder inte. Det säger
            # ingenting om batteriets tak, så inget lärs. (Att växelriktaren inte lyder syns i styrningens status.)
            self.ignored_windows += 1
            self._fail = None
            return False
        if delivered >= commanded_kw * (1 - self.tolerance):
            self._fail = None
            self._pending_drop = None
            if now is not None:
                self._ok_at = (now, soc_pct, commanded_kw)
            proven = min(self.limit_kw, round(delivered, 2))   # bevisat: det batteriet faktiskt fick
            # Ett godkänt fönster kan aldrig sänka det bevisade värdet (brus åt båda hållen får inte få gränsen att vandra).
            self._last_ok_kw = proven if self._last_ok_kw is None else min(self.limit_kw, max(self._last_ok_kw, proven))
            if self.settled:
                return False                                   # klarar fortfarande taket: inget att ändra
            if self.limit_kw >= self.hard_max_kw:
                self.settled, self._settled_at, self._wait_days = True, now, self.reprobe_days
                return False
            new = min(self.hard_max_kw, round(self.limit_kw * (1 + self.step), 2))
            changed = new != self.limit_kw
            self.limit_kw, self.settled = new, False
            return changed
        if win[0] - win[-1] > win[0] * self.taper_drop:
            # Effekten sjönk under själva mätningen: batteriet bromsar (mot fullt, eller BMS:en drar ner). Ett tak
            # ger en jämn effekt, så det här säger ingenting om taket.
            self.tapered_windows += 1
            self._pending_drop = None
            return False
        if (self._ok_at is not None and now is not None
                and now - self._ok_at[0] <= timedelta(hours=self.same_night_hours)
                and soc_pct > self._ok_at[1] and self._ok_at[2] >= commanded_kw * 0.98):
            # Samma natt, vid lägre nivå, klarade batteriet den här effekten. Att det tar mindre nu när det är fullare
            # är batteriets egen inbromsning (mjuk eller i trappsteg), inget tak.
            self.tapered_windows += 1
            self._pending_drop = None
            return False
        ratio = mean / commanded_kw if commanded_kw > 0 else 0.0
        if (self._fail is not None and commanded_kw < self._fail[0] * 0.99
                and abs(ratio - self._fail[1]) <= 0.015):
            # Vi begärde mindre och fick mindre i samma proportion: det är omvandlingsförlust, inget tak.
            # Lär förlusten, återställ gränsen till den förra begäran och sluta sänka.
            self.efficiency = round(ratio, 3)
            restored = self._fail[0]
            self._fail = None
            self._last_ok_kw = restored
            changed = restored != self.limit_kw
            self.limit_kw, self.settled, self._settled_at, self._wait_days = restored, True, now, self.reprobe_days
            return changed
        self._fail = (commanded_kw, ratio)
        pend = self._pending_drop
        if (pend is None or abs(pend[0] - commanded_kw) > 0.02 * commanded_kw
                or abs(delivered - pend[1]) > self.confirm_match * max(pend[1], 0.1)):
            # Första fönstret under gränsen (eller ett som inte liknar det förra): vänta på ett till innan något sänks.
            self._pending_drop = (commanded_kw, delivered)
            return False
        self._pending_drop = None
        delivered = max(delivered, pend[1])                    # sänk aldrig mer än det bästa av de två fönstren visar
        # Ett riktigt lågt tak hittas, men högst halva vägen per mätning: ett enstaka konstigt fönster kan aldrig
        # rasera gränsen på en gång.
        new = round(max(delivered, commanded_kw * 0.5), 1)
        dropped = self._last_ok_kw is not None and new < self._last_ok_kw * (1 - self.tolerance)
        if dropped:
            self._before_drop_kw = max(self._before_drop_kw or 0.0, self._last_ok_kw)
        self._wait_days = self.reprobe_after_drop_days if dropped else self.reprobe_days
        self._last_ok_kw = new                                 # det här klarade batteriet nu
        changed = new != self.limit_kw
        self.limit_kw, self.settled, self._settled_at = new, True, now
        return changed


SAFE_START_KW = 3.0


def resolve_start_kw(configured_kw: float | None, detected_kw: float | None,
                     fallback_kw: float = SAFE_START_KW) -> float:
    """Vilken maxeffekt AXOS börjar med.

    Kunden skriver ett värde: det används. 0 eller tomt betyder auto: då används det som
    hämtades från växelriktaren, och finns inget sådant ett försiktigt värde. Auto-inlärningen
    justerar sedan uppåt eller neråt efter vad batteriet faktiskt levererar.
    """
    if configured_kw and configured_kw > 0:
        return float(configured_kw)
    if detected_kw and detected_kw > 0:
        return float(detected_kw)
    return fallback_kw
