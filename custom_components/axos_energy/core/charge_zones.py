"""Fart-zoner: hur mycket laddeffekt batteriet tar nära fullt (78–90 % och 90–100 %).

Ren logik utan Home Assistant. Under 78 % lär sig PowerLimitLearner batteriets tak. Ovanför bromsar batteriet själv
laddningen, och hur mycket skiljer mellan batterier och med temperaturen. Därför mäter AXOS det: varje minut med
nätladdning där batteriet tog mindre än AXOS bad om (räknat på nätsidan, med omvandlingsförlusten) sparas för den
zon nivån låg i. Tar batteriet allt AXOS ber om, och det är minst så mycket som zonen redan säger, sparas det också,
så att zonens värde kan stiga igen när det blir varmare. Med minst tio sådana minuter i en zon räknar planen med medianen. Bara de senaste 14 dygnen
används, så att värdet följer årstiden.

Planen får punkterna (nivå %, kW) och låter laddningen sjunka längs dem när batteriet blir fullare.
"""
from __future__ import annotations

import math

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta

ZONES = ((78.0, 90.0, 84.0), (90.0, 100.0, 95.0))     # (från %, till %, punktens nivå i planen)


@dataclass
class ChargeZones:
    min_samples: int = 10
    keep_days: int = 14
    limited_ratio: float = 0.9      # under 90 % av begärd effekt räknas som att batteriet bromsade
    min_command_kw: float = 1.0
    _samples: dict = field(default_factory=lambda: {i: [] for i in range(len(ZONES))})   # zon -> [(tid, kW)]

    def observe(self, now: datetime, commanded_kw: float, actual_kw: float | None, soc_pct: float | None,
                efficiency: float = 0.95) -> None:
        # Gamla observationer gäller i keep_days dagar, även för zoner som inte mätts på länge.
        cutoff = now - timedelta(days=self.keep_days)
        for i in self._samples:
            if self._samples[i] and self._samples[i][0][0] < cutoff:
                self._samples[i] = [s for s in self._samples[i] if s[0] >= cutoff]
        if actual_kw is None or soc_pct is None or commanded_kw < self.min_command_kw:
            return
        delivered = abs(actual_kw) / max(0.5, min(1.0, efficiency))     # samma skala som det AXOS begär
        if delivered < max(0.2, commanded_kw * 0.1):
            return      # batteriet laddade inte alls: kommandot verkade inte (inte att det bromsade), lär inget
        limited = delivered < commanded_kw * self.limited_ratio
        for i, (lo, hi, _) in enumerate(ZONES):
            if lo <= soc_pct < hi or (hi == 100.0 and soc_pct >= 100.0):
                known = self.zone_kw(i)
                # Batteriet bromsade: det är zonens fart. Tog det allt AXOS bad om, och det var minst zonens nuvarande
                # värde, klarar batteriet mer än AXOS tror: det räknas också, så att värdet kan stiga igen.
                if not limited and (known is None or commanded_kw < known * 1.02):
                    return
                if self._samples[i] and abs((now - self._samples[i][-1][0]).total_seconds()) < 30:
                    return      # samma ögonblick igen (upprepat anrop): inte en ny, oberoende mätning
                self._samples[i].append((now, round(delivered, 3)))
                cutoff = now - timedelta(days=self.keep_days)
                self._samples[i] = [s for s in self._samples[i] if s[0] >= cutoff][-2000:]
                return

    def zone_kw(self, i: int) -> float | None:
        values = [v for _, v in self._samples.get(i, [])]
        if len(values) < self.min_samples:
            return None
        return round(statistics.median(values), 2)

    def points(self, top_kw: float) -> list[tuple[float, float]]:
        """Kurvan för planen: (78 %, tak), sedan uppmätta zoner. Tom lista när inget är uppmätt än."""
        pts, last = [], top_kw
        for i, (lo, _, at) in enumerate(ZONES):
            kw = self.zone_kw(i)
            if kw is None:
                continue
            kw = min(kw, last)
            pts.append((at, kw))
            last = kw
        return [(ZONES[0][0], top_kw), *pts] if pts else []

    def to_state(self) -> dict:
        return {str(i): [[t.isoformat(), v] for t, v in s] for i, s in self._samples.items()}

    def restore(self, data: dict | None) -> None:
        try:
            self._samples = {i: [(datetime.fromisoformat(t), float(v)) for t, v in (data or {}).get(str(i), [])
                                 if math.isfinite(float(v)) and 0 <= float(v) <= 1000]
                             for i in range(len(ZONES))}
            # Mätningar äldre än keep_days gäller inte längre, även om ingen ny laddning har skett sedan omstarten.
            from datetime import timezone
            cutoff = datetime.now(timezone.utc) - timedelta(days=self.keep_days)
            # En sparad tid utan tidszon (äldre eller ändrat tillstånd) tolkas som UTC och sparas med tidszon, så att
            # den går att jämföra med nya mätningar.
            self._samples = {i: [(t if t.tzinfo else t.replace(tzinfo=timezone.utc), v) for t, v in vals]
                             for i, vals in self._samples.items()}
            self._samples = {i: [(t, v) for t, v in vals if t >= cutoff] for i, vals in self._samples.items()}
        except (TypeError, ValueError, AttributeError):
            self._samples = {i: [] for i in range(len(ZONES))}
