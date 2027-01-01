"""Jämförelse: vad hade huset kostat med olika batteristyrning? Ren logik utan Home Assistant.

Alla system räknas på SAMMA hus (samma förbrukning, sol och elpris) och med SAMMA batterimodell
(kapacitet, effekt, verkningsgrad, slitage), var och ett med ett eget virtuellt batteri:

  no_battery  Solceller men inget batteri.
  self_use    Batteriet täcker bara husets egen förbrukning (som växelriktarens normalläge).
  axos        Följer AXOS plan (arbetsläge och effekt), med samma regler som styrningen.
  other       Valfritt annat system, t.ex. EMHASS: följer batterieffekten i en sensor (AXOS hittar EMHASS själv).

Rättvisa: det andra systemet räknas bara de minuter då dess sensor har ett färskt värde, och då jämförs ALLA system över
exakt de minuterna. Ett uppehåll hos det andra systemet gör det alltså aldrig sämre än det är. Det är ingen "batteriet
står still"-gissning som kan snedvrida resultatet.

Det är en SIMULERING. Den mäter inte vad som hände i det verkliga batteriet, utan vad varje strategi
hade gett med samma förutsättningar. Därför går den att jämföra rättvist, även när AXOS inte styr.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

SYSTEMS = ("no_battery", "self_use", "axos", "other")
KEYS = ("import_kwh", "export_kwh", "buy_sek", "sell_sek", "deg_sek", "dsoc_pct")
PLAN_MAX_AGE_S = 1200          # som styrningen: en plan äldre än 20 minuter följs inte
MAX_STEP_S = 600               # längre uppehåll (HA låg nere) räknas inte, för då vet vi inte vad som hände
KEEP_DAYS = 400
STORED_FACTOR = 0.8             # hur mycket av inköpspriset en kWh i batteriet räknas värd vid periodens slut
TIE_SEK = 0.01                 # leder det bästa systemet med mindre än en bråkdel av en krona finns ingen ensam vinnare
MODES = ("grid_charge", "self_use", "feed_in", "hold")
WINDOWS = {"today": 1, "yesterday": 1, "7d": 7, "30d": 30, "90d": 90, "180d": 180, "365d": 365, "total": None}
OFFSETS = {"yesterday": 1}      # fönster som slutar tidigare än idag (antal dagar bakåt)
RECENT_DAYS = 31               # per dag för dashboardens "Datum": justerad nettokostnad per system


def _finite(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def battery_step(request_kw: float, soc: float, hours: float, p: dict[str, float],
                 floor_pct: float | None = None) -> tuple[float, float]:
    """Ett steg för ett virtuellt batteri. request_kw > 0 = urladdning, < 0 = laddning.

    Returnerar (levererad effekt i kW, ny nivå i %). Batteriet håller sig mellan min och max och under effekttaket.
    """
    cap, hi = max(0.1, p["capacity_kwh"]), p["soc_max_pct"]
    lo = p["soc_min_pct"] if floor_pct is None else max(p["soc_min_pct"], floor_pct)
    top = max(0.1, p["max_power_kw"])
    request = max(-top, min(top, request_kw))
    if hours <= 0:
        return 0.0, soc
    if request >= 0:
        available = max(0.0, (soc - lo) / 100 * cap)
        delivered = min(request, available * p["discharge_eff"] / hours)
        new = soc - delivered * hours / p["discharge_eff"] / cap * 100
    else:
        room = max(0.0, (hi - soc) / 100 * cap)
        charge = min(-request, room / p["charge_eff"] / hours)
        delivered = -charge
        new = soc + charge * hours * p["charge_eff"] / cap * 100
    return delivered, max(min(soc, p["soc_min_pct"]), min(max(soc, hi), new))


def axos_request(mode: str, power_kw: float, age_s: float | None, net_load: float, p: dict[str, float]) -> tuple[float, float | None]:
    """Vad AXOS-planen ber batteriet göra just nu: (önskad effekt, lägsta nivå eller None).

    Samma tolkning som styrningen: gammal plan eller okänt läge = vanligt Self Use.
    """
    self_use = max(-p["max_power_kw"], min(p["max_power_kw"], net_load))
    if mode not in MODES or age_s is None or age_s > PLAN_MAX_AGE_S:
        return self_use, None
    if mode == "grid_charge" and power_kw >= 1.0:
        return -min(max(power_kw, 0.0), p["max_power_kw"]), None
    if mode == "feed_in":
        return max(self_use, 0.0), None     # solöverskottet säljs i stället för att laddas in; batteriet täcker fortfarande bristen
    if mode == "hold":
        return min(self_use, 0.0), None     # batteriet får laddas av solen men laddas inte ur
    return self_use, None


SCHEDULE_MAX_AGE_S = 75 * 60    # ett schemalagt värde äldre än så används inte


def scheduled_value(entries: Any, now: datetime) -> float | None:
    """Det andra systemets plan för just nu ur en lista som [{"date": "...", "p_batt_forecast": "123.4"}, ...].

    Tar det senaste värdet vars tid har passerat (planen gäller tills nästa steg), men inte om det är för gammalt.
    Returnerar värdet i systemets egen enhet, eller None om inget passar.
    """
    if not isinstance(entries, (list, tuple)):
        return None
    best: tuple[datetime, float] | None = None
    for entry in entries:
        if not isinstance(entry, dict) or "date" not in entry:
            continue
        try:
            when = datetime.fromisoformat(str(entry["date"]))
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=now.tzinfo)
        age = (now - when).total_seconds()
        if age < 0 or age > SCHEDULE_MAX_AGE_S:
            continue
        values = [v for k, v in entry.items() if k != "date"]
        number = next((_finite(v, math.nan) for v in values if math.isfinite(_finite(v, math.nan))), None)
        if number is None:
            continue
        if best is None or when > best[0]:
            best = (when, number)
    return best[1] if best else None


class ComparisonEngine:
    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = state if isinstance(state, dict) and state.get("v") == 2 else {
            "v": 2, "started_at": None, "soc": {}, "days": {}, "updated_at": None, "currency": None}
        self.state.setdefault("currency", None)
        self.state.setdefault("soc", {})
        self.state.setdefault("days", {})
        self.last_tick: datetime | None = None
        self._last_price: tuple | None = None    # (köp, sälj) vid förra mätningen: delen före ett kvartsskifte
        self.dirty = False

    def reset(self) -> None:
        """Börjar om jämförelsen från noll. Valutan behålls. Alla system startar om från batteriets nivå vid nästa
        mätning, och inget intervall eller pris från före nollställningen räknas."""
        self.state.update({"started_at": None, "soc": {}, "days": {}, "updated_at": None})
        self.state.pop("other_seen", None)      # börja om helt: ett annat system hittas igen om det finns
        self.last_tick, self._last_price = None, None
        self.dirty = True

    def set_currency(self, currency: str | None) -> None:
        """Jämförelsens belopp gäller en valuta. Byts den börjar jämförelsen om (gamla dagar i en annan valuta går
        inte att jämföra med nya). Äldre sparad jämförelse utan valuta räknas som kronor."""
        from .money import valid_currency
        cur = valid_currency(currency)
        if cur is None:
            return
        old = self.state.get("currency") or ("SEK" if self.state.get("days") else None)
        if old and old != cur:
            self.state.update({"started_at": None, "soc": {}, "days": {}, "updated_at": None})
            self.last_tick, self._last_price = None, None     # inget intervall eller pris från före bytet räknas
            self.dirty = True
        self.state["currency"] = cur

    # --- insamling -----------------------------------------------------------------------------------------
    def _day(self, now: datetime) -> dict[str, Any]:
        key = now.strftime("%Y-%m-%d")
        days = self.state["days"]
        if key not in days:
            # t = alla minuter (utan, Self Use, AXOS). tp = bara minuter då det andra systemet hade data (alla fyra).
            days[key] = {"h": 0.0, "buy_h": 0.0, "t": {}, "hp": 0.0, "buy_hp": 0.0, "tp": {}}
            for old in sorted(days)[:-KEEP_DAYS]:
                del days[old]
        return days[key]

    def tick(self, now: datetime, *, load_kw: float | None, solar_kw: float | None, buy: float | None,
             sell: float | None, mode: str, power_kw: float, plan_age_s: float | None, real_soc: float | None,
             p: dict[str, float], other_kw: float | None = None, other_on: bool = False,
             actual_grid_kw: float | None = None, actual_battery_kw: float | None = None) -> bool:
        """Ett mätvärde (ungefär varje minut). Returnerar True om något räknades.

        actual_grid_kw / actual_battery_kw: det elmätaren och batteriet faktiskt visar just nu (nätet + = köp, batteriet
        + = urladdning). Ger raden "Verkligt utfall": vad elen verkligen kostade, med samma priser, samma slitage och
        samma värdering av batteriets nivå som de simulerade systemen. Den tävlar inte (den är facit för den styrning
        som faktiskt körs) och räknas bara när nätets värde finns.

        other_kw: det andra systemets önskade batterieffekt (+ = urladdning), eller None om dess sensor saknar färskt
        värde just nu. Då räknas minuten inte för det systemet, och inte heller i den parade jämförelsen.
        """
        last, self.last_tick = self.last_tick, now
        prev_price, self._last_price = self._last_price, (buy, sell)
        if load_kw is None or buy is None or sell is None or real_soc is None:
            return False
        if not all(math.isfinite(_finite(x, math.nan)) for x in (load_kw, buy, sell)):
            return False
        solar = max(0.0, _finite(solar_kw))
        load = max(0.0, _finite(load_kw))
        if last is None:
            hours = 0.0
        else:
            seconds = now.timestamp() - last.timestamp()        # verklig tid, även över sommartidsskiftet
            hours = seconds / 3600 if 0 < seconds <= MAX_STEP_S else 0.0
        # Intervallet hör till det dygn och den kvart där det förflöt (mitten), inte där mätningen kom.
        when = now
        if last is not None and hours > 0:
            mid = last.timestamp() + seconds / 2
            when = datetime.fromtimestamp(mid, now.tzinfo)
            q_now = now.timestamp() // 900
            if mid // 900 < q_now:
                # Hela minuten låg i förra kvarten: förra kvartens pris (eller inget om det var okänt).
                if prev_price is None or prev_price[0] is None or prev_price[1] is None:
                    return False
                buy, sell = prev_price
        soc = self.state["soc"]
        other_live = bool(other_on and other_kw is not None and math.isfinite(_finite(other_kw, math.nan)))
        start = float(min(p["soc_max_pct"], max(p["soc_min_pct"], real_soc)))
        for name in ("self_use", "axos") + (("other",) if other_live else ()):
            soc.setdefault(name, start)
        if not self.state.get("started_at"):
            self.state["started_at"] = now.isoformat(timespec="seconds")
        if hours <= 0:
            return False
        day = self._day(when)
        net_load = load - solar
        top = p["max_power_kw"]
        requests: dict[str, tuple[float, float | None]] = {
            "self_use": (max(-top, min(top, net_load)), None),
            "axos": axos_request(mode, _finite(power_kw), plan_age_s, net_load, p),
        }
        if other_live:
            requests["other"] = (max(-top, min(top, _finite(other_kw))), None)
        elif other_on and "other" in soc:
            # Det andra systemets värde saknas en stund (till exempel efter en omstart): dess batteri får inte stå
            # stilla medan de andra används, då fick det en orättvis fördel efteråt. Utan beställning går en växelriktare
            # i sitt normalläge, så batteriet följer Self Use. Minuterna räknas inte i den parade jämförelsen.
            requests["other"] = requests["self_use"]
        results: dict[str, tuple[float, float]] = {"no_battery": (0.0, 0.0)}      # (levererad kW, ändrad nivå i %-enheter)
        for name, (request, floor) in requests.items():
            if request > 0:
                request = min(request, max(0.0, net_load))         # batteriet säljer aldrig till nätet
            delivered, new = battery_step(request, soc[name], hours, p, floor)
            results[name] = (delivered, new - soc[name])
            soc[name] = new
        actual = None
        if actual_grid_kw is not None and math.isfinite(_finite(actual_grid_kw, math.nan)) and abs(actual_grid_kw) <= 150:
            g = float(actual_grid_kw)
            b = _finite(actual_battery_kw, 0.0) if actual_battery_kw is not None else 0.0
            prev = soc.get("actual")
            dsoc = (float(real_soc) - prev) if prev is not None else 0.0
            soc["actual"] = float(real_soc)
            actual = {"import_kwh": max(0.0, g) * hours, "export_kwh": max(0.0, -g) * hours,
                      "buy_sek": max(0.0, g) * hours * buy, "sell_sek": max(0.0, -g) * hours * sell,
                      "deg_sek": abs(b) * hours * p["degradation_sek_kwh"], "dsoc_pct": dsoc}
        else:
            soc.pop("actual", None)          # glapp i mätningen: nivån börjar om vid nästa värde
        for name, (delivered, dsoc) in results.items():
            grid = net_load - delivered
            row = {"import_kwh": max(0.0, grid) * hours, "export_kwh": max(0.0, -grid) * hours,
                   "buy_sek": max(0.0, grid) * hours * buy, "sell_sek": max(0.0, -grid) * hours * sell,
                   "deg_sek": abs(delivered) * hours * p["degradation_sek_kwh"], "dsoc_pct": dsoc}
            if name != "other":
                self._add(day["t"], name, row)
            if other_live:
                self._add(day["tp"], name, row)
        if actual is not None:
            self._add(day["t"], "actual", actual)
            day["ha"] = day.get("ha", 0.0) + hours          # timmar med verkligt utfall (jämförbart bara när de täcker perioden)
            if other_live:
                self._add(day["tp"], "actual", actual)
                day["hap"] = day.get("hap", 0.0) + hours
        day["h"] += hours
        day["buy_h"] += buy * hours
        if other_live:
            day["hp"] += hours
            day["buy_hp"] += buy * hours
        self.state["updated_at"] = now.isoformat(timespec="seconds")
        self.dirty = True
        return True

    @staticmethod
    def _actual_hours(day: dict[str, Any], source: str, paired: bool) -> float:
        """Hur många av dygnets timmar verkligt utfall täcker. Dagar sparade före 4.0.13 saknar den uppgiften: där
        uppskattas den ur energin. Under de timmar verkligt utfall räknas köper huset ungefär lika mycket el som utan
        batteri (batteriet flyttar bara köpet i tid), så en nästan lika stor köpt mängd betyder att hela dygnet är med,
        och några minuters värden ger en liten andel (1 jan 2027: 0,35 kr mot 550 kr)."""
        key = "hap" if paired else "ha"
        h = float(day.get("hp" if paired else "h", 0.0) or 0.0)
        if key in day:
            return float(day[key] or 0.0)
        rows = day.get(source, {})
        act, ref = rows.get("actual"), rows.get("no_battery")
        if not act or not ref:
            return 0.0
        moved = lambda r: float(r.get("import_kwh", 0.0)) + float(r.get("export_kwh", 0.0))
        base = moved(ref)
        if base <= 0.05:
            return h if moved(act) <= 0.05 else 0.0
        share = moved(act) / base
        return h if share >= 0.6 else h * max(0.0, share)

    @staticmethod
    def _add(target: dict[str, Any], name: str, row: dict[str, float]) -> None:
        t = target.setdefault(name, dict.fromkeys(KEYS, 0.0))
        for key, value in row.items():
            t[key] = t.get(key, 0.0) + value

    # --- sammanställning -----------------------------------------------------------------------------------
    def summary(self, now: datetime, p: dict[str, float], other_on: bool) -> dict[str, Any]:
        days = self.state["days"]
        out: dict[str, Any] = {"started_at": self.state.get("started_at"), "windows": {}}
        for label, count in WINDOWS.items():
            if count is None:
                keys = sorted(days)
            else:
                off = OFFSETS.get(label, 0)
                keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(off, off + count)]
                keys = sorted(k for k in keys if k in days)
            all_hours = sum(days[k]["h"] for k in keys)
            paired_hours = sum(days[k].get("hp", 0.0) for k in keys)
            paired = bool(other_on and paired_hours > 0)
            hours = paired_hours if paired else all_hours
            buy_h = sum(days[k].get("buy_hp" if paired else "buy_h", 0.0) for k in keys)
            # En kWh som ligger kvar i batteriet slipper köpas senare. Värderas försiktigt: 80 % av snittpriset i perioden.
            stored = (buy_h / hours if hours > 0 else 0.0) * p["discharge_eff"] * STORED_FACTOR
            names = ["no_battery", "self_use", "axos"] + (["other"] if paired else [])
            if any("actual" in days[k].get("tp" if paired else "t", {}) for k in keys):
                names.append("actual")
            source = "tp" if paired else "t"
            rows: dict[str, Any] = {}
            for name in names:
                tot = dict.fromkeys(KEYS, 0.0)
                for k in keys:
                    for key, value in days[k].get(source, {}).get(name, {}).items():
                        tot[key] = tot.get(key, 0.0) + value
                net = tot["buy_sek"] - tot["sell_sek"] + tot["deg_sek"]
                row = {key: round(value, 3) for key, value in tot.items() if key != "dsoc_pct"}
                row["net_cost_sek"] = round(net, 3)
                # Justering: energi som ligger kvar i batteriet (eller gått åt) vid periodens slut ska inte räknas som vinst eller förlust
                row["adjusted_net_cost_sek"] = round(net - tot["dsoc_pct"] / 100 * p["capacity_kwh"] * stored, 3)
                soc_now = self.state["soc"].get(name)
                row["soc_pct"] = round(soc_now, 1) if soc_now is not None else None
                if name == "actual":
                    # Verkligt utfall räknas bara när nätets värde är färskt, och först från 4.0.6. Täcker det inte hela
                    # perioden går det inte att jämföra med systemen som räknats hela tiden (1 jan 2027: 0,35 kr mot
                    # 550 kr "sedan start"). Då visas det, men utan jämförelse.
                    a_hours = sum(self._actual_hours(days[k], source, paired) for k in keys)
                    row["hours"] = round(a_hours, 2)
                    row["partial"] = bool(hours > 0 and a_hours < hours * 0.98)
                rows[name] = row
            # Verkligt utfall tävlar inte: det är facit för den styrning som faktiskt körs.
            ranked = sorted((n for n in rows if n != "actual"), key=lambda n: rows[n]["adjusted_net_cost_sek"]) \
                if hours > 0 else []
            lead = rows[ranked[1]]["adjusted_net_cost_sek"] - rows[ranked[0]]["adjusted_net_cost_sek"] if len(ranked) > 1 else 0.0
            cheapest = ranked[0] if ranked and lead >= TIE_SEK else None       # oavgjort (eller inget hänt än): ingen vinnare
            out["windows"][label] = {"hours": round(hours, 2), "all_hours": round(all_hours, 2),
                                     "other_hours": round(paired_hours, 2), "paired": paired,
                                     "from": keys[0] if keys else None, "cheapest": cheapest, "systems": rows}
        # Per dag (de senaste RECENT_DAYS dagarna), kortfattat: köpt, sålt, slitage och nettokostnad per system.
        recent: dict[str, Any] = {}
        # Fjärde värdet är justerat för batteriets nivå på samma sätt som perioderna ovan, så att en vald dag och
        # "Idag" visar samma siffra för samma dygn.
        for k in sorted(days)[-RECENT_DAYS:]:
            row = {}
            d = days[k]
            # Samma urval som perioderna: med det andra systemet påslaget och parade minuter används bara de minuterna,
            # så att en vald dag och "Idag" visar samma siffror och det andra systemet finns med.
            paired = bool(other_on and d.get("hp", 0.0) > 0)
            hours_k, buy_k, src = (d.get("hp", 0.0), d.get("buy_hp", 0.0), "tp") if paired else \
                (d.get("h", 0.0), d.get("buy_h", 0.0), "t")
            stored = (buy_k / hours_k if hours_k else 0.0) * p["discharge_eff"] * STORED_FACTOR
            for name, tot in d.get(src, {}).items():
                buy, sell, deg = (tot.get("buy_sek", 0.0), tot.get("sell_sek", 0.0), tot.get("deg_sek", 0.0))
                adjusted = buy - sell + deg - tot.get("dsoc_pct", 0.0) / 100 * p["capacity_kwh"] * stored
                row[name] = [round(buy, 2), round(sell, 2), round(deg, 2), round(adjusted, 2)]
            if row:
                recent[k] = row
        out["days"] = recent
        return out
