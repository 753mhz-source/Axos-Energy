"""Husets energi idag och den här månaden, räknat av AXOS själv minut för minut.

Varför: dashboarden visar sol, förbrukning, köpt och såld el, batteriets laddning och kostnaden, och det ska fungera
med alla växelriktare, inte bara de som själva har dygnsräknare. AXOS har redan solens effekt, husets effekt och
batteriets effekt (med rätt tecken, se BatterySign). Nätet räknas ur energibalansen:

    nätet = huset − solen − batteriet          (batteriet + = urladdning, nätet + = köp)

Har kunden en egen mätare för nätet används den i stället. Allt är ren Python och testas för sig.
"""
from __future__ import annotations

import math

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

FIELDS = ("solar_kwh", "load_kwh", "import_kwh", "export_kwh", "charge_kwh", "discharge_kwh", "self_solar_kwh",
          "buy_sek", "sell_sek", "import_priced_kwh", "export_priced_kwh")
MAX_GAP_S = 300          # längre uppehåll (omstart, avbrott) räknas inte som energi
MAX_KW = 150.0           # effekter över det här är mätfel (samma gräns som AXOS övriga mätningar)
VOTES_NEEDED = 3
MAX_VOTES = 6            # tak, så att en bytt sensor med omvänt tecken rättas efter några timmar
MAX_SIGN_GAP_S = 120     # en observation kräver mätningar minst varannan minut
QUARTER_S = 900          # elpriset byts varje kvart
BACKWARD_TOLERANCE_S = 6 * 3600   # ett bakåthopp större än så är en omställd klocka som gäller: räkningen börjar om


