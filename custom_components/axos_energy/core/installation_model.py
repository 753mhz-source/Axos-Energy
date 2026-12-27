"""AXOS egen modell av anläggningen: uppdateras av det som faktiskt mäts, inte av siffror från installationsdagen.

Ren logik utan Home Assistant. Batterier tappar kapacitet med åren, solpaneler likaså, och en ny bil kan ladda helt
annorlunda. Därför lär sig AXOS löpande och planerarens parametrar räknas om från modellen.
Här finns två delar: batteriets verkliga kapacitet och bilens laddprofil.
"""
from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class CapacityEstimator:
    """Uppskattar batteriets verkliga användbara kapacitet (kWh) ur energiräknare och batterinivå.

    Princip: när batterinivån har ändrats minst min_swing_pct enhetspoäng jämförs energin som gått in och ut med
    nivåändringen. Kapacitet = lagrad energi / (nivåändring / 100).

    Kyla sänker kapaciteten tillfälligt utan att batteriet är slitet. Därför gäller två olika saker:
    - Planeringen använder den AKTUELLA kapaciteten (medianen av nyliga mätningar, max 90 dygn gamla), så att
      den följer både kalla vintrar och att kapaciteten kommer tillbaka till våren.
    - En enstaka mätning som avviker mer än 25 % från medianen av de tidigare kastas (en omstart eller en räknare
      som hoppar kan ge 30 kWh för ett 16 kWh-batteri). Tre avvikande mätningar i rad som är överens följs däremot:
      då har batteriet verkligen ändrats, eller så är det kallt. Det fungerar även för ett gammalt batteri eller
      ett felaktigt inskrivet värde, eftersom jämförelsen görs mot mätningarna och inte mot det inskrivna.
    - En varning om slitage (avvikelse från inskrivet värde) bygger bara på mätningar gjorda i varmt väder
      (batteritemperatur eller utomhustemperatur om den finns, annars årstid). På vintern säger AXOS i stället att
      den väntar med att dra slutsatser.
    """
    nominal_kwh: float                    # det kunden skrev in (eller hämtades)
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    min_swing_pct: float = 30.0           # batterinivån är ofta hela procent: 30 enheter ger högst ±3 % avrundningsfel
    sub_swing_pct: float = 20.0           # mindre fönster (t.ex. ett batteri som går 40–60 %) läggs ihop per riktning
    acc_max_hours: float = 72.0           # ihoplagda fönster får inte vara äldre än så
    min_estimates: int = 3                # så många mätningar krävs innan vi litar på resultatet
    warn_below_pct: float = 70.0          # varna om kapaciteten i varmt väder är under så här stor del av inskrivet
    warn_above_pct: float = 125.0         # eller över: då är troligen inskrivet värde för lågt
    wrong_setting_below_pct: float = 55.0  # så lågt kan inte vara normalt slitage (garantin räknar med ca 60 % efter 15 år)
    warn_loss_per_year_pct: float = 6.0   # varna om batteriet tappar snabbare än så (normalt ca 2,7 % per år)
    trend_min_days: int = 120             # så lång tid måste varma mätningar spänna över för att en trend ska räknas
    low_min_days: int = 14                # "under 70 %" kräver varma mätningar som spänner över minst så här lång tid
    trend_min_samples: int = 6
    note_ratio: float = 0.10              # informera (inte varna) om aktuell kapacitet avviker så här mycket i kyla
    warm_temp_c: float = 10.0             # över detta räknas en mätning som gjord i varmt väder
    northern: bool = True                 # utan temperatur: sommar = maj till september (norra halvklotet)
    recent_days: int = 90
    keep_days: int = 400
    auto: bool = False                    # Auto: inget inskrivet värde att jämföra med, så inga varningar och vida gränser
    auto_min_kwh: float = 0.5
    auto_max_kwh: float = 300.0
    outlier_ratio: float = 0.25           # en mätning så här långt från medianen är misstänkt
    confirm_count: int = 3                # så många misstänkta i rad, överens med varandra, räknas ändå
    confirm_spread: float = 0.05          # "överens": inom 5 % av sin egen median
    rejected: int = 0                     # så många mätningar som kastats som avvikande
    _estimates: list = field(default_factory=list)      # (tid, kWh, varm?)
    _direction: dict = field(default_factory=dict)      # tid -> "c" (laddning) eller "d" (urladdning)
    _held: list = field(default_factory=list)           # misstänkta mätningar som väntar på bekräftelse
    rest_kw: float = 1.5                  # under så här mycket effekt (som husets vanliga last) räknas som lugnt
    rest_min: int = 6                     # efter en snabb laddning avslutas ett mätfönster först efter så här många minuter
    _busy_at: datetime | None = None      # senast batteriet laddade eller laddade ur med hög effekt
    _anchor: tuple[float, float, float] | None = None   # (soc, laddat_totalt, urladdat_totalt)
    _acc: dict = field(default_factory=dict)            # riktning -> [lagrad kWh, nivåändring %, första tid]
    _now: datetime | None = None

    def _is_warm(self, now: datetime, temp_c: float | None) -> bool:
        if temp_c is not None:
            return temp_c >= self.warm_temp_c
        summer = {5, 6, 7, 8, 9} if self.northern else {11, 12, 1, 2, 3}
        return now.month in summer

    def update(self, soc_pct: float, charged_total_kwh: float, discharged_total_kwh: float,
               now: datetime | None = None, temp_c: float | None = None,
               power_kw: float | None = None) -> float | None:
        """Mata in aktuella värden. Returnerar en ny mätning (kWh) när ett fönster har slutförts.

        Med batteriets effekt (power_kw) avslutas ett mätfönster aldrig mitt i en snabb laddning eller urladdning, och
        först några minuter efter den. Då har batterinivån hunnit ikapp energiräknarna, även om nivån uppdateras med
        fördröjning. Vanlig husförbrukning från batteriet (under 1,5 kW) räknas som lugnt."""
        now = now or datetime.now().astimezone()
        self._now = now
        resting = True
        if power_kw is not None:
            if abs(power_kw) >= self.rest_kw:
                self._busy_at, resting = now, False
            elif self._busy_at is not None and now - self._busy_at < timedelta(minutes=self.rest_min):
                resting = False
        if self._anchor is None:
            if resting:                                   # börja också i vila, så att nivån stämmer med räknarna
                self._anchor = (soc_pct, charged_total_kwh, discharged_total_kwh)
            return None
        soc0, ch0, dis0 = self._anchor
        d_ch, d_dis = charged_total_kwh - ch0, discharged_total_kwh - dis0
        if d_ch < 0 or d_dis < 0:                       # räknaren har nollställts: börja om
            self._anchor = (soc_pct, charged_total_kwh, discharged_total_kwh)
            self._acc.clear()                           # och inget ihoplagt fönster från före nollställningen
            return None
        d_soc = soc_pct - soc0
        if abs(d_soc) < self.sub_swing_pct or not resting:
            return None
        stored = d_ch * self.charge_efficiency - d_dis / self.discharge_efficiency
        self._anchor = (soc_pct, charged_total_kwh, discharged_total_kwh)
        if stored == 0 or (stored > 0) != (d_soc > 0):  # riktningen stämmer inte: mätningen kastas
            return None
        # Ett fönster på minst 30 enheter ger en mätning direkt. Mindre fönster (minst 20) i samma riktning läggs
        # ihop tills de tillsammans är 30, så att även ett batteri som bara går mellan 40 och 60 % blir uppmätt.
        key = "c" if d_soc > 0 else "d"
        acc = self._acc.get(key)
        if acc is None or (now - acc[2]).total_seconds() > self.acc_max_hours * 3600:
            acc = [0.0, 0.0, now]
        acc[0] += abs(stored)
        acc[1] += abs(d_soc)
        if acc[1] < self.min_swing_pct:
            self._acc[key] = acc
            return None
        self._acc.pop(key, None)
        estimate = acc[0] / (acc[1] / 100)
        low, high = ((self.auto_min_kwh, self.auto_max_kwh) if self.auto
                     else (0.3 * self.nominal_kwh, 3.0 * self.nominal_kwh))
        if not low <= estimate <= high:
            return None                                 # orimligt: kastas
        item = (now, estimate, self._is_warm(now, temp_c))
        self._direction[now] = "c" if d_soc > 0 else "d"
        recent = self._values(days=self.recent_days)
        if len(recent) >= self.min_estimates:
            med = statistics.median(recent)
            if abs(estimate / med - 1) > self.outlier_ratio:
                self._held.append(item)
                self._held = self._held[-self.confirm_count:]
                vals = [v for _, v, _ in self._held]
                hm = statistics.median(vals)
                if len(vals) < self.confirm_count or any(abs(v / hm - 1) > self.confirm_spread for v in vals):
                    self.rejected += 1
                    return None                         # avvikande: väntar på att fler mätningar säger samma sak
                # Tre i rad är överens: batteriet har verkligen ändrats (eller det är kallt). De äldre mätningarna
                # beskriver inte längre batteriet, så de nya ersätter dem.
                self._estimates = list(self._held)
                self._held = []
                self._prune(now)
                return estimate
        self._held = []
        self._estimates.append(item)
        self._prune(now)
        return estimate

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(days=self.keep_days)
        self._estimates = [e for e in self._estimates if e[0] >= cutoff]
        keep = {e[0] for e in self._estimates} | {e[0] for e in self._held}
        self._direction = {t: d for t, d in self._direction.items() if t in keep}

    def _values(self, warm_only: bool = False, days: int | None = None) -> list[float]:
        ref = self._now or datetime.now().astimezone()
        out = []
        for ts, value, warm in self._estimates:
            if warm_only and not warm:
                continue
            if days is not None and ts < ref - timedelta(days=days):
                continue
            out.append(value)
        return out

    def _by_direction(self, days: int | None = None) -> tuple[list[float], list[float]]:
        ref = self._now or datetime.now().astimezone()
        up, down = [], []
        for ts, value, _ in self._estimates:
            if days is not None and ts < ref - timedelta(days=days):
                continue
            d = self._direction.get(ts)
            (up if d == "c" else down if d == "d" else []).append(value)
        return up, down

    def _combine(self, values: list[float], up: list[float], down: list[float]) -> float:
        """Antagandet om förluster slår åt olika håll: mätningar under laddning visar lite för lite och mätningar
        under urladdning lite för mycket. Finns minst två av varje tas medianen per riktning och sedan det
        geometriska medelvärdet av dem, så att felen tar ut varandra. Annars medianen av allt."""
        if len(up) >= 2 and len(down) >= 2:
            return math.sqrt(statistics.median(up) * statistics.median(down))
        return statistics.median(values)

    @property
    def effective_kwh(self) -> float:
        """Kapaciteten planeraren ska använda NU: nyliga mätningar, annars inskrivet värde."""
        recent = self._values(days=self.recent_days)
        if len(recent) >= self.min_estimates:
            up, down = self._by_direction(days=self.recent_days)
            return round(self._combine(recent, up, down), 2)
        return self.nominal_kwh

    @property
    def health_pct(self) -> float | None:
        """Batteriets hälsa i procent av inskrivet värde, räknat på mätningar i varmt väder. Ren information."""
        warm = self._values(warm_only=True, days=self.keep_days)
        if len(warm) < self.min_estimates:
            return None
        up = [v for ts, v, w in self._estimates if w and self._direction.get(ts) == "c"]
        down = [v for ts, v, w in self._estimates if w and self._direction.get(ts) == "d"]
        return round(self._combine(warm, up, down) / self.nominal_kwh * 100, 1)

    def _warm_span_days(self) -> float:
        warm = [ts for ts, _, w in self._estimates if w]
        return (max(warm) - min(warm)).total_seconds() / 86400 if len(warm) >= 2 else 0.0

    def loss_per_year_pct(self) -> float | None:
        """Hur snabbt kapaciteten sjunker (procentenheter per år), bara från mätningar i varmt väder."""
        warm = [(ts, v) for ts, v, w in self._estimates if w]
        if len(warm) < self.trend_min_samples:
            return None
        span_days = (warm[-1][0] - warm[0][0]).total_seconds() / 86400
        if span_days < self.trend_min_days:
            return None
        t0 = warm[0][0]
        xs = [(ts - t0).total_seconds() / 86400 for ts, _ in warm]
        ys = [v for _, v in warm]
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        var = sum((x - mx) ** 2 for x in xs)
        if var == 0:
            return None
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var     # kWh per dygn
        return round(-slope * 365 / self.nominal_kwh * 100, 2)

    @property
    def status(self) -> str:
        """"lär" (för få mätningar), "ok", "kyla" (lägre men det är kallt), "fel_inställning" eller "slitage"."""
        if len(self._values(days=self.recent_days)) < self.min_estimates:
            return "lär"
        if self.auto:
            return "auto"        # inget inskrivet värde att jämföra med, så ingen varning
        health = self.health_pct
        if health is not None:
            if health > self.warn_above_pct or health < self.wrong_setting_below_pct:
                return "fel_inställning"
            if health < self.warn_below_pct and self._warm_span_days() >= self.low_min_days:
                return "slitage"
            loss = self.loss_per_year_pct()
            if loss is not None and loss > self.warn_loss_per_year_pct:
                return "slitage"
            return "ok"
        # Inga mätningar i varmt väder än: avvikelsen kan bero på kyla.
        return "kyla" if abs(self.effective_kwh / self.nominal_kwh - 1) > self.note_ratio else "ok"

    @property
    def warning(self) -> str | None:
        status = self.status
        health = self.health_pct
        if status == "fel_inställning":
            return (f"Uppmätt kapacitet är ca {health:g} % av inskrivna {self.nominal_kwh:g} kWh. "
                    "Det är så stor skillnad att inställningen troligen är fel. Kontrollera kapaciteten i "
                    "batteriets datablad eller papper, eller välj Auto så mäter AXOS den själv.")
        if status == "slitage":
            loss = self.loss_per_year_pct()
            if health is not None and health < self.warn_below_pct:
                return (f"Batteriet har ungefär {health:g} % kvar av inskriven kapacitet. "
                        "Kontrollera garantin hos tillverkaren.")
            return (f"Batteriet tappar kapacitet snabbare än normalt (ca {loss:g} % per år, normalt ca 2–3 %). "
                    "Kontrollera garantin hos tillverkaren.")
        return None

    def to_state(self) -> dict:
        return {"estimates": [[ts.isoformat(), v, w, self._direction.get(ts, "")] for ts, v, w in self._estimates],
                "anchor": list(self._anchor) if self._anchor else None}

    def restore(self, data: dict | None) -> None:
        """Läs tillbaka sparat tillstånd. Trasig data ignoreras (AXOS lär om) i stället för att krascha."""
        try:
            raw = (data or {}).get("estimates", [])
            # Bara rimliga mätningar: noll, negativt, NaN eller orimligt stort kan inte vara en kapacitet.
            raw = [e for e in raw if isinstance(e, (list, tuple)) and len(e) >= 3
                   and math.isfinite(float(e[1])) and 0 < float(e[1]) <= 1000]
            self._estimates = [(datetime.fromisoformat(e[0]), float(e[1]), bool(e[2])) for e in raw]
            self._direction = {datetime.fromisoformat(e[0]): e[3] for e in raw if len(e) > 3 and e[3] in ("c", "d")}
            # Mätfönstret börjar om efter en omstart: energiräknare och batterinivå kan ha hoppat medan AXOS var nere.
            self._anchor = None
            self._held = []
            self._drop_old_outliers()
        except (TypeError, ValueError, AttributeError, IndexError, ZeroDivisionError, statistics.StatisticsError):
            self._estimates, self._anchor = [], None

    def _drop_old_outliers(self) -> None:
        """Engångsstädning av mätningar sparade innan avvikande mätningar kastades (HEOS före 2.3.11, AXOS före 3.0.2)."""
        if len(self._estimates) < 5:
            return
        med = statistics.median(v for _, v, _ in self._estimates)
        keep = [e for e in self._estimates if abs(e[1] / med - 1) <= self.outlier_ratio]
        self.rejected += len(self._estimates) - len(keep)
        self._estimates = keep

    @property
    def note(self) -> str | None:
        if self.status == "kyla":
            return ("Kapaciteten är lägre än inskrivet men det kan bero på kyla. AXOS planerar med det aktuella "
                    "värdet och väntar med att dra slutsatser tills det har mätts i varmare väder.")
        return None


