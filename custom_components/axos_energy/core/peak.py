"""Effektavgift: håller koll på månadens effekttoppar och hjälper planen och styrningen att hålla nere dem.

Ren logik utan Home Assistant.

Så räknar de flesta nätbolag: varje timme (eller kvart) får en medeleffekt från nätet. Avgiften för månaden är
priset per kW gånger snittet av de N högsta topparna. Ofta räknas bara en topp per dygn, bara vissa timmar
(t.ex. vardagar 07-19), bara vissa månader (t.ex. november-mars), och ibland räknas natten bara till en del.

Det viktiga för styrningen: ett nytt värde kostar bara något om det hamnar bland de N högsta. Allt under den
N:e högsta toppen hittills i månaden är gratis. Har en topp redan blivit hög räknas den bara som en av N, så det
lönar sig fortfarande att hålla de andra nere. Den gränsen kallas här tröskeln.

Planen får för varje dygn en bas: det högsta som redan räknas för dygnet, eller tröskeln om den är högre. Varje
kW över basen kostar priset delat med N. Det stämmer exakt när ett nytt dygn tar plats bland de N högsta, och är
en försiktig uppskattning när flera dygn i samma plan går över tröskeln.

Helgdagar räknas som vardagar (AXOS känner inte till alla nätbolags helgdagslistor). Det gör att AXOS kapar
toppar även en helgdag, vilket kostar lite batteri men aldrig ger en dyrare effektavgift.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

NIGHT_START_H = 22
NIGHT_END_H = 6


@dataclass(frozen=True)
class PeakRules:
    enabled: bool = False
    price_high_kw: float = 0.0           # kr per kW och månad, under högsäsong
    price_low_kw: float = 0.0            # kr per kW och månad, övriga månader (0 = ingen effektavgift då)
    high_months: tuple[int, ...] = (1, 2, 3, 11, 12)
    count: int = 3                       # så många toppar ingår i snittet
    one_per_day: bool = True             # högst en topp per dygn
    start_h: int = 0                     # timmar som räknas: start_h <= timme < end_h (0 och 24 = hela dygnet)
    end_h: int = 24
    weekdays_only: bool = False
    night_factor: float = 1.0            # andel av effekten som räknas kl 22-06 (t.ex. 0,5)
    period_min: int = 60                 # mätperiod: timme (60) eller kvart (15)
    target_kw: float = 0.0               # egen maxnivå: toppar upp till hit är okej, batteriet sparas till det som går över

    @property
    def period_h(self) -> float:
        return 0.25 if self.period_min == 15 else 1.0

    def price(self, month: int) -> float:
        return max(0.0, self.price_high_kw if month in self.high_months else self.price_low_kw)

    def weight(self, moment: datetime) -> float:
        """Hur stor del av effekten som räknas för en period som börjar vid moment (lokal tid). 0 = räknas inte."""
        if not self.enabled or self.count < 1 or self.price(moment.month) <= 0:
            return 0.0
        if self.weekdays_only and moment.weekday() >= 5:
            return 0.0
        h = moment.hour
        start, end = int(self.start_h) % 24, int(self.end_h)
        inside = (start <= h < end) if end > start else (h >= start or h < end % 24) if end % 24 != start else True
        if not inside:
            return 0.0
        if h >= NIGHT_START_H or h < NIGHT_END_H:
            return max(0.0, min(1.0, self.night_factor))
        return 1.0

    def period_start(self, moment: datetime) -> datetime:
        if self.period_min == 15:
            return moment.replace(minute=moment.minute - moment.minute % 15, second=0, microsecond=0)
        return moment.replace(minute=0, second=0, microsecond=0)

    @classmethod
    def from_conf(cls, conf: dict[str, Any]) -> "PeakRules":
        def num(key: str, default: float) -> float:
            try:
                value = float(conf.get(key, default))
            except (TypeError, ValueError):
                return default
            return value if math.isfinite(value) else default
        months = conf.get("peak_months", ["1", "2", "3", "11", "12"])
        try:
            high = tuple(sorted({int(m) for m in months if 1 <= int(m) <= 12}))
        except (TypeError, ValueError):
            high = (1, 2, 3, 11, 12)
        return cls(enabled=bool(conf.get("peak_enabled", False)),
                   price_high_kw=num("peak_price_kw", 0.0), price_low_kw=num("peak_price_low_kw", 0.0),
                   high_months=high, count=min(10, max(1, int(num("peak_count", 3)))),
                   one_per_day=bool(conf.get("peak_one_per_day", True)),
                   start_h=int(num("peak_start_h", 0)), end_h=int(num("peak_end_h", 24)),
                   weekdays_only=bool(conf.get("peak_weekdays_only", False)),
                   night_factor=num("peak_night_factor", 1.0),
                   period_min=15 if int(num("peak_period_min", 60)) == 15 else 60,
                   target_kw=max(0.0, num("peak_target_kw", 0.0)))


@dataclass
class PeakTracker:
    """Månadens toppar, mätta på nätets effekt. Sparas mellan omstarter."""
    rules: PeakRules = field(default_factory=PeakRules)
    month: str = ""                                  # "2026-12"
    peaks: list[dict[str, Any]] = field(default_factory=list)   # [{"key", "kw", "at"}], räknade (viktade) toppar
    period: str = ""                                 # pågående period (isoformat för starten)
    energy_kwh: float = 0.0                          # nätets energi hittills i perioden
    covered_h: float = 0.0                           # hur stor del av perioden som mätts
    _last: datetime | None = None
    _last_kw: float | None = None

    # ---- mätning ----
    def record(self, now: datetime, import_kw: float | None) -> None:
        """Mata in nätets effekt (kW, positivt = köp). Anropas ungefär varje minut, med lokal tid."""
        try:
            kw = float(import_kw) if import_kw is not None else math.nan
        except (TypeError, ValueError):
            kw = math.nan
        if not math.isfinite(kw) or kw > 1000:          # saknas, trasigt eller orimligt (W i stället för kW?)
            self._last, self._last_kw = None, None
            return
        kw = max(0.0, kw)
        # Nycklar och vikter i lokal tid, men all tidsräkning i UTC: annars blir minuterna fel när klockan ställs om.
        utc = now.astimezone(timezone.utc) if now.tzinfo else now
        if self._last is not None and utc <= self._last and (self._last - utc).total_seconds() < 6 * 3600:
            # Samma tid igen eller en klocka som ställts bakåt: redan räknad tid räknas inte igen, och en kort återgång
            # över ett månadsskifte tar inte bort månadens toppar. Räkningen fortsätter när klockan passerat igen.
            return
        start = self.rules.period_start(now)
        start_utc = start.astimezone(timezone.utc) if start.tzinfo else start
        key = start.isoformat()
        if not _same_moment(key, self.period):
            # Den del av minuten som hör till förra perioden räknas dit, även vid ett månadsskifte.
            if (self.period and self._last is not None and self._last_kw is not None and self._last < start_utc
                    and (utc - self._last).total_seconds() <= 300):
                # Bara om mätningen fortsatte (högst fem minuter mellan): efter ett avbrott gissas inget.
                gap = (start_utc - self._last).total_seconds() / 3600
                self.energy_kwh += self._last_kw * gap
                self.covered_h += gap
                self._last = start_utc
            self._finish()
            self.period, self.energy_kwh, self.covered_h = key, 0.0, 0.0
        month = f"{now.year:04d}-{now.month:02d}"
        if month != self.month:
            self.month, self.peaks = month, []
        if self._last is not None and self._last_kw is not None and utc > self._last:
            gap = (utc - self._last).total_seconds() / 3600
            if gap <= 5 / 60:                         # längre glapp: Home Assistant var nere, gissa inte
                self.energy_kwh += (self._last_kw + kw) / 2 * gap
                self.covered_h += gap
        self._last, self._last_kw = utc, kw

    def _finish(self) -> None:
        """Avsluta pågående period och spara toppen om den räknas."""
        if not self.period:
            return
        start = datetime.fromisoformat(self.period)
        length = self.rules.period_h
        if self.covered_h < 0.25 * length:
            return                                    # för lite mätt för att säga något
        avg = self.energy_kwh / self.covered_h
        weighted = avg * self.rules.weight(start)
        if weighted <= 0:
            return
        self._add(start, weighted)

    def _add(self, start: datetime, kw: float) -> None:
        key = start.date().isoformat() if self.rules.one_per_day else start.isoformat()
        for p in self.peaks:
            if p["key"] == key:
                if kw > p["kw"]:
                    p["kw"], p["at"] = round(kw, 3), start.isoformat()
                break
        else:
            self.peaks.append({"key": key, "kw": round(kw, 3), "at": start.isoformat()})
        self.peaks.sort(key=lambda p: -p["kw"])
        del self.peaks[max(self.rules.count, 10) + 31:]

    # ---- det planen och styrningen behöver ----
    def top(self) -> list[dict[str, Any]]:
        return self.peaks[: self.rules.count]

    def threshold_kw(self) -> float:
        """Den N:e högsta toppen hittills. Under den kostar en ny topp ingenting. 0 tills N toppar finns."""
        top = self.top()
        return top[-1]["kw"] if len(top) >= self.rules.count else 0.0

    def counted_for(self, day: date) -> float:
        """Det högsta som redan räknats för ett dygn (0 om inget)."""
        if not self.rules.one_per_day:
            return 0.0
        key = day.isoformat()
        return next((p["kw"] for p in self.peaks if p["key"] == key), 0.0)

    def base_kw(self, day: date) -> float:
        return max(self.threshold_kw(), self.counted_for(day), self.rules.target_kw)

    def average_kw(self) -> float:
        """Snittet som avgiften räknas på (saknade toppar räknas som 0, som på fakturan i början av månaden)."""
        return sum(p["kw"] for p in self.top()) / self.rules.count

    def fee_so_far(self, month: int) -> float:
        return round(self.rules.price(month) * self.average_kw(), 2)

    def period_avg_so_far(self) -> float | None:
        return self.energy_kwh / self.covered_h if self.covered_h > 0 else None

    # ---- lagring ----
    def to_dict(self) -> dict[str, Any]:
        return {"month": self.month, "peaks": self.peaks, "period": self.period,
                "energy_kwh": round(self.energy_kwh, 5), "covered_h": round(self.covered_h, 5)}

    def load(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        try:
            self.month = str(data.get("month", ""))
            self.peaks = [{"key": str(p["key"]), "kw": float(p["kw"]), "at": str(p["at"])}
                          for p in data.get("peaks", [])
                          if isinstance(p, dict) and math.isfinite(float(p["kw"])) and 0 <= float(p["kw"]) <= 1000]
            self.peaks.sort(key=lambda p: -p["kw"])
            if self.rules.one_per_day:
                # En topp per dygn: finns samma dygn flera gånger i en sparfil gäller bara den högsta.
                seen, unique = set(), []
                for p in self.peaks:
                    if p["key"][:10] not in seen:
                        seen.add(p["key"][:10])
                        unique.append(p)
                self.peaks = unique
            self.period = str(data.get("period", ""))
            self.energy_kwh = float(data.get("energy_kwh", 0.0))
            self.covered_h = float(data.get("covered_h", 0.0))
            if not (math.isfinite(self.energy_kwh) and math.isfinite(self.covered_h)) \
                    or self.energy_kwh < 0 or self.covered_h < 0:
                self.energy_kwh, self.covered_h = 0.0, 0.0
        except (KeyError, TypeError, ValueError, AttributeError):
            self.month, self.peaks, self.period, self.energy_kwh, self.covered_h = "", [], "", 0.0, 0.0


def plan_input(rules: PeakRules, tracker: PeakTracker, slot_starts: list[datetime], now: datetime,
               tz: Any = None) -> dict[str, Any] | None:
    """Det optimeraren behöver: vikt, period och dygn för varje kvart, bas per dygn och redan köpt energi."""
    if not rules.enabled:
        return None
    weights, periods, groups, prices = [], [], [], {}
    base: dict[str, float] = {}
    current_month = (now.year, now.month)
    for start in slot_starts:
        zone = tz or now.tzinfo
        local = start.astimezone(zone) if zone else start
        w = rules.weight(local)
        p_start = rules.period_start(local)
        weights.append(round(w, 4))
        periods.append(p_start.isoformat())
        group = local.date().isoformat() if rules.one_per_day else p_start.isoformat()
        groups.append(group)
        if group not in base:
            if (local.year, local.month) == current_month:
                base[group] = tracker.base_kw(local.date()) if rules.one_per_day else max(tracker.threshold_kw(), rules.target_kw)
            else:
                base[group] = rules.target_kw        # ny månad: de första topparna räknas fullt ut (över maxnivån)
            prices[group] = rules.price(local.month) / rules.count
    if not any(weights):
        return None
    current = tracker.period if tracker.period and _same_moment(tracker.period, rules.period_start(now).isoformat()) else ""
    first = periods[0] if periods else ""
    so_far = tracker.energy_kwh
    if current and slot_starts and tracker.covered_h > 0:
        # Den första kvarten i planen räknas redan fullt ut av optimeraren. Den del av den som redan gått finns
        # också i den mätta energin: dra bort den, så att den inte räknas två gånger.
        elapsed_h = max(0.0, min((now - slot_starts[0]).total_seconds() / 3600, tracker.covered_h))
        so_far = max(0.0, so_far - tracker.energy_kwh / tracker.covered_h * elapsed_h)
    return {"weights": weights, "periods": periods, "groups": groups, "base_kw": base,
            "price_per_kw": prices, "period_h": rules.period_h,
            # Energin som redan köpts i den pågående perioden räknas in i periodens snitt.
            "energy_so_far": {first: round(so_far, 4)} if current and _same_moment(current, first) else {}}


@dataclass
class PeakGuard:
    """Realtidsvakt: håller den pågående perioden under den gräns planen räknat med.

    Gränsen är det högsta av dygnets bas och det planen själv valde för perioden (planen kan ha bestämt att en högre
    topp är värd det, t.ex. för att bilen ska bli klar). Vakten räknar ut hur mycket nätet får ta resten av perioden
    och sänker batteriets nätladdning därefter. Tar huset självt mer än så får batteriet hjälpa till."""
    margin_kw: float = 0.2
    hold_min: float = 10.0                # saknas nätmätningen en stund: räkna med senaste värdet så här länge
    cap_kw: float | None = None
    over: bool = False
    limit_kw: float | None = None
    _house: float | None = None
    _house_at: datetime | None = None
    room_kw: float | None = None          # marginal just nu (kan vara negativ), för laddströmmen

    def update(self, now: datetime, rules: PeakRules, tracker: PeakTracker, *, house_import_kw: float | None,
               planned_kw: float | None = None) -> float | None:
        self.cap_kw, self.over, self.limit_kw = None, False, None
        self.room_kw = None
        if house_import_kw is not None:
            self._house, self._house_at = house_import_kw, now
        elif self._house_at is not None and timedelta(0) <= now - self._house_at <= timedelta(minutes=self.hold_min):
            house_import_kw = self._house             # kort bortfall: behåll gränsen med senaste kända värdet
        w = rules.weight(now)
        if w <= 0 or house_import_kw is None:
            return None
        start = rules.period_start(now)
        if not _same_moment(tracker.period, start.isoformat()):
            return None
        limit = max(tracker.base_kw(now.date()) if rules.one_per_day else max(tracker.threshold_kw(), rules.target_kw),
                    planned_kw or 0.0)
        if limit <= 0:
            return None                               # början av månaden: planen sköter det, ingen gräns att hålla
        self.limit_kw = round(limit, 3)
        length = rules.period_h
        remaining = max((start + timedelta(hours=length) - now).total_seconds() / 3600, 1 / 60)
        allowed_energy = (limit - self.margin_kw) / w * length       # kWh från nätet som ryms under gränsen
        rest_avg = (allowed_energy - tracker.energy_kwh) / remaining  # tillåten medeleffekt resten av perioden
        room = rest_avg - max(0.0, house_import_kw)
        self.room_kw = round(room, 3)
        self.over = room < 0
        self.cap_kw = round(max(0.0, room), 2)
        return self.cap_kw


def _same_moment(a: str, b: str) -> bool:
    try:
        return datetime.fromisoformat(a) == datetime.fromisoformat(b)
    except ValueError:
        return False