@dataclass
class BatterySign:
    """Vilket tecken betyder laddning för batteriets effektsensor? Märkena gör olika.

    AXOS lär sig det av batterinivån: stiger nivån medan effekten är klart positiv betyder positivt laddning, och tvärt
    om. Beslutet kräver tre samstämmiga observationer (en observation = minst 0,5 kW i tio minuter och minst 1 %
    ändrad nivå åt samma håll) och sparas."""
    charge_positive: bool | None = None
    votes: int = 0
    _window: list[tuple[float, float, float]] = field(default_factory=list)   # (tid, effekt, nivå)
    _contra: int = 0                                  # motsägande fönster i rad

    def feed(self, t: float, raw_kw: float | None, soc: float | None) -> None:
        # Fortsätter att titta även när tecknet är bekräftat: byts sensorn mot en med omvänt tecken ska det rättas
        # (varje motsägande tiominutersfönster tar bort en röst; vid noll börjar inlärningen om).
        if raw_kw is None or soc is None or abs(raw_kw) < 0.5:
            self._window.clear()
            return
        if self._window and (raw_kw > 0) != (self._window[-1][1] > 0):
            self._window.clear()
        if self._window and t - self._window[-1][0] > MAX_SIGN_GAP_S:
            self._window.clear()           # ett glapp i mätningen: tio minuter måste vara sammanhängande
        self._window.append((t, raw_kw, soc))
        first = self._window[0]
        if t - first[0] >= 600:
            dsoc = soc - first[2]
            if abs(dsoc) >= 1.0:
                vote = (raw_kw > 0) == (dsoc > 0)
                if self.charge_positive is None or self.charge_positive == vote:
                    self.charge_positive, self.votes = vote, min(MAX_VOTES, self.votes + 1)
                    self._contra = 0
                else:
                    # Varje motsägande fönster tar bort en röst. Har tecknet motsagts lika många gånger i rad som det
                    # hade röster byts det direkt, med de motsägande fönstren som röster (samma bevis som när tecknet
                    # lärdes första gången), så att en utbytt sensor med omvänt tecken inte behöver läras om från noll.
                    self.votes -= 1
                    self._contra = getattr(self, "_contra", 0) + 1
                    if self.votes <= 0:
                        self.charge_positive, self.votes = vote, min(MAX_VOTES, self._contra)
                        self._contra = 0
            self._window.clear()

    def signed_discharge(self, raw_kw: float | None) -> float | None:
        """Batteriets effekt med + = urladdning, eller None när tecknet inte är säkert än (tre samstämmiga
        observationer krävs innan det används)."""
        if raw_kw is None or self.charge_positive is None or self.votes < VOTES_NEEDED:
            return None
        return -raw_kw if self.charge_positive else raw_kw

    def to_dict(self) -> dict[str, Any]:
        return {"charge_positive": self.charge_positive, "votes": self.votes}

    @classmethod
    def from_dict(cls, data: Any) -> "BatterySign":
        if not isinstance(data, dict):
            return cls()
        cp = data.get("charge_positive")
        try:
            votes = int(data.get("votes", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return cls()
        if not isinstance(cp, bool) or votes < 0:
            return cls()
        return cls(charge_positive=cp, votes=min(votes, MAX_VOTES))   # samma tak som när rösterna räknas


@dataclass
class EnergyDay:
    day: str = ""                       # YYYY-MM-DD (lokal tid)
    month: str = ""                     # YYYY-MM
    today: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FIELDS, 0.0))
    this_month: dict[str, float] = field(default_factory=lambda: dict.fromkeys(FIELDS, 0.0))
    last_t: float | None = None
    months: dict[str, dict[str, float]] = field(default_factory=dict)    # tidigare månader (högst 24)
    hours_month: float = 0.0            # mätta timmar den här månaden
    currency: str | None = None         # valutan kostnaderna räknats i (None = okänd, äldre sparfil)
    battery_kw: float | None = None     # senaste (+ = urladdning)
    solar_kw: float | None = None       # senaste
    load_kw: float | None = None
    ev_kw: float | None = None
    grid_kw: float | None = None        # senaste (+ = köp)
    _buy: float | None = None           # förra mätningens pris (delen före ett kvartsskifte)
    _sell: float | None = None

    def feed(self, now: datetime, *, solar_kw: float | None, load_kw: float | None, battery_kw: float | None,
             grid_kw: float | None = None, buy_price: float | None = None, sell_price: float | None = None,
             infer_grid: bool = True) -> None:
        """Mata in en mätning (minst en gång i minuten). now ska vara i lokal tid.

        Effekten gäller hela intervallet sedan förra mätningen. Intervallet delas vid midnatt (dygn och månad) och vid
        kvartsskiften (elpriset): delen före ett kvartsskifte kostar det pris som gällde förut.
        infer_grid=False: räkna inte ut nätet ur balansen (en inställd sensor saknar värde just nu)."""
        def ok(v: float | None) -> float | None:
            return v if v is not None and v == v and abs(v) <= MAX_KW else None     # NaN och mätfel räknas inte
        solar_kw, load_kw, battery_kw, grid_kw = ok(solar_kw), ok(load_kw), ok(battery_kw), ok(grid_kw)

        def price(v: float | None) -> float | None:
            try:
                v = float(v) if v is not None else None
            except (TypeError, ValueError):
                return None
            return v if v is not None and math.isfinite(v) else None       # NaN-pris: okänt, inte gratis
        buy_price, sell_price = price(buy_price), price(sell_price)
        solar = max(0.0, solar_kw) if solar_kw is not None else None
        load = max(0.0, load_kw) if load_kw is not None else None
        if grid_kw is None and infer_grid and load is not None and battery_kw is not None:
            grid_kw = load - (solar or 0.0) - battery_kw
        self.battery_kw, self.grid_kw, self.solar_kw, self.load_kw = battery_kw, grid_kw, solar, load
        t = now.timestamp()
        last = self.last_t
        if last is not None and t <= last and last - t < BACKWARD_TOLERANCE_S:
            # Samma tid igen, eller klockan har ställts bakåt (inte sommartid: tiden här är ögonblick, inte klockslag).
            # Det som redan räknats räknas aldrig igen: räkningen väntar tills klockan passerat den senaste tiden.
            # Dygn och månad rörs inte (en kort återgång över ett månadsskifte skriver inte över förra månaden).
            return
        self.last_t = t
        prev_buy, prev_sell = self._buy, self._sell
        self._buy, self._sell = buy_price, sell_price
        if not self.day:
            self._roll(now)
        if last is None or not 0 < t - last <= MAX_GAP_S:
            self._roll(now)
            return
        # Delningspunkter: midnatt (lokal tid) och kvartsskiften. Delen före det första kvartsskiftet kostar det
        # pris som gällde då (förra mätningens pris).
        cuts = set()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        if last < midnight < t:
            cuts.add(midnight)
        q = (int(last // QUARTER_S) + 1) * QUARTER_S
        first_quarter = q if q <= t else None     # slutar intervallet precis på skiftet hör allt till förra kvarten
        while q < t:
            cuts.add(float(q))
            q += QUARTER_S
        bounds = [last, *sorted(cuts), t]
        for a, b in zip(bounds, bounds[1:]):
            # Delen före kvartsskiftet hör till förra kvarten: dess pris, eller inget pris om det var okänt.
            early = first_quarter is not None and b <= first_quarter
            buy = prev_buy if early else buy_price
            sell = prev_sell if early else sell_price
            self._roll(datetime.fromtimestamp((a + b) / 2, now.tzinfo))       # delen efter midnatt: nytt dygn
            self._add((b - a) / 3600, solar, load, battery_kw, grid_kw, buy, sell)
        self._roll(now)

    def _add(self, h: float, solar: float | None, load: float | None, battery_kw: float | None,
             grid_kw: float | None, buy_price: float | None, sell_price: float | None) -> None:
        if h <= 0:
            return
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
                add["buy_sek"], add["import_priced_kwh"] = imp * buy_price, imp
            if sell_price is not None:
                add["sell_sek"], add["export_priced_kwh"] = exp * sell_price, exp
            if solar is not None:
                add["self_solar_kwh"] = max(0.0, solar * h - exp)      # solel som inte såldes
        self.hours_month += h
        for key, value in add.items():
            self.today[key] = self.today.get(key, 0.0) + value
            self.this_month[key] = self.this_month.get(key, 0.0) + value

    def _roll(self, now: datetime) -> None:
        """Nytt dygn eller ny månad: börja om (den gamla månaden sparas)."""
        day, month = now.strftime("%Y-%m-%d"), now.strftime("%Y-%m")
        if day != self.day:
            self.day, self.today = day, dict.fromkeys(FIELDS, 0.0)
        if month != self.month:
            if self.month and any(self.this_month.values()):
                self.months[self.month] = {**dict(self.this_month),
                                           "hours": round(self.hours_month, 2)}
                for old in sorted(self.months)[:-24]:
                    del self.months[old]
            self.month, self.this_month, self.hours_month = month, dict.fromkeys(FIELDS, 0.0), 0.0

    def average_buy_price(self) -> float | None:
        """Snittpriset för det som köptes medan priset var känt (köp utan känt pris sänker inte snittet)."""
        imp = self.today.get("import_priced_kwh", 0.0)
        return self.today["buy_sek"] / imp if imp > 0.05 else None

    def price_coverage(self) -> float | None:
        """Hur stor del av dagens köpta el som hade ett känt pris (0–1)."""
        imp = self.today["import_kwh"]
        return min(1.0, self.today.get("import_priced_kwh", 0.0) / imp) if imp > 0.05 else None

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day, "month": self.month, "today": self.today, "this_month": self.this_month,
                "last_t": self.last_t, "months": self.months, "hours_month": self.hours_month,
                "buy": self._buy, "sell": self._sell, "currency": self.currency}

    def set_currency(self, currency: str | None) -> None:
        """Hemmets valuta. Har den bytts sedan kostnaderna sparades nollas alla belopp (dag, månad och tidigare
        månader), så att kronor och euro aldrig blandas. Energin (kWh) behålls. En sparfil utan valuta kommer från
        en version före 4.0, då allt räknades i kronor. En ogiltig valutakod ändrar ingenting."""
        from .money import valid_currency
        cur = valid_currency(currency)
        if cur is None:
            return
        old = self.currency or "SEK"
        if old != cur:
            money = ("buy_sek", "sell_sek", "import_priced_kwh", "export_priced_kwh")   # snittpriset räknas om
            for d in (self.today, self.this_month, *self.months.values()):
                for k in list(d):
                    if k in money:
                        d[k] = 0.0
            self._buy = self._sell = None
        self.currency = cur

    def all_months(self) -> dict[str, dict[str, float]]:
        """Alla månader inklusive den pågående."""
        out = dict(self.months)
        if self.month:
            out[self.month] = {**dict(self.this_month), "hours": round(self.hours_month, 2)}
        return out

    @classmethod
    def from_dict(cls, data: Any) -> "EnergyDay":
        if not isinstance(data, dict):
            return cls()
        try:
            obj = cls(day=str(data.get("day", "")), month=str(data.get("month", "")),
                      last_t=float(data["last_t"]) if data.get("last_t") is not None else None,
                      hours_month=float(data.get("hours_month", 0.0) or 0.0))
            def fin(v: Any) -> float:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    return 0.0
                return v if math.isfinite(v) else 0.0       # NaN eller oändligt sparat: räknas som noll
            if obj.last_t is not None and not math.isfinite(obj.last_t):
                obj.last_t = None
            for attr, key in (("_buy", "buy"), ("_sell", "sell")):
                raw = data.get(key)
                ok_price = isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw)
                setattr(obj, attr, float(raw) if ok_price else None)
            obj.hours_month = fin(obj.hours_month)
            cur = data.get("currency")
            obj.currency = str(cur).upper() if isinstance(cur, str) and cur.strip() else None
            months = data.get("months") or {}
            if isinstance(months, dict):
                obj.months = {str(k): {kk: fin(vv) for kk, vv in v.items()} for k, v in months.items()
                              if isinstance(v, dict)}
            for name in ("today", "this_month"):
                src = data.get(name)
                if not isinstance(src, dict):
                    src = {}
                vals = {k: fin(src.get(k, 0.0)) for k in FIELDS}
                for k in vals:
                    if k.endswith("_kwh") or k == "hours":
                        vals[k] = max(0.0, vals[k])          # energi kan inte vara negativ
                getattr(obj, name).update(vals)
                # Sparat av en äldre version: allt köpt hade pris (så räknade AXOS då).
                if "import_priced_kwh" not in src:
                    getattr(obj, name)["import_priced_kwh"] = getattr(obj, name)["import_kwh"]
                if "export_priced_kwh" not in src:
                    getattr(obj, name)["export_priced_kwh"] = getattr(obj, name)["export_kwh"]
                d = getattr(obj, name)
                d["import_priced_kwh"] = min(d["import_priced_kwh"], d["import_kwh"])   # aldrig mer prissatt än köpt
                d["export_priced_kwh"] = min(d["export_priced_kwh"], d["export_kwh"])
            return obj
        except (TypeError, ValueError, AttributeError, OverflowError):
            return cls()
