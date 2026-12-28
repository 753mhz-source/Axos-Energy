#!/usr/bin/env python3
"""Rullande batterioptimerare för Home Assistant/FoxESS.

Läser ett JSON-underlag, optimerar alla kända 15-minuterskvartar och skriver
planen som JSON. Körs lämpligen var 15:e minut; bara första beslutet verkställs.
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pulp

try:
    from .ev_settings import AVOID_PENALTY_SEK_KWH
except ImportError:          # körs som fristående skript
    AVOID_PENALTY_SEK_KWH = 5.0


@dataclass(frozen=True)
class Battery:
    capacity_kwh: float = 16.0
    soc_min_pct: float = 20.0
    soc_max_pct: float = 90.0
    max_charge_kw: float = 8.0
    max_discharge_kw: float = 8.0
    charge_efficiency: float = 0.95
    discharge_efficiency: float = 0.95
    degradation_sek_per_kwh: float = 0.08
    standby_kw: float = 0.0          # batteriets egen förbrukning (styrning, värme), går inte genom växelriktaren


@dataclass(frozen=True)
class Tariff:
    """Rörliga avgifter i SEK/kWh; fasta månadsavgifter hör inte hemma här."""
    vat_rate: float = 0.25
    electricity_tax_incl_vat: float = 0.45
    grid_transfer_excl_vat: float = 0.2104
    trade_buy_fees_excl_vat: float = 0.0636
    trade_sell_fees: float = 0.1213
    grid_benefit_sell: float = 0.0341


@dataclass(frozen=True)
class GridConnection:
    """Fysisk nätanslutning; standard motsvarar 20 A balanserad trefas."""
    main_fuse_a: float = 20.0
    phases: int = 3
    phase_voltage_v: float = 230.0
    max_export_kw: float | None = None     # None: samma gräns som köpet (säkringen); 0 = ingen försäljning tillåten

    @property
    def max_import_kw(self) -> float:
        return self.phases * self.phase_voltage_v * self.main_fuse_a / 1000

    @property
    def export_limit_kw(self) -> float:
        if self.max_export_kw is None or not self.max_export_kw == self.max_export_kw or self.max_export_kw < 0:
            return self.max_import_kw
        return min(self.max_import_kw, self.max_export_kw)


def pick_solver(time_limit_s: float = 30.0) -> tuple[Any, str]:
    """Välj lösare: HiGHS i första hand, CBC som reserv.

    HiGHS (paketet ``highspy``) installeras som ett vanligt Python-paket och
    kräver inget separat program. CBC behålls som reserv så att AXOS fortsätter
    fungera på installationer där highspy ännu inte finns.
    """
    candidates: list[tuple[str, Any]] = []
    if hasattr(pulp, "HiGHS"):
        candidates.append(("HiGHS", lambda: pulp.HiGHS(msg=False, timeLimit=time_limit_s)))
    if hasattr(pulp, "HiGHS_CMD"):
        candidates.append(("HiGHS_CMD", lambda: pulp.HiGHS_CMD(msg=False, timeLimit=time_limit_s)))
    candidates.append(("CBC", lambda: pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_s)))
    for name, factory in candidates:
        try:
            solver = factory()
            if solver.available():
                return solver, name
        except Exception:  # pragma: no cover - beror på installationen
            continue
    raise RuntimeError("Ingen lösare hittades: installera highspy (rekommenderas) eller CBC")


def _num(x: Any, name: str) -> float:
    try:
        y = float(x)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} måste vara ett tal") from exc
    if not math.isfinite(y):
        raise ValueError(f"{name} måste vara ändligt")
    return y


def add_real_prices(data: dict[str, Any]) -> tuple[dict[str, Any], Tariff | None]:
    """Räkna fullständiga köp-/säljpriser från spotpris om de inte redan finns.

    Spotpriset ska anges exklusive moms. Ett negativt säljpris behålls eftersom
    export då faktiskt kan innebära en kostnad.
    """
    tariff_data = data.get("tariff", {})
    tariff = Tariff(**{k: _num(v, f"tariff.{k}") for k, v in tariff_data.items()})
    if tariff.vat_rate < 0:
        raise ValueError("tariff.vat_rate får inte vara negativ")

    enriched = dict(data)
    enriched_slots = []
    calculated_any = False
    for i, original in enumerate(data.get("slots", [])):
        slot = dict(original)
        has_buy = "buy_price_sek_kwh" in slot
        has_sell = "sell_price_sek_kwh" in slot
        if has_buy != has_sell:
            raise ValueError(
                f"slots[{i}] måste ha både buy_price_sek_kwh och "
                "sell_price_sek_kwh, eller endast spot_price_sek_kwh_ex_vat"
            )
        if not has_buy:
            spot = _num(slot.get("spot_price_sek_kwh_ex_vat"),
                        f"slots[{i}].spot_price_sek_kwh_ex_vat")
            slot["buy_price_sek_kwh"] = (
                (spot + tariff.trade_buy_fees_excl_vat) * (1 + tariff.vat_rate)
                + tariff.grid_transfer_excl_vat * (1 + tariff.vat_rate)
                + tariff.electricity_tax_incl_vat
            )
            slot["sell_price_sek_kwh"] = (
                spot - tariff.trade_sell_fees + tariff.grid_benefit_sell
            )
            calculated_any = True
        enriched_slots.append(slot)
    enriched["slots"] = enriched_slots
    return enriched, tariff if calculated_any else None


def validate(
    data: dict[str, Any],
) -> tuple[list[dict[str, Any]], Battery, GridConnection, float]:
    slots = data.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError("slots måste vara en icke-tom lista")
    required = ("start", "buy_price_sek_kwh", "sell_price_sek_kwh", "solar_kw", "load_kw")
    seen: set = set()
    for i, s in enumerate(slots):
        if not isinstance(s, dict) or any(k not in s for k in required):
            raise ValueError(f"slots[{i}] saknar obligatoriska fält")
        moment = datetime.fromisoformat(str(s["start"]).replace("Z", "+00:00"))
        stamp = moment.timestamp() if moment.tzinfo else moment.isoformat()
        if stamp in seen:
            raise ValueError(f"slots[{i}] har samma tid som en tidigare kvart")
        seen.add(stamp)
        for k in required[1:]:
            _num(s[k], f"slots[{i}].{k}")
        if _num(s["solar_kw"], "solar_kw") < 0 or _num(s["load_kw"], "load_kw") < 0:
            raise ValueError("sol och förbrukning får inte vara negativa")

    b = Battery(**{k: _num(v, f"battery.{k}") for k, v in data.get("battery", {}).items()})
    if not (0 <= b.soc_min_pct < b.soc_max_pct <= 100):
        raise ValueError("SOC-gränserna är ogiltiga")
    if not (0 < b.charge_efficiency <= 1 and 0 < b.discharge_efficiency <= 1):
        raise ValueError("verkningsgrader måste ligga i intervallet (0, 1]")
    if b.capacity_kwh <= 0:
        raise ValueError("batteriets kapacitet måste vara större än noll")
    if b.max_charge_kw < 0 or b.max_discharge_kw < 0:
        raise ValueError("batteriets effekt får inte vara negativ")
    if b.standby_kw < 0 or b.degradation_sek_per_kwh < 0:
        raise ValueError("egen förbrukning och slitagekostnad får inte vara negativa")

    grid_data = dict(data.get("grid", {}))
    if "phases" in grid_data:
        phases = _num(grid_data["phases"], "grid.phases")
        if not phases.is_integer():
            raise ValueError("grid.phases måste vara ett heltal")
        grid_data["phases"] = int(phases)
    grid = GridConnection(
        **{k: (_num(v, f"grid.{k}") if k != "phases" else v)
           for k, v in grid_data.items()}
    )
    if grid.main_fuse_a <= 0 or grid.phase_voltage_v <= 0 or grid.phases <= 0:
        raise ValueError("nätanslutningens värden måste vara positiva")

    soc_pct = _num(data["soc_start_pct"], "soc_start_pct")
    # Under lägsta nivån är tillåtet: batteriet kan ha glidit dit (egen förbrukning) eller rättat sin nivå. Då ska
    # planen ladda upp det, inte låtsas att det ligger på lägsta nivån.
    if not 0 <= soc_pct <= b.soc_max_pct:
        raise ValueError("start-SOC ligger utanför batteriets gränser")
    return slots, b, grid, soc_pct


def optimize(data: dict[str, Any]) -> dict[str, Any]:
    data, tariff_used = add_real_prices(data)
    slots, b, grid, soc_pct = validate(data)
    n = len(slots)
    dt = _num(data.get("slot_hours", 0.25), "slot_hours")
    if dt <= 0:
        raise ValueError("slot_hours måste vara positivt")

    # Terminalvärdet skyddar mot att sista synliga kvarten tömmer batteriet.
    # Standard: försiktigt värde av framtida egenanvändning, aldrig exportvärde.
    terminal = data.get("terminal_value_sek_kwh")
    if terminal is None:
        lookback = [float(s["buy_price_sek_kwh"]) for s in slots[-min(16, n):]]
        terminal = 0.70 * sum(lookback) / len(lookback)
    terminal = max(0.0, _num(terminal, "terminal_value_sek_kwh"))

    model = pulp.LpProblem("rolling_battery_dispatch", pulp.LpMinimize)
    # Fart-zoner: batteriet tar mindre effekt när det börjar bli fullt. Punkterna (nivå %, kW) bildar en sjunkande
    # kurva, och laddningen i varje kvart får inte överstiga kurvan vid kvartens startnivå. Varje del av kurvan är
    # en rät linje, och linjerna tillsammans ger ett tak som sjunker med nivån (en konvex begränsning, så planen
    # förblir ett vanligt optimeringsproblem).
    taper = sorted((float(p[0]), float(p[1])) for p in (data.get("charge_taper") or [])
                   if math.isfinite(float(p[0])) and math.isfinite(float(p[1])))
    taper_lines = []
    for (s1, k1), (s2, k2) in zip(taper, taper[1:]):
        if s2 > s1 and k2 < k1 and k1 > 0:
            slope = (k2 - k1) / (s2 - s1)
            if k1 + slope * (100.0 - s1) < 0.2:          # linjen får aldrig gå under 0,2 kW före 100 %
                slope = (0.2 - k1) / (100.0 - s1) if s1 < 100 else 0.0
            taper_lines.append((s1, k1, slope))
    charge = [pulp.LpVariable(f"charge_{i}", lowBound=0, upBound=b.max_charge_kw) for i in range(n)]
    discharge = [pulp.LpVariable(f"discharge_{i}", lowBound=0, upBound=b.max_discharge_kw) for i in range(n)]
    grid_import = [pulp.LpVariable(f"import_{i}", lowBound=0) for i in range(n)]
    export = [pulp.LpVariable(f"export_{i}", lowBound=0) for i in range(n)]
    soc = [pulp.LpVariable(f"soc_{i}", lowBound=0,
                           upBound=b.capacity_kwh*b.soc_max_pct/100) for i in range(n)]
    # Lägsta nivån är ett mjukt golv: varje kvart under det kostar mycket (50 kr per kWh och timme), så planen laddar
    # upp så fort det går. Ett hårt golv gjorde planen omöjlig att lösa när batteriet redan låg under det.
    below = [pulp.LpVariable(f"below_min_{i}", lowBound=0) for i in range(n)]
    # Solel som varken ryms i huset, batteriet eller nätet (exportgränsen): växelriktaren stryper den.
    curtail = [pulp.LpVariable(f"curtail_{i}", lowBound=0, upBound=max(0.0, float(slots[i]["solar_kw"])))
               for i in range(n)]
    floor_kwh = b.capacity_kwh*b.soc_min_pct/100
    battery_charging = [pulp.LpVariable(f"battery_mode_{i}", cat="Binary") for i in range(n)]
    importing = [pulp.LpVariable(f"grid_mode_{i}", cat="Binary") for i in range(n)]
    # Last som ingen källa kan täcka (en lastspik över huvudsäkringen, nattlås med tom batteri).
    # Utan denna variabel blir modellen olösbar och hela planen kraschar. Hög straffkostnad gör att den
    # bara används när det är fysiskt omöjligt, och verkligheten löser det ändå (säkringen löser ut eller
    # lasten dras ner), så planen ska fortsätta gälla i stället för att försvinna.
    shortfall = [pulp.LpVariable(f"shortfall_{i}", lowBound=0) for i in range(n)]

    # Billaddning (valfri): bilen ska få need_kwh före deadline_index (antal kvartar framåt), högst max_kw,
    # på de billigaste kvartarna. Husbatteriet får aldrig täcka bilen: urladdningen är högst husets egen last.
    ev_cfg = data.get("ev") or {}
    ev_need = max(0.0, float(ev_cfg.get("need_kwh", 0.0) or 0.0))
    ev_active = ev_need > 0.05 and int(ev_cfg.get("deadline_index", 0) or 0) > 0
    ev_max = max(0.0, float(ev_cfg.get("max_kw", 0.0) or 0.0))
    ev_until = min(n, int(ev_cfg.get("deadline_index", 0) or 0)) if ev_active else 0
    ev_kw = [pulp.LpVariable(f"ev_{i}", lowBound=0, upBound=ev_max if i < ev_until else 0) for i in range(n)]
    ev_unmet = pulp.LpVariable("ev_unmet", lowBound=0)
    if ev_active:
        model += pulp.lpSum(ev_kw) * dt + ev_unmet == ev_need

    # Ett säkert stort M för nätflödena, härlett ur fysiska maxflöden.
    peak = max(max(float(s["load_kw"]), float(s["solar_kw"])) for s in slots)
    grid_m = peak + b.max_charge_kw + b.max_discharge_kw + 1.0

    # Straffen (underskott, under lägsta nivån, bil som inte blir full) följer prisernas storlek, så att planen
    # blir densamma i en valuta med stora tal (t.ex. 60 per kWh) som i en med små (0,6 per kWh).
    biggest = max((abs(float(x[k])) for x in slots for k in ("buy_price_sek_kwh", "sell_price_sek_kwh")), default=0.0)
    # Effektavgiften räknas också: en kWh till från nätet kan höja periodens topp och kosta (pris per kW × vikt) /
    # periodens längd. Straffen ska alltid väga tyngre än det, annars kunde planen hellre låta bli att täcka husets
    # förbrukning (ett påhittat underskott) eller bilens behov än att betala avgiften.
    fee_per_kwh = 0.0
    _peak = data.get("peak") or None
    if _peak:
        try:
            _len = float(_peak.get("period_h", 1.0)) or 1.0
            _w = max([abs(float(x)) for x in _peak.get("weights") or []] or [1.0])
            _p = max([abs(float(v)) for v in (_peak.get("price_per_kw") or {}).values()] or [0.0])
            fee_per_kwh = _p * _w / _len if math.isfinite(_p * _w / _len) else 0.0
        except (TypeError, ValueError, AttributeError):
            fee_per_kwh = 0.0
    penalty_scale = max(1.0, (biggest + fee_per_kwh) / 5.0)
    cost = []
    for i, s in enumerate(slots):
        prev = b.capacity_kwh*soc_pct/100 if i == 0 else soc[i-1]
        model += soc[i] == prev + charge[i]*b.charge_efficiency*dt \
            - discharge[i]*(dt/b.discharge_efficiency) - b.standby_kw*dt
        model += soc[i] + below[i] >= floor_kwh
        # Under lägsta nivån får batteriet aldrig laddas ur med flit, hur dyrt elen än är: underskottet får bara
        # växa med batteriets egen förbrukning (ligger det redan under nivån laddar planen upp det).
        prev_below = max(0.0, floor_kwh - b.capacity_kwh*soc_pct/100) if i == 0 else below[i-1]
        model += below[i] <= prev_below + b.standby_kw*dt + 1e-6
        model += grid_import[i] + float(s["solar_kw"]) - curtail[i] + discharge[i] + shortfall[i] == \
            float(s["load_kw"]) + charge[i] + export[i] + ev_kw[i]
        if ev_active:
            # Batteriet täcker högst huset (inte bilen), samma regel som styrningens elbilsskydd använder.
            model += discharge[i] <= float(s["load_kw"])
        model += export[i] <= max(0.0, float(s["solar_kw"]) - float(s["load_kw"]))
        model += charge[i] <= b.max_charge_kw * battery_charging[i]
        for s1, k1, slope in taper_lines:
            start_pct = (100.0 * prev / b.capacity_kwh) if b.capacity_kwh > 0 else 0.0
            model += charge[i] <= k1 + slope * (start_pct - s1)
        model += discharge[i] <= b.max_discharge_kw * (1-battery_charging[i])
        # Nattlås: i kvartar markerade no_discharge får batteriet inte urladdas
        # (inverterns MinSocOnGrid fryser det, så planen måste veta om det).
        if s.get("no_discharge"):
            model += discharge[i] <= 0
        # Skydda huvudsäkringen: huslast och batteriladdning delar på samma
        # maximala nätuttag. Standard är 3 * 230 V * 20 A = 13,8 kW.
        model += grid_import[i] <= grid.max_import_kw * importing[i]
        model += export[i] <= grid_m * (1-importing[i])
        # Säljet går genom samma säkring (och en eventuell exportgräns): solel därutöver stryps av växelriktaren.
        model += export[i] <= grid.export_limit_kw
        cost.append(dt * 1000.0 * penalty_scale * shortfall[i])
        cost.append(dt * 100.0 * penalty_scale * curtail[i])     # bara när inget annat går (AXOS kan inte strypa solen)
        cost.append(dt * 50.0 * penalty_scale * below[i])
        cost.append(dt * (grid_import[i]*float(s["buy_price_sek_kwh"])
                          - export[i]*float(s["sell_price_sek_kwh"])
                          + b.degradation_sek_per_kwh*(charge[i]+discharge[i])))

    if ev_active:
        # Kvartar kunden helst slipper ladda i (för dyra, eller utanför tillåtna timmar) får ett straff: de används bara
        # när bilen annars inte hinner bli full. Straffet är bara en vägning i planen, aldrig en verklig kostnad.
        for i, s in enumerate(slots):
            if s.get("ev_avoid"):
                # Undvik-straffet följer prisernas storlek (dubbla högsta priset): samma beteende i en valuta med
                # stora tal som i en med små. Utan några priser alls gäller grundvärdet.
                avoid = 2.0 * biggest if biggest > 0 else AVOID_PENALTY_SEK_KWH
                cost.append(avoid * dt * ev_kw[i])
        cost.append(50.0 * penalty_scale * ev_unmet)     # hellre dyr laddning än en bil som inte blir full, men aldrig före nätets gräns
    # Effektavgift (valfri): varje kW som en period hamnar över dygnets bas kostar priset delat med antalet toppar.
    # Basen är det högsta som redan räknas för dygnet, eller den N:e högsta toppen i månaden om den är högre. Under
    # basen är allt gratis. Se core/peak.py.
    peak_cfg = data.get("peak") or None
    peak_terms: dict[str, tuple[float, Any, str]] = {}
    peak_excess: dict[str, Any] = {}
    if peak_cfg:
        weights = [float(x) for x in peak_cfg["weights"]]
        periods, groups = list(peak_cfg["periods"]), list(peak_cfg["groups"])
        length = float(peak_cfg.get("period_h", 1.0)) or 1.0
        so_far = {str(k): float(v) for k, v in (peak_cfg.get("energy_so_far") or {}).items()}
        members: dict[str, list[int]] = {}
        for i in range(min(n, len(weights))):
            if weights[i] > 0:
                members.setdefault(periods[i], []).append(i)
        for period, idx in members.items():
            group = groups[idx[0]]
            if group not in peak_excess:
                peak_excess[group] = pulp.LpVariable(f"peak_excess_{len(peak_excess)}", lowBound=0)
                cost.append(float(peak_cfg["price_per_kw"][group]) * peak_excess[group])
            avg = (so_far.get(period, 0.0) + pulp.lpSum(grid_import[i] * dt for i in idx)) / length
            model += peak_excess[group] >= weights[idx[0]] * avg - float(peak_cfg["base_kw"][group])
            peak_terms[period] = (weights[idx[0]], avg, group)
    model += pulp.lpSum(cost) - terminal*soc[-1]
    solver, solver_name = pick_solver(30.0)
    status_code = model.solve(solver)
    status = pulp.LpStatus[status_code]
    if status != "Optimal":
        raise RuntimeError(f"Optimeringen misslyckades ({solver_name}): {status}")

    plan = []
    for i, s in enumerate(slots):
        c, d = pulp.value(charge[i]), pulp.value(discharge[i])
        if c > 0.01:
            action, power = "charge", c
        elif d > 0.01:
            action, power = "discharge", d
        else:
            action, power = "idle", 0.0
        plan.append({
            "start": s["start"], "action": action, "battery_power_kw": round(power, 3),
            "grid_import_kw": round(pulp.value(grid_import[i]), 3),
            "grid_export_kw": round(pulp.value(export[i]), 3),
            "soc_end_pct": round(100*pulp.value(soc[i])/b.capacity_kwh, 2),
            "ev_kw": round(max(0.0, pulp.value(ev_kw[i]) or 0.0), 3),
            "ev_avoid": bool(s.get("ev_avoid")),
            # Effekt huset behöver men som varken nätet (säkringen), solen eller batteriet räcker till.
            "shortfall_kw": round(max(0.0, pulp.value(shortfall[i]) or 0.0), 3),
            # Solel som exportgränsen inte släpper igenom och som inget annat tar: växelriktaren måste strypa den.
            "curtail_kw": round(max(0.0, pulp.value(curtail[i]) or 0.0), 3),
            "buy_price_sek_kwh": float(s["buy_price_sek_kwh"]),
            "sell_price_sek_kwh": float(s["sell_price_sek_kwh"]),
            **({"spot_price_sek_kwh_ex_vat": float(s["spot_price_sek_kwh_ex_vat"])}
               if "spot_price_sek_kwh_ex_vat" in s else {}),
        })

    peak_out = None
    if peak_cfg and peak_terms:
        first = str(peak_cfg["periods"][0])
        planned = {p: round(w * (pulp.value(a) or 0.0), 3) for p, (w, a, g) in peak_terms.items()}
        peak_out = {
            "current_period": first,
            "current_planned_kw": planned.get(first),
            "periods": planned,
            "days": {g: {"base_kw": round(float(peak_cfg["base_kw"][g]), 3),
                         "planned_peak_kw": round(float(peak_cfg["base_kw"][g]) + (pulp.value(x) or 0.0), 3),
                         "extra_cost_sek": round(float(peak_cfg["price_per_kw"][g]) * (pulp.value(x) or 0.0), 2)}
                     for g, x in peak_excess.items()},
        }
    return {
        "peak": peak_out,
        "status": status,
        "solver": solver_name,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "horizon_slots": n,
        "horizon_hours": round(n*dt, 2),
        "terminal_value_sek_kwh": round(terminal, 4),
        "grid_import_limit_kw": round(grid.max_import_kw, 3),
        "objective_sek_including_terminal_value": round(pulp.value(model.objective), 3),
        "price_source": "spot_plus_tariff" if tariff_used else "complete_slot_prices",
        **({"tariff_used": tariff_used.__dict__} if tariff_used else {}),
        "current_decision": plan[0],
        "plan": plan,
        "ev": ({"need_kwh": round(ev_need, 2),
                "planned_kwh": round(sum(p["ev_kw"] for p in plan) * dt, 2),
                "unmet_kwh": round(max(0.0, pulp.value(ev_unmet) or 0.0), 2),
                "max_kw": ev_max, "deadline_slots": ev_until} if ev_active else None),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path, help="JSON med alla nu kända kvartar")
    p.add_argument("--output", type=Path, help="spara svaret här (annars stdout)")
    args = p.parse_args()
    result = optimize(json.loads(args.input.read_text(encoding="utf-8")))
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
