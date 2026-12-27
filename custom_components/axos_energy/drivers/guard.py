"""Skrivskydd: skriv bara när det behövs och aldrig oftare än tillåtet.

Ren logik utan Home Assistant. Skyddar växelriktarens flashminne (Modbus) och
molnbudgeten (FoxESS Cloud tillåter 1 440 anrop per dygn).

Regler:
- Skriv inte om värdet redan är rätt (inom en tolerans).
- Skriv inte samma värde oftare än min_interval_s.
- Stanna under dagsbudgeten (om en sådan finns).
- Märk när något annat ändrar ett värde AXOS har skrivit (FoxESS-appen, molnet eller ett annat system). Händer det
  tre gånger inom en timme skriver AXOS det värdet högst var femtonde minut, i stället för att slåss om
  växelriktaren varje minut, och conflict blir sant så att AXOS kan säga till.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class WriteGuard:
    min_interval_s: int = 60
    daily_budget: int | None = None
    conflict_count: int = 3            # så många ändringar utifrån inom en timme räknas som en konflikt
    conflict_interval_s: int = 900     # då skrivs värdet högst så här ofta
    _last: dict[str, datetime] = field(default_factory=dict)
    _written: dict[str, object] = field(default_factory=dict)      # senast skrivna värde per nyckel
    _noticed: set = field(default_factory=set)                     # nycklar vars ändring utifrån redan räknats
    _overrides: list = field(default_factory=list)                 # tider då något annat ändrade ett värde
    _day: str = ""
    _count: int = 0

    def overrides_last_hour(self, now: datetime) -> int:
        self._overrides = [t for t in self._overrides if (now - t).total_seconds() < 3600]
        return len(self._overrides)

    def conflict(self, now: datetime) -> bool:
        """Sant när något annat har ändrat AXOS värden minst conflict_count gånger den senaste timmen."""
        return self.overrides_last_hour(now) >= self.conflict_count

    def _roll(self, now: datetime) -> None:
        day = now.date().isoformat()
        # Bara framåt: går klockan bakåt (till exempel en felaktig tidssynk) börjar ingen ny dagsbudget.
        if day > self._day:
            self._day, self._count = day, 0

    @property
    def writes_today(self) -> int:
        return self._count

    def decide(self, key: str, current: object, wanted: object, now: datetime,
               tolerance: float = 0.0, force: bool = False) -> tuple[bool, str]:
        """Returnerar (skriv, skäl). force kringgår intervallet men inte budgeten."""
        self._roll(now)
        if key in self._written and key not in self._noticed and not _same(current, self._written[key], tolerance):
            self._overrides.append(now)                 # någon annan har ändrat det AXOS skrev
            self._noticed.add(key)
        if _same(current, wanted, tolerance):
            return False, "redan rätt"
        if self.daily_budget is not None and self._count >= self.daily_budget:
            return False, "dagsbudgeten är slut"
        last = self._last.get(key)
        if not force and last is not None and (now - last).total_seconds() < self.min_interval_s:
            return False, "för snart efter förra skrivningen"
        if (not force and last is not None and key in self._noticed and self.conflict(now)
                and (now - last).total_seconds() < self.conflict_interval_s):
            return False, "något annat ändrar växelriktaren: väntar"
        return True, "ändring behövs"

    def record(self, key: str, now: datetime, value: object = None) -> None:
        self._roll(now)
        self._last[key] = now
        self._count += 1
        if value is not None:
            self._written[key] = value
            self._noticed.discard(key)


def _same(current: object, wanted: object, tolerance: float) -> bool:
    try:
        return abs(float(current) - float(wanted)) <= tolerance  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return str(current) == str(wanted)