@dataclass
class EfficiencyEstimator:
    """Mäter batteriets verkliga verkningsgrad (tur och retur) ur energiräknarna.

    Princip: välj ett fönster där batteriet har gått minst ett visst varv (urladdat och laddat minst
    min_cycle_fraction av kapaciteten) och där batterinivån har kommit tillbaka nära där fönstret började. Då är
    det som gick ut jämförbart med det som gick in, och skillnaden är förlusterna. Hamnar nivån lite högre eller
    lägre räknas den kvarvarande energin med: lagrad ändring = nivåändring × kapacitet.

    Samma förenklade modell som planeraren (lika förlust vid laddning och urladdning, per håll = η):
        in * η - ut / η = lagrad ändring   =>   η = (lagrad + sqrt(lagrad² + 4 * in * ut)) / (2 * in)
    Tur och retur = η².

    Måttet är det räknarna visar: det inkluderar batteriets egen förbrukning och eventuella förluster mellan
    räknaren och cellerna, alltså det som faktiskt är förlust för din ekonomi. Det är inte samma sak som
    tillverkarens datablad, som mäter under idealiska förhållanden.

    Skydd: mätningar som är fysiskt omöjliga (över 100 % eller under 70 %) kastas. Värdet som planeraren får
    ligger alltid inom max_dev från det inskrivna (och aldrig över 99,5 % per håll). Mindre än min_estimates
    godkända mätningar räcker inte: då gäller det inskrivna värdet.
    """
    nominal: float = 0.95                  # per håll, inskrivet eller förvalt
    min_cycle_fraction: float = 0.75
    max_soc_drift_pct: float = 5.0
    max_window_days: float = 14.0
    min_estimates: int = 5
    recent_days: int = 180
    keep_days: int = 400
    rt_min: float = 0.70
    rt_max: float = 1.0
    max_dev: float = 0.10
    max_per_direction: float = 0.995
    _estimates: list = field(default_factory=list)       # (tid, tur och retur)
    _anchor: tuple[datetime, float, float, float] | None = None   # (tid, nivå, laddat_totalt, urladdat_totalt)
    _now: datetime | None = None

    def _reset(self, now: datetime, soc: float, charged: float, discharged: float) -> None:
        self._anchor = (now, soc, charged, discharged)

    def update(self, now: datetime, soc_pct: float, charged_total_kwh: float, discharged_total_kwh: float,
               capacity_kwh: float) -> float | None:
        """Mata in aktuella värden. Returnerar en ny godkänd mätning (tur och retur, 0-1) när ett fönster slutförts."""
        self._now = now
        if capacity_kwh <= 0:
            return None
        if self._anchor is None:
            self._reset(now, soc_pct, charged_total_kwh, discharged_total_kwh)
            return None
        t0, soc0, ch0, dis0 = self._anchor
        d_in, d_out = charged_total_kwh - ch0, discharged_total_kwh - dis0
        if d_in < 0 or d_out < 0 or now < t0:             # räknaren har nollställts eller klockan hoppat: börja om
            self._reset(now, soc_pct, charged_total_kwh, discharged_total_kwh)
            return None
        need = self.min_cycle_fraction * capacity_kwh
        if d_in >= need and d_out >= need and abs(soc_pct - soc0) <= self.max_soc_drift_pct:
            self._reset(now, soc_pct, charged_total_kwh, discharged_total_kwh)
            stored = (soc_pct - soc0) / 100 * capacity_kwh
            eta = (stored + math.sqrt(stored * stored + 4 * d_in * d_out)) / (2 * d_in)
            round_trip = eta * eta
            if not self.rt_min <= round_trip <= self.rt_max:
                return None
            self._estimates.append((now, round_trip))
            cutoff = now - timedelta(days=self.keep_days)
            self._estimates = [e for e in self._estimates if e[0] >= cutoff]
            return round_trip
        if (now - t0).total_seconds() > self.max_window_days * 86400:
            self._reset(now, soc_pct, charged_total_kwh, discharged_total_kwh)
        return None

    def _recent(self) -> list[float]:
        ref = self._now or datetime.now().astimezone()
        return [rt for ts, rt in self._estimates if ts >= ref - timedelta(days=self.recent_days)]

    @property
    def measurements(self) -> int:
        return len(self._estimates)

    @property
    def round_trip(self) -> float | None:
        """Uppmätt tur och retur (0-1) som medianen av nyliga mätningar, eller None medan AXOS lär sig."""
        recent = self._recent()
        if len(recent) < self.min_estimates:
            return None
        return statistics.median(recent)

    def per_direction(self) -> float | None:
        """Verkningsgraden per håll som planeraren ska använda, eller None (då gäller det inskrivna)."""
        rt = self.round_trip
        if rt is None:
            return None
        low = max(0.5, self.nominal - self.max_dev)
        return round(min(max(math.sqrt(rt), low), self.max_per_direction), 4)

    @property
    def status(self) -> str:
        """"lär" (för få mätningar), "mätt" (planeraren använder det uppmätta) eller "begränsad" (mätt värde utanför gränsen)."""
        eta = self.per_direction()
        if eta is None:
            return "lär"
        return "mätt" if abs(eta - math.sqrt(self.round_trip)) < 1e-4 else "begränsad"

    def to_state(self) -> dict:
        return {"estimates": [[ts.isoformat(), v] for ts, v in self._estimates],
                "anchor": [self._anchor[0].isoformat(), *self._anchor[1:]] if self._anchor else None}

    def restore(self, data: dict | None) -> None:
        """Läs tillbaka sparat tillstånd. Trasig data ignoreras (AXOS lär om) i stället för att krascha."""
        try:
            self._estimates = [(datetime.fromisoformat(t), float(v)) for t, v in (data or {}).get("estimates", [])
                               if math.isfinite(float(v)) and 0 < float(v) <= 1.0]
            anchor = (data or {}).get("anchor")
            self._anchor = (datetime.fromisoformat(anchor[0]), float(anchor[1]), float(anchor[2]), float(anchor[3])) if anchor else None
        except (TypeError, ValueError, IndexError, AttributeError):
            self._estimates, self._anchor = [], None


