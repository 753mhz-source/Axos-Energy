"""Batteriets egen förbrukning när det står still (styrning, värme), mätt från hur nivån sjunker.

Ren logik utan Home Assistant. Strömmen går inte genom växelriktaren, så den syns bara som att batterinivån sakta
sjunker medan batteriets effekt är noll. AXOS mäter perioder då batteriet står helt still: har nivån sjunkit minst
2 procentenheter (nivån visas oftast i hela procent) räknas förbrukningen ut som kWh per timme. Medianen av de
senaste mätningarna (30 dygn) används i planen, så att den följer årstiden om det är en värmare.
"""
from __future__ import annotations

import math

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class StandbyLearner:
    idle_kw: float = 0.05         # under så här mycket batterieffekt står batteriet still
    min_drop_pct: float = 2.0     # så mycket måste nivån ha sjunkit innan en mätning räknas
    min_hours: float = 1.0
    max_kw: float = 0.5           # mer än så är inte egen förbrukning (sensorfel eller dold urladdning)
    keep_days: int = 30
    max_gap_min: float = 90.0     # glapp i mätningen längre än så: ingen bevisad vila, börja om
    _start: tuple[datetime, float] | None = None      # (tid, nivå) när batteriet började stå still
    _values: list = field(default_factory=list)       # [(tid, kW)]

    def observe(self, now: datetime, soc_pct: float | None, battery_kw: float | None, capacity_kwh: float) -> None:
        if soc_pct is None or battery_kw is None or capacity_kwh <= 0:
            self._start = None
            return
        if abs(battery_kw) >= self.idle_kw:
            self._start = None                         # laddar eller laddar ur: ingen mätning
            return
        if self._start is None:
            self._start = (now, soc_pct)
            self._seen = now
            return
        seen = getattr(self, "_seen", None)
        self._seen = now
        if seen is not None and (now - seen).total_seconds() > self.max_gap_min * 60:
            self._start = (now, soc_pct)      # vi vet inte vad batteriet gjorde under glappet
            return
        t0, soc0 = self._start
        if soc_pct > soc0:                             # nivån steg utan laddning: börja om
            self._start = (now, soc_pct)
            return
        drop, hours = soc0 - soc_pct, (now - t0).total_seconds() / 3600
        if drop >= self.min_drop_pct and hours >= self.min_hours:
            kw = drop / 100 * capacity_kwh / hours
            if kw <= self.max_kw:
                self._values.append((now, round(kw, 3)))
                cutoff = now - timedelta(days=self.keep_days)
                self._values = [v for v in self._values if v[0] >= cutoff][-50:]
            self._start = (now, soc_pct)

    @property
    def kw(self) -> float | None:
        """Uppmätt egen förbrukning (kW), eller None innan det finns minst två mätningar."""
        from datetime import timezone
        ref = getattr(self, "_seen", None) or datetime.now(timezone.utc)     # senaste mätningen, annars nu
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=timezone.utc)
        cutoff = ref - timedelta(days=self.keep_days)
        limit = ref + timedelta(days=1)
        fresh = [v for t, v in self._values
                 if cutoff <= (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) <= limit and 0 <= v <= self.max_kw]
        if len(fresh) < 2:
            return None                   # gamla mätningar (från en tidigare säsong) visas inte som nuvarande
        return round(statistics.median(fresh), 3)

    def to_state(self) -> dict:
        return {"values": [[t.isoformat(), v] for t, v in self._values]}

    def restore(self, data: dict | None) -> None:
        try:
            self._values = [(datetime.fromisoformat(t), float(v)) for t, v in (data or {}).get("values", [])
                            if math.isfinite(float(v)) and 0 <= float(v) <= 50]
        except (TypeError, ValueError, AttributeError):
            self._values = []
