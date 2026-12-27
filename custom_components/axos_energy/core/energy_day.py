"""Husets energi idag och den här månaden, räknat av AXOS själv minut för minut.

Varför: dashboarden visar sol, förbrukning, köpt och såld el, batteriets laddning och kostnaden, och det ska fungera
med alla växelriktare, inte bara de som själva har dygnsräknare. AXOS har redan solens effekt, husets effekt och
batteriets effekt (med rätt tecken, se BatterySign). Nätet räknas ur energibalansen:

    nätet = huset − solen − batteriet          (batteriet + = urladdning, nätet + = köp)

Har kunden en egen mätare för nätet används den i stället. Allt är ren Python och testas för sig.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

FIELDS = ("solar_kwh", "load_kwh", "import_kwh", "export_kwh", "charge_kwh", "discharge_kwh", "self_solar_kwh",
          "buy_sek", "sell_sek")
MAX_GAP_S = 300          # längre uppehåll (omstart, avbrott) räknas inte som energi


@dataclass
class BatterySign:
    """Vilket tecken betyder laddning för batteriets effektsensor? Märkena gör olika.

    AXOS lär sig det av batterinivån: stiger nivån medan effekten är klart positiv betyder positivt laddning, och tvärt
    om. Beslutet kräver tre samstämmiga observationer (en observation = minst 0,5 kW i tio minuter och minst 1 %
    ändrad nivå åt samma håll) och sparas."""
    charge_positive: bool | None = None
    votes: int = 0
    _window: list[tuple[float, float, float]] = field(default_factory=list)   # (tid, effekt, nivå)

    def feed(self, t: float, raw_kw: float | None, soc: float | None) -> None:
        if self.charge_positive is not None and self.votes >= 3:
            return
        if raw_kw is None or soc is None or abs(raw_kw) < 0.5:
            self._window.clear()
            return
        if self._window and (raw_kw > 0) != (self._window[-1][1] > 0):
            self._window.clear()
        self._window.append((t, raw_kw, soc))
        first = self._window[0]
        if t - first[0] >= 600:
            dsoc = soc - first[2]
            if abs(dsoc) >= 1.0:
                vote = (raw_kw > 0) == (dsoc > 0)
                if self.charge_positive is None or self.charge_positive == vote:
                    self.charge_positive, self.votes = vote, self.votes + 1
                else:
                    self.votes -= 1
                    if self.votes <= 0:
                        self.charge_positive, self.votes = None, 0
            self._window.clear()

    def signed_discharge(self, raw_kw: float | None) -> float | None:
        """Batteriets effekt med + = urladdning, eller None när tecknet inte är känt än."""
        if raw_kw is None or self.charge_positive is None:
            return None
        return -raw_kw if self.charge_positive else raw_kw

    def to_dict(self) -> dict[str, Any]:
        return {"charge_positive": self.charge_positive, "votes": self.votes}

    @classmethod
    def from_dict(cls, data: Any) -> "BatterySign":
        if not isinstance(data, dict):
            return cls()
        cp = data.get("charge_positive")
        return cls(charge_positive=cp if isinstance(cp, bool) else None, votes=int(data.get("votes", 0) or 0))


@dataclass
class EnergyDay:
    day: str = ""                       # YYYY-MM-DD (lokal tid)
    month: str = ""                     # YYYY-MM
    today: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FIELDS, 0.0))
    this_month: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FIELDS, 0.0))
    last_t: float | None = None
    months: dict[str, dict[str, float]] = field(default_factory=dict)    # tidigare månader (högst 24)
    hours_month: float = 0.0            # mätta timmar den här månaden
    battery_kw: float | None = None     # senaste (+ = urladdning)
    solar_kw: float | None = None       # senaste
    load_kw: float | None = None
    ev_kw: float | None = None
    grid_kw: float | None = None        # senaste (+ = köp)

    def feed(self, now: datetime, *, solar_kw: float | None, load_kw: float | None, battery_kw: float | None,
             grid_kw: float | None = None, buy_price: float | None = None, sell_price: float | None = None) -> None:
        """Mata in en mätning (minst en gång i minuten). now ska vara i lokal tid."""
        solar = max(0.0, solar_kw) if solar_kw is not None else None
        load = max(0.0, load_kw) if load_kw is not None else None
        if grid_kw is None and load is not None and battery_kw is not None:
            grid_kw = load - (solar or 0.0) - battery_kw
        self.battery_kw, self.grid_kw, self.solar_kw, self.load_kw = battery_kw, grid_kw, solar, load
        t = now.timestamp()
        last, self.last_t = self.last_t, t
        if not self.day:
            self._roll(now)
        if last is None or not 0 < t - last <= MAX_GAP_S:
            self._roll(now)
            return
        h = (t - last) / 3600
        self.hours_month += h
        add: dict[str, float] = {}
        if solar is not None:
            add["solar_kwh"] = solar * h
        if load is not None:
            add["load_kwh"] = load * h
        if battery_kw is not None:
            add["discharge_kwh"] = max(0.0, battery_kw) * h
            add["charge_kwh"] = max(0.0, -battery_kw) * h
        if grid_kw is not None:
            imp, exp = max(0.0, grid_kw) * h, max(0.0, -grid_kw) * h
            add["import_kwh"], add["export_kwh"] = imp, exp
            if buy_price is not None:
                add["buy_sek"] = imp * buy_price
            if sell_price is not None:
                add["sell_sek"] = exp * sell_price
            if solar is not None:
                add["self_solar_kwh"] = max(0.0, solar * h - exp)      # solel som inte såldes
        for key, value in add.items():
            if value == value and abs(value) < 1e4:                     # NaN och orimliga värden räknas inte
                self.today[key] += value
                self.this_month[key] += value
        self._roll(now)        # intervallet som slutar vid midnatt hör till dygnet som tog slut

    def _roll(self, now: datetime) -> None:
        """Nytt dygn eller ny månad: börja om (den gamla månaden sparas)."""
        day, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
        if day != self.day:
            self.day, self.today = day, dict.fromkeys(FIELDS, 0.0)
        if month != self.month:
            if self.month and any(self.this_month.values()):
                self.months[self.month] = {**{k: round(v, 3) for k, v in self.this_month.items()},
                                           "hours": round(self.hours_month, 2)}
                for old in sorted(self.months)[:-24]:
                    del self.months[old]
            self.month, self.this_month, self.hours_month = month, dict.fromkeys(FIELDS, 0.0), 0.0

    def average_buy_price(self) -> float | None:
        imp = self.today["import_kwh"]
        return self.today["buy_sek"] / imp if imp > 0.05 else None

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day, "month": self.month, "today": self.today, "this_month": self.this_month,
                "last_t": self.last_t, "months": self.months, "hours_month": self.hours_month}

    def all_months(self) -> dict[str, dict[str, float]]:
        """Alla månader inklusive den pågående."""
        out = dict(self.months)
        if self.month:
            out[self.month] = {**{k: round(v, 3) for k, v in self.this_month.items()}, "hours": round(self.hours_month, 2)}
        return out

    @classmethod
    def from_dict(cls, data: Any) -> "EnergyDay":
        if not isinstance(data, dict):
            return cls()
        try:
            obj = cls(day=str(data.get("day", "")), month=str(data.get("month", "")),
                      last_t=float(data["last_t"]) if data.get("last_t") is not None else None,
                      hours_month=float(data.get("hours_month", 0.0) or 0.0))
            months = data.get("months") or {}
            if isinstance(months, dict):
                obj.months = {str(k): {kk: float(vv) for kk, vv in v.items()} for k, v in months.items()
                              if isinstance(v, dict)}
            for name in ("today", "this_month"):
                src = data.get(name) or {}
                getattr(obj, name).update({k: float(src.get(k, 0.0)) for k in FIELDS})
            return obj
        except (TypeError, ValueError):
            return cls()
