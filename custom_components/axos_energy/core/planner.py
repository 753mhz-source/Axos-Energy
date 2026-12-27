"""AXOS planerare (ren Python, inga beroenden på Home Assistant eller AppDaemon).

Tar in mätvärden, elpriser och prognoser och ger tillbaka en plan med läge och
effekt för varje kvart. Avgifterna nedan är neutrala förvalsvärden. Ställ in
dina egna (elnät, elhandelsavgift, skatt, säljavdrag) i konfigurationen.
"""
from __future__ import annotations

import bisect
import math
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from typing import Any

from . import battery_optimizer, load_forecaster, solar_forecaster
from .ev_settings import slot_avoided


# Standardvärden. Alla kan skrivas över under axos_simulator i apps.yaml.
DEFAULTS: dict[str, float] = {
    "battery_capacity_kwh": 15.6,
    "soc_min_pct": 10.0,
    "soc_max_pct": 90.0,
    "max_battery_power_kw": 8.0,
    "charge_efficiency": 0.95,
    "discharge_efficiency": 0.95,
    # Verkningsgraden är startvärdet. AXOS ersätter det med det uppmätta när det finns (se coordinator._planner_cfg).
    # Slitage per kWh som går in ELLER ut. 0,25 kr åt varje håll = 0,50 kr
    # per kWh som går ett helt varv. Tidigare 0,08 gav laddning för småsummor.
    # Slitage per kWh genom batteriet. None = standard i hemmets valuta (0,25 kr/kWh omräknat, se money.py),
    # så att samma siffra inte betyder tio gånger mer i en valuta med små tal.
    "degradation_sek_per_kwh": None,
    # Batteriets egen förbrukning (styrning, värme) som inte går genom växelriktaren. AXOS mäter den när batteriet står
    # still och ersätter startvärdet. Planen fyller då på i tid i stället för att låta batteriet glida under lägsta nivån.
    "battery_standby_kw": 0.1,
    # Planen håller sig så här många procentenheter över lägsta nivån, som en buffert mot fel i prognosen.
    "soc_reserve_pct": 2.0,
    # Avgifter, samma som axos_comparison använder.
    "vat_multiplier": 1.25,
    "price_all_in": 0.0,          # 1 = källans pris är elhandlarens hela pris (inga avgifter läggs på)
    "buy_trade_fee_sek_kwh": 0.0,          # exkl. moms
    "grid_transfer_ex_vat_sek_kwh": 0.0,   # exkl. moms
    "energy_tax_inc_vat_sek_kwh": 0.45,       # inkl. moms
    "sell_deduction_sek_kwh": 0.0,
    "sell_grid_benefit_sek_kwh": 0.0,
    # Nätladdning under denna effekt blir "hold" i stället för Force Charge.
    "min_grid_charge_kw": 1.0,
    # Export av solel under denna effekt räknas inte som "sälj solel".
    "min_feed_in_kw": 0.3,
    # Tröghet: ett byte mellan "hold" och "self_use" som varar kortare än så här
    # många kvartar jämnas ut till omgivande läge (2 = 30 min).
    "min_mode_run_slots": 2,
    "main_fuse_a": 20.0,
    "grid_phases": 3.0,                    # 1 eller 3
    # Nattlås: 1 = planen får inte urladda batteriet mellan start och slut
    # (måste motsvara bilspärrens hold_always i axos_foxess_cloud_control).
    "night_lock": 0.0,
    "night_lock_start_h": 22.0,
    "night_lock_end_h": 6.0,
}


def in_night_lock(moment: datetime, cfg: dict[str, float]) -> bool:
    if not cfg.get("night_lock"):
        return False
    h = moment.hour + moment.minute / 60
    a, b = float(cfg["night_lock_start_h"]), float(cfg["night_lock_end_h"])
    return (h >= a or h < b) if a > b else (a <= h < b)


def _time(value: Any) -> datetime:
    moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("tidsstämpel saknar tidszon")
    return moment