@dataclass
class EvProfile:
    """Lär sig bilens verkliga laddeffekt från de senaste laddningarna (ny bil ger ny profil)."""
    session_min_kw: float = 1.0           # under detta räknas det inte som laddning
    session_min_minutes: int = 10
    keep_sessions: int = 10
    _sessions: deque = field(default_factory=lambda: deque(maxlen=10))
    _current: list = field(default_factory=list)
    _since: datetime | None = None
    _last: datetime | None = None

    def observe(self, ev_kw: float, now: datetime) -> None:
        if ev_kw >= self.session_min_kw:
            if self._since is None:
                self._since = now
                self._current = []
            self._current.append(ev_kw)
            self._last = now
            return
        self._close(now)

    def _close(self, now: datetime) -> None:
        if self._since is not None and self._last is not None:
            minutes = (self._last - self._since).total_seconds() / 60
            if minutes >= self.session_min_minutes and self._current:
                self._sessions.append(statistics.median(self._current))
        self._since, self._last, self._current = None, None, []

    def to_state(self) -> dict:
        return {"sessions": list(self._sessions)}

    def restore(self, data: dict | None) -> None:
        try:
            self._sessions.clear()
            for v in (data or {}).get("sessions", []):
                v = float(v)
                if math.isfinite(v) and 0 < v <= 400:      # en laddning är alltid positiv
                    self._sessions.append(v)
        except (TypeError, ValueError, AttributeError):
            self._sessions.clear()

    @property
    def typical_kw(self) -> float | None:
        return round(statistics.median(self._sessions), 2) if self._sessions else None

    @property
    def profiles(self) -> list[float]:
        """Typisk laddeffekt per bil: laddningar som liknar varandra (inom 30 %) räknas som samma bil."""
        groups: list[list[float]] = []
        for value in sorted(self._sessions):
            if groups and value <= groups[-1][-1] * 1.3:
                groups[-1].append(value)
            else:
                groups.append([value])
        return [round(statistics.median(g), 2) for g in groups]

    @property
    def threshold_kw(self) -> float:
        """Över detta räknas bilen som laddande: lite under den långsammaste nyliga laddningen, aldrig under 1 kW."""
        if not self._sessions:
            return 1.5
        return round(max(1.0, 0.6 * min(self._sessions)), 2)


@dataclass
class WarningPolicy:
    """Skickar samma sorts varning högst en gång per säsong, så att ingen blir tjatad på."""
    cooldown_days: int = 120
    _sent: dict = field(default_factory=dict)

    def should_notify(self, kind: str, now: datetime) -> bool:
        last = self._sent.get(kind)
        if last is not None and now - last < timedelta(days=self.cooldown_days):
            return False
        self._sent[kind] = now
        return True

    def state(self) -> dict[str, str]:
        return {k: v.isoformat() for k, v in self._sent.items()}

    @classmethod
    def from_state(cls, data: dict[str, str], cooldown_days: int = 120) -> "WarningPolicy":
        sent = {}
        for kind, text in (data or {}).items():
            try:
                sent[kind] = datetime.fromisoformat(text)
            except (TypeError, ValueError):
                continue                       # trasig rad: hoppa över, hellre en varning för mycket än en krasch
        return cls(cooldown_days, sent)