def current_quarter(moment: datetime) -> datetime:
    """Start på den kvart som pågår just nu (13:37 -> 13:30)."""
    base = moment.replace(second=0, microsecond=0)
    return base.replace(minute=(base.minute // 15) * 15)


def _price_value(row: dict[str, Any]) -> float | None:
    try:
        value = float(row.get("value"))
    except (TypeError, ValueError):
        return None
    return value if value == value else None  # NaN -> None


def _num_ok(value: Any) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def buy_price(spot_inc_vat: float, cfg: dict[str, float]) -> float:
    """Fullständigt köppris per kWh. Nordpool-sensorn har redan 25 % moms.

    Är källans pris redan elhandlarens hela pris (price_all_in, t.ex. Octopus eller Amber) läggs inget på."""
    if cfg.get("price_all_in"):
        return spot_inc_vat
    vat = cfg["vat_multiplier"]
    spot_ex_vat = spot_inc_vat / vat
    return ((spot_ex_vat + cfg["buy_trade_fee_sek_kwh"]) * vat
            + cfg["grid_transfer_ex_vat_sek_kwh"] * vat
            + cfg["energy_tax_inc_vat_sek_kwh"])


def sell_price(spot_inc_vat: float, cfg: dict[str, float]) -> float:
    """Säljpris per kWh. Får bli negativt så att AXOS undviker export då.

    Med ett helt pris från elhandlaren (price_all_in) och ingen egen exportserie räknas försäljning som 0."""
    if cfg.get("price_all_in"):
        return 0.0
    spot_ex_vat = spot_inc_vat / cfg["vat_multiplier"]
    return (spot_ex_vat - cfg["sell_deduction_sek_kwh"]
            + cfg["sell_grid_benefit_sek_kwh"])


def classify(slot: dict[str, Any], cfg: dict[str, float]) -> tuple[str, float]:
    """Översätt en plankvart till ett körläge för automationen.

    grid_charge: Force Charge med given effekt (bara laddning från nätet).
    self_use:    batteriet täcker husets last och tar solöverskott.
    feed_in:     solöverskottet säljs i stället för att laddas in (Feed-in First).
    hold:        batteriet laddas inte ur, men får ta solöverskott.
    """
    action = str(slot.get("action", "idle"))
    power = float(slot.get("battery_power_kw", 0.0) or 0.0)
    # Köper huset el samtidigt som batteriet laddas är laddningen (till den delen) betald av nätet, även när bilen
    # laddar: i Self Use skulle växelriktaren annars se bilen som last och ladda ur batteriet i bilen.
    grid_import = max(0.0, float(slot.get("grid_import_kw", 0.0) or 0.0))
    if action == "charge":
        if grid_import > 0.1:
            if power >= cfg["min_grid_charge_kw"]:
                return "grid_charge", round(power, 2)
            return "hold", 0.0
        return "self_use", 0.0
    if action == "discharge":
        return "self_use", 0.0
    # Planen vill sälja solöverskottet nu (högt pris) i stället för att lagra det.
    # I Self Use skulle växelriktaren fylla batteriet först, därför eget läge.
    grid_export = float(slot.get("grid_export_kw", 0.0) or 0.0)
    battery_full = float(slot.get("soc_end_pct", 0.0) or 0.0) >= cfg["soc_max_pct"] - 0.5
    if grid_export >= cfg["min_feed_in_kw"] and not battery_full:
        return "feed_in", 0.0
    return "hold", 0.0


SMOOTHABLE = ("hold", "self_use")


LOCK_VALUE_SEK = 0.25     # en kvart som ger minst så här mycket i vinst får inte jämnas ut bort (t.ex. ett enstaka pristopp)


def valuable_discharge(plan: list[dict[str, Any]]) -> list[bool]:
    """Kvartar där urladdningen är värd sitt eget läge: effekt * (pris - mittenpris) * 0,25 h når LOCK_VALUE_SEK.

    Utan det här jämnas ett pristopp på en enda kvart ut till "hold" och batteriet laddas aldrig ur just då."""
    prices = sorted(float(s.get("buy_price_sek_kwh", 0.0) or 0.0) for s in plan)
    if not prices:
        return []
    median = prices[len(prices) // 2]
    out = []
    for s in plan:
        gain = float(s.get("battery_power_kw", 0.0) or 0.0) * 0.25 * (float(s.get("buy_price_sek_kwh", 0.0) or 0.0) - median)
        out.append(str(s.get("action")) == "discharge" and gain >= LOCK_VALUE_SEK)
    return out


def smooth_modes(modes: list[str], min_run: int, previous: str | None = None,
                 locked: list[bool] | None = None) -> list[str]:
    """Jämna ut korta hopp mellan hold och self_use.

    En kort sekvens (< min_run kvartar) av hold eller self_use som har samma
    utjämningsbara läge på båda sidor byts till det läget. För första sekvensen
    räknas förra körningens läge (previous) som vänster granne, så att
    växelriktaren inte byter läge för en enstaka kvart. grid_charge och feed_in
    lämnas alltid orörda.
    """
    result = list(modes)
    if min_run <= 1 or not result:
        return result
    changed = True
    while changed:
        changed = False
        runs = []
        start = 0
        for i in range(1, len(result) + 1):
            if i == len(result) or result[i] != result[start]:
                runs.append((start, i, result[start]))
                start = i
        for idx, (a, b, mode) in enumerate(runs):
            if mode not in SMOOTHABLE or b - a >= min_run:
                continue
            if locked and any(locked[a:b]):
                continue                                  # innehåller en kvart som är för värdefull för att jämnas ut
            left = runs[idx - 1][2] if idx > 0 else previous
            right = runs[idx + 1][2] if idx + 1 < len(runs) else None
            if left in SMOOTHABLE and left != mode and (right == left or right is None and idx > 0):
                for i in range(a, b):
                    result[i] = left
                changed = True
                break
    return result


MAX_PLAUSIBLE_PV_W = 1_000_000.0   # 1 MW: allt över detta är ett trasigt värde, inte en villaanläggning


def _clean_watts(watts: dict[str, Any]) -> list[tuple[datetime, float]]:
    """Sorterade (tid, watt). Rader med skräp (None, text, NaN, orimligt stort) hoppas över, negativt blir 0."""
    points = []
    for stamp, value in watts.items():
        try:
            number = float(value)
            moment = _time(stamp)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(number) or number > MAX_PLAUSIBLE_PV_W:
            continue
        points.append((moment, max(0.0, number)))
    points.sort()
    return points


def _solar_kw_at(when: datetime, watts: dict[str, Any]) -> float:
    points = _clean_watts(watts)
    if not points or when < points[0][0] or when > points[-1][0]:
        return 0.0
    moments = [item[0] for item in points]
    index = bisect.bisect_right(moments, when)
    if index == 0:
        return max(0.0, points[0][1] / 1000)
    if index >= len(points):
        return max(0.0, points[-1][1] / 1000)
    before_t, before_w = points[index - 1]
    after_t, after_w = points[index]
    span = (after_t - before_t).total_seconds()
    fraction = (when - before_t).total_seconds() / span if span else 0.0
    return max(0.0, (before_w + fraction * (after_w - before_w)) / 1000)


def _load_history(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Läs snapshots. Klarar både gamla (hela prognosen) och nya (slimmade) rader."""
    loads: list[dict[str, Any]] = []
    solar: list[dict[str, Any]] = []
    if not path.exists():
        return loads, solar
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            payload = json.loads(line)
            start = payload["generated_at"]
            m = payload["measurements"]
            # Kvartsmedel om det finns (nya rader), annars ögonblicksvärde.
            load_kw = float(m["load_kw_avg"] if m.get("load_kw_avg") is not None else m["load_kw"])
            actual_solar_kw = float(m["solar_kw"])
            if "solar_forecast_now_kw" in payload:
                forecast_kw = float(payload["solar_forecast_now_kw"])
            else:
                forecast_kw = _solar_kw_at(
                    _time(start), payload.get("solar_forecast", {}).get("watts", {})
                )
            if load_kw >= 0:
                loads.append({"start": start, "load_kw": load_kw})
            if actual_solar_kw >= 0 and forecast_kw >= 0:
                solar.append({
                    "start": start,
                    "forecast_kw": forecast_kw,
                    "actual_kw": actual_solar_kw,
                    "curtailed": False,
                    "valid": True,
                })
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue
    return loads, solar


def _zone(name: Any):
    """Tidszon för kundens klockslag. Ogiltigt namn: datorns egen tidszon (None räcker för astimezone)."""
    try:
        return ZoneInfo(str(name)) if name else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


def _ev_request(ev: Any, price_rows: list[dict[str, Any]]) -> tuple[dict[str, float] | None, str]:
    """Gör om kundens önskemål (energi, klar-tid, laddeffekt) till optimerarens indata. Kasserar orimligt."""
    if not isinstance(ev, dict):
        return None, "av"
    try:
        need = float(ev.get("need_kwh", 0.0) or 0.0)
        max_kw = float(ev.get("max_kw", 0.0) or 0.0)
        ready = _time(ev["ready_by"]) if ev.get("ready_by") else None
    except (TypeError, ValueError, KeyError):
        return None, "ogiltig indata"
    if not (math.isfinite(need) and math.isfinite(max_kw)) or need <= 0.05:
        return None, "av"
    if max_kw < 0.5 or max_kw > 50 or need > 300 or ready is None:
        return None, "orimliga värden"
    end = _time(price_rows[-1]["start"]) + timedelta(minutes=15)
    if ready > end:
        return None, "väntar på morgondagens priser"
    index = sum(1 for row in price_rows if _time(row["start"]) + timedelta(minutes=15) <= ready)
    if index <= 0:
        return None, "klar-tiden har passerat"
    return {"need_kwh": need, "max_kw": max_kw, "deadline_index": index}, "planerad"


def build_simulation(
    live: dict[str, Any], load_history: list[dict[str, Any]],
    solar_observations: list[dict[str, Any]], solar_state_path: Path,
    now: datetime, cfg: dict[str, float] | None = None,
    previous_mode: str | None = None,
) -> dict[str, Any]:
    cfg = {**DEFAULTS, **(cfg or {})}
    if cfg.get("degradation_sek_per_kwh") is None:
        from .money import default_wear
        cfg["degradation_sek_per_kwh"] = default_wear(None)
    if live.get("mode") != "simulation" or live.get("control_writes_enabled") is not False:
        raise RuntimeError("AXOS-planeraren vägrade: indata är inte markerad som plan-underlag")

    measurements = live.get("measurements", {})
    # Den verkliga nivån, även under lägsta nivån. (Före 3.1.1 räknades den upp till lägsta nivån, så att planen
    # trodde att allt var i ordning när batteriet hade glidit ner till 5 % och aldrig laddade upp det.)
    soc = min(cfg["soc_max_pct"], max(0.0, float(measurements["soc_pct"])))
    current_load = float(measurements["load_kw"])
    first_slot = current_quarter(now)

    # Alla tider i hemmets tidszon (Home Assistants, annars den now har). Priskällor kan ge samma ögonblick i UTC
    # eller annan zon; lastprognosen, solkalibreringen och nattlåset läser klockslag och veckodag, som bara
    # stämmer i hemmets egen tid.
    home_tz = _zone(live.get("time_zone")) or now.tzinfo

    def local(rows):
        out = []
        for r in rows or []:
            try:
                t = _time(r.get("start")) if isinstance(r, dict) and r.get("start") is not None else None
            except (TypeError, ValueError):
                t = None            # trasig tid: raden lämnas som den är (och hoppas över längre fram)
            out.append({**r, "start": t.astimezone(home_tz).isoformat()} if t is not None and home_tz else r)
        return out

    raw_rows = [*local(live.get("prices", {}).get("today", [])),
                *local(live.get("prices", {}).get("tomorrow", []))]
    load_history = local(load_history)
    solar_observations = local(solar_observations)
    price_rows = []
    skipped_prices = 0
    for row in raw_rows:
        value = _price_value(row) if isinstance(row, dict) else None
        if value is None or "start" not in row:
            skipped_prices += 1
            continue
        if _time(row["start"]) >= first_slot:
            price_rows.append({"start": row["start"], "value": value,
                               **({"sell": row["sell"]} if _num_ok(row.get("sell")) else {})})
    price_rows.sort(key=lambda row: _time(row["start"]))
    # Samma kvart två gånger (samma ögonblick, även i olika tidszoner): den sista raden gäller, resten av raderna
    # finns kvar. Annars skulle dubbletten se ut som en lucka och klippa bort hela resten av planen.
    unique: dict[float, dict[str, Any]] = {}
    for row in price_rows:
        unique[_time(row["start"]).timestamp()] = row
    price_rows = [unique[k] for k in sorted(unique)]
    if price_rows and _time(price_rows[0]["start"]) > first_slot:
        # Utan pris för kvarten som pågår går det inte att säga vad som ska göras nu.
        raise ValueError("priset för den pågående kvarten saknas")
    # Planen måste vara sammanhängande. Klipp vid första luckan.
    contiguous = []
    for row in price_rows:
        if contiguous and (_time(row["start"]) - _time(contiguous[-1]["start"])
                           != timedelta(minutes=15)):
            break
        contiguous.append(row)
    price_rows = contiguous
    if not price_rows:
        raise ValueError("inga framtida priskvartar tillgängliga från priskällan")

    future = [{"start": row["start"]} for row in price_rows]
    usable_history = load_history or [{"start": now.isoformat(), "load_kw": current_load}]
    load_result = load_forecaster.forecast({
        "history": usable_history,
        "future": future,
        "slot_minutes": 15,
        "max_history_days": 365,
    })
    loads = {row["start"]: float(row["load_kw"]) for row in load_result["future"]}
    watts = live.get("solar_forecast", {}).get("watts", {})
    raw_solar_future = [{
        "start": row["start"],
        "forecast_kw": round(_solar_kw_at(_time(row["start"]), watts), 4),
    } for row in price_rows]
    solar_result = solar_forecaster.calibrate({
        "observations": solar_observations,
        "future": raw_solar_future,
        "max_history_days": 365,
    }, solar_state_path)
    corrected_solar = {_time(row["start"]): float(row["solar_kw"])
                       for row in solar_result["future"]}

    ev_rules = (live.get("ev") or {}).get("rules") if isinstance(live.get("ev"), dict) else None
    ev_tz = _zone((ev_rules or {}).get("tz")) if isinstance(ev_rules, dict) else None
    slots = []
    for row in price_rows:
        start = row["start"]
        slots.append({
            "start": start,
            "spot_price_sek_kwh": row["value"],
            "buy_price_sek_kwh": round(buy_price(row["value"], cfg), 4),
            # Har källan ett eget säljpris (exportserie) gäller det, annars räknas det fram ur spotpriset.
            "sell_price_sek_kwh": round(float(row["sell"]) if _num_ok(row.get("sell")) else sell_price(row["value"], cfg), 4),
            "load_kw": loads[start],
            "solar_kw": corrected_solar[_time(start)],
            "no_discharge": in_night_lock(_time(start).astimezone(home_tz) if home_tz else _time(start).astimezone(), cfg),
            "ev_avoid": slot_avoided(_time(start).astimezone(ev_tz), round(buy_price(row["value"], cfg), 4), ev_rules,
                                     corrected_solar[_time(start)] - loads[start]),
        })

    battery = {
        "capacity_kwh": cfg["battery_capacity_kwh"],
        "soc_min_pct": min(cfg["soc_max_pct"] - 1, cfg["soc_min_pct"] + cfg.get("soc_reserve_pct", 0.0)),
        "soc_max_pct": cfg["soc_max_pct"],
        "standby_kw": max(0.0, cfg.get("battery_standby_kw", 0.0)),
        "max_charge_kw": cfg["max_battery_power_kw"],
        "max_discharge_kw": cfg["max_battery_power_kw"],
        "charge_efficiency": cfg["charge_efficiency"],
        "discharge_efficiency": cfg["discharge_efficiency"],
        "degradation_sek_per_kwh": cfg["degradation_sek_per_kwh"],
    }
    ev_request, ev_status = _ev_request(live.get("ev"), price_rows)
    # Fart-zoner (uppmätta): laddeffekten sjunker längs de här punkterna när batteriet blir fullare.
    taper = [(at, cfg[f"taper_{at}_kw"]) for at in (84, 95) if f"taper_{at}_kw" in cfg]
    charge_taper = [(78.0, cfg["max_battery_power_kw"]), *[(float(a), float(k)) for a, k in taper]] if taper else []
    # Effektavgift (valfri): koordinatorn lämnar en funktion som ger vikt, period, dygn och bas för varje kvart.
    peak_input = live.get("peak_input")
    peak = peak_input([_time(slot["start"]) for slot in slots]) if callable(peak_input) else None
    optimized = battery_optimizer.optimize({
        "peak": peak,
        "charge_taper": charge_taper,
        "ev": ev_request,
        "soc_start_pct": soc,
        "slot_hours": 0.25,
        "battery": battery,
        "grid": {"main_fuse_a": cfg["main_fuse_a"], "phases": 1 if cfg["grid_phases"] < 2 else 3, "phase_voltage_v": 230},
        "slots": slots,
    })
    raw_modes = []
    for slot in optimized["plan"]:
        mode, power = classify(slot, cfg)
        raw_modes.append(mode)
        slot["axos_mode_raw"] = mode
        slot["axos_power_kw"] = power
    smoothed = smooth_modes(raw_modes, int(cfg["min_mode_run_slots"]), previous_mode, valuable_discharge(optimized["plan"]))
    for slot, mode in zip(optimized["plan"], smoothed):
        slot["axos_mode"] = mode
    optimized["current_decision"] = optimized["plan"][0]
    optimized["ev_status"] = ev_status
    optimized["smoothed_slots"] = sum(1 for a, b in zip(raw_modes, smoothed) if a != b)

    return {
        "status": "ok",
        "mode": "simulation",
        "control_writes_enabled": False,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_generated_at": live.get("generated_at"),
        "assumptions": {
            **battery,
            "tariff": {k: cfg[k] for k in (
                "vat_multiplier", "buy_trade_fee_sek_kwh",
                "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
                "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh")},
            "min_grid_charge_kw": cfg["min_grid_charge_kw"],
            "min_feed_in_kw": cfg["min_feed_in_kw"],
            "skipped_price_slots": skipped_prices,
            "load_forecast_quality": load_result["forecast_quality"],
            "load_history_samples": load_result["history_samples_used"],
            "solar_forecast_quality": solar_result["forecast_quality"],
            "solar_history_days": solar_result["history_days_used"],
            "solar_samples_stored": solar_result["history_samples_stored"],
            "solar_samples_usable": solar_result["history_samples_usable"],
            "solar_forecast_raw_kwh": round(sum(r["forecast_raw_kw"] for r in solar_result["future"]) * 0.25, 2),
            "solar_forecast_used_kwh": round(sum(r["solar_kw"] for r in solar_result["future"]) * 0.25, 2),
            **_solar_correction_summary(solar_result["future"]),
            "load_history_days": load_result["history_days_used"],
            "load_method": load_result.get("method"),
            "load_forecast_kwh": round(sum(r["load_kw"] for r in load_result["future"]) * 0.25, 2),
        },
        "optimizer": optimized,
    }


def _solar_correction_summary(future: list[dict[str, Any]]) -> dict[str, Any]:
    """Öppen sammanfattning av solinlärningen: hur mycket AXOS rättar prognosen och hur säker den är på det.

    Vägt mot prognosens storlek, så att nattens nollor inte drar ner medelvärdet.
    """
    sunny = [r for r in future if r["forecast_raw_kw"] > 0.05]
    if not sunny:
        return {"solar_correction_factor_avg": None, "solar_correction_factor_min": None,
                "solar_correction_factor_max": None, "solar_confidence_avg": None}
    weight = sum(r["forecast_raw_kw"] for r in sunny)
    return {
        "solar_correction_factor_avg": round(sum(r["correction_factor"] * r["forecast_raw_kw"] for r in sunny) / weight, 3),
        "solar_correction_factor_min": min(r["correction_factor"] for r in sunny),
        "solar_correction_factor_max": max(r["correction_factor"] for r in sunny),
        "solar_confidence_avg": round(sum(r["confidence"] * r["forecast_raw_kw"] for r in sunny) / weight, 3),
    }


def load_legacy_history(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Läs historik som den äldre AppDaemon-versionen av AXOS har samlat (live_snapshots.jsonl)."""
    return _load_history(path)
