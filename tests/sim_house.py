"""Ett helt hus i simulering: riktig fysik, riktiga priser, väder som inte stämmer med prognosen, och AXOS som styr.

Planeraren, styrningen och billaddningsskyddet är de riktiga. Det enda som är låtsas är växelriktaren (SimDriver) och
verkligheten (sol, last, nät). Planen räknas om med jämna mellanrum, precis som i Home Assistant.
"""
from __future__ import annotations

import asyncio
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core import planner
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.drivers.base import Driver

TZ = ZoneInfo("Europe/Stockholm")
DT = 0.25


class SimDriver(Driver):
    capabilities = frozenset({"limit_discharge"})

    def __init__(self) -> None:
        self.mode, self.power, self.writes, self.fail = "self_use", 0.0, 0, False

    def _w(self, mode: str, power: float = 0.0) -> None:
        if self.fail:
            raise RuntimeError("växelriktaren svarar inte")
        if mode != self.mode or power != self.power:
            self.writes += 1
        self.mode, self.power = mode, power

    async def grid_charge(self, power_kw): self._w("grid_charge", power_kw)
    async def hold(self, soc_pct): self._w("hold")
    async def normal(self): self._w("self_use")
    async def limit_discharge(self, amps): pass
    async def feed_in(self, soc_pct): self._w("feed_in")


def bell(hour: float, peak: float, sunrise=5.0, sunset=21.0) -> float:
    if not sunrise < hour < sunset:
        return 0.0
    mid, half = (sunrise + sunset) / 2, (sunset - sunrise) / 2
    return peak * max(0.0, 1 - ((hour - mid) / half) ** 2)


@dataclass
class World:
    """Allt som är sant, och allt AXOS får veta (prognoserna)."""
    spot: list[float]                       # elpris per kvart (inkl. moms), 2 dygn
    solar_forecast_kw: list[float]          # vad prognosen säger
    solar_actual_kw: list[float]            # vad solen faktiskt gav
    load_kw: list[float]                    # husets verkliga last
    start: datetime = field(default_factory=lambda: datetime(2026, 6, 20, 0, 0, tzinfo=TZ))


def make_world(seed: int, *, prices="swedish", weather="perfect", season="summer", load="normal") -> World:
    rnd = random.Random(seed)
    n = 192
    peak = {"summer": 6.0, "spring": 3.5, "winter": 0.9, "none": 0.0}[season]
    spot: list[float] = []
    scale = rnd.uniform(0.6, 1.8)
    for i in range(n):
        h = (i % 96) / 4
        day = i // 96
        if prices == "flat":
            v = 1.0
        elif prices == "negative_midday":
            v = -0.5 if 11 <= h < 15 else (0.4 if h < 6 else 1.6)
        elif prices == "spiky":
            v = 0.8 + (12.0 if rnd.random() < 0.03 else 0.0) + rnd.uniform(-0.2, 0.3)
        elif prices == "rising":
            v = 0.3 + 0.015 * i
        else:   # swedish: billigt natt, topp morgon och kväll, dag däremellan
            v = 0.3 if h < 6 else (1.5 if 6 <= h < 9 else (0.8 if h < 17 else (3.2 if h < 21 else 1.0)))
            v *= scale * (1.0 + 0.25 * day)
        spot.append(round(v, 3))
    forecast = [bell((i % 96) / 4, peak) for i in range(n)]
    actual = []
    for i, f in enumerate(forecast):
        h = (i % 96) / 4
        factor = {"perfect": 1.0, "overcast": 0.25, "forecast_too_gloomy": 1.0, "zero": 0.0, "erratic": rnd.uniform(0.1, 1.2),
                  "slightly_over": 0.85, "slightly_under": 1.15}[weather]
        actual.append(f * factor if weather != "forecast_too_gloomy" else bell(h, peak))
    if weather == "forecast_too_gloomy":
        forecast = [f * 0.3 for f in forecast]
    base = {"normal": 0.5, "high": 1.6, "tiny": 0.15}[load]
    loads = []
    for i in range(n):
        h = (i % 96) / 4
        v = base * (1 + 0.8 * math.exp(-((h - 7.5) / 1.2) ** 2) + 1.4 * math.exp(-((h - 19) / 1.8) ** 2)) + rnd.uniform(0, 0.15)
        if rnd.random() < 0.02:
            v += rnd.uniform(1.5, 4.0)       # vattenkokare, spis, tvättmaskin
        loads.append(round(v, 3))
    return World(spot, forecast, actual, loads)


def cfg_for(**over) -> dict[str, float]:
    return {"battery_capacity_kwh": 12.0, "max_battery_power_kw": 5.0, "soc_min_pct": 10.0, "soc_max_pct": 100.0,
            "grid_transfer_ex_vat_sek_kwh": 0.25, "sell_deduction_sek_kwh": 0.0, **over}


@dataclass
class Result:
    cost: float
    baseline: float
    min_soc_kwh: float
    max_soc_kwh: float
    writes: int
    grid_charged_kwh: float
    exported_kwh: float
    imported_kwh: float
    failures: int
    gave_up: bool
    modes: dict[str, int]
    final_mode: str = ""
    soc_start_kwh: float = 0.0
    soc_end_kwh: float = 0.0
    base_soc_end_kwh: float = 0.0
    stored_value: float = 0.0       # vad en lagrad kWh är värd i morgon (kr), så att dygnen kan jämföras rättvist

    @property
    def adjusted(self) -> float:
        """Kostnad där det som ligger kvar i batteriet räknas som värt något."""
        return self.cost - (self.soc_end_kwh - self.soc_start_kwh) * self.stored_value

    @property
    def adjusted_baseline(self) -> float:
        return self.baseline - (self.base_soc_end_kwh - self.soc_start_kwh) * self.stored_value


def physics(mode: str, power: float, soc: float, solar: float, load: float, cap: float, p_max: float, lo: float, hi: float,
            eff_c: float, eff_d: float, fuse_kw: float = 1e9) -> tuple[float, float, float, float]:
    """En kvart. Returnerar (ny nivå kWh, import kW, export kW, nätladdat kW)."""
    net = solar - load
    charge = discharge = grid_charge = 0.0
    if mode == "grid_charge":
        want = min(power, p_max)
        room = (hi - soc) / (eff_c * DT)
        charge = max(0.0, min(want, room))
        grid_charge = max(0.0, charge - max(0.0, net))
        net -= charge
    elif net > 0 and mode != "feed_in":                 # feed_in: solöverskottet säljs i stället för att laddas in
        room = (hi - soc) / (eff_c * DT)
        charge = max(0.0, min(net, p_max, room))
        net -= charge
    elif mode in ("self_use", "feed_in") and net < 0:
        avail = (soc - lo) * eff_d / DT
        discharge = max(0.0, min(-net, p_max, avail))
        net += discharge
    new = min(hi, max(lo, soc + charge * eff_c * DT - discharge * DT / eff_d))
    physics.throughput = (new - soc) if new >= soc else (soc - new)         # kWh som gått genom batteriet den här kvarten
    return new, max(0.0, -net), max(0.0, net), grid_charge


async def run_day(world: World, *, cfg: dict[str, float] | None = None, soc0: float = 50.0, quarters: int = 96,
                  replan_every: int = 8, tmp: Path, history: bool = True, fail_plan_after: int | None = None,
                  outage: tuple[int, int] | None = None, driver_fail: tuple[int, int] | None = None, tomorrow_from_q: int = 0,
                  ev: EvProtector | None = None, observer=None) -> Result:
    """Kör ett dygn. outage = (från kvart, till kvart): AXOS tickar inte alls (Home Assistant nere). driver_fail: växelriktaren
    svarar inte. fail_plan_after: planeringen kastar fel efter den kvarten (t.ex. prisinhämtningen slutar fungera)."""
    c = {**planner.DEFAULTS, **cfg_for(), **(cfg or {})}
    if c.get("degradation_sek_per_kwh") is None:      # som coordinator._planner_cfg: standard i kronor
        c["degradation_sek_per_kwh"] = 0.25
    cap, p_max = c["battery_capacity_kwh"], c["max_battery_power_kw"]
    lo, hi = cap * c["soc_min_pct"] / 100, cap * c["soc_max_pct"] / 100
    ec, ed = c["charge_efficiency"], c["discharge_efficiency"]
    driver = SimDriver()
    ctrl = AxosController(driver, ev or EvProtector(EvConfig()), soc_min_pct=c["soc_min_pct"], soc_max_pct=c["soc_max_pct"])
    soc = cap * soc0 / 100
    base_soc = soc
    cost = base_cost = 0.0
    min_soc = max_soc = soc
    grid_charged = exported = imported = 0.0
    modes: dict[str, int] = {}
    plan = None
    plan_q = 0
    hist = ([{"start": (world.start - timedelta(minutes=15 * (96 * 7 - i))).isoformat(), "load_kw": world.load_kw[i % 96]}
             for i in range(96 * 7)] if history else [])
    for q in range(quarters):
        now = world.start + timedelta(minutes=15 * q + 1)
        soc_pct = soc / cap * 100
        in_outage = outage is not None and outage[0] <= q < outage[1]
        if not in_outage:
            if plan is None or (q - plan_q) >= replan_every:
                if fail_plan_after is not None and q >= fail_plan_after:
                    plan = plan                                           # planeringen faller: gamla planen blir bara äldre
                else:
                    known = 192 if q >= tomorrow_from_q else 96        # morgondagens priser kommer först vid ca 13
                    rows = [{"start": (world.start + timedelta(minutes=15 * i)).isoformat(), "value": world.spot[i]} for i in range(q, known)]
                    watts = {(world.start + timedelta(minutes=15 * i)).isoformat(): world.solar_forecast_kw[i] * 1000 for i in range(q, known)}
                    live = {"mode": "simulation", "control_writes_enabled": False, "generated_at": now.isoformat(),
                            "measurements": {"soc_pct": soc_pct, "load_kw": world.load_kw[q]},
                            "prices": {"today": rows[:96 - q], "tomorrow": rows[96 - q:]}, "solar_forecast": {"watts": watts}}
                    result = planner.build_simulation(live, hist, [], tmp / "solar.json", now, c)
                    plan, plan_q, plan_made = result, q, now
            if plan is not None:
                idx = min(q - plan_q, len(plan["optimizer"]["plan"]) - 1)
                row = plan["optimizer"]["plan"][idx]
                stamp = plan_made if fail_plan_after is not None else now
                shown = {"generated_at": stamp.isoformat(), "optimizer": {"current_decision": row}}
                driver.fail = driver_fail is not None and driver_fail[0] <= q < driver_fail[1]
                await ctrl.tick(now, shown, soc_pct=soc_pct, load_kw=world.load_kw[q], ev_kw=None)
        modes[driver.mode] = modes.get(driver.mode, 0) + 1
        spot = world.spot[q]
        if observer is not None and plan is not None and not in_outage:
            observer(q, now, plan["optimizer"]["plan"][min(q - plan_q, len(plan["optimizer"]["plan"]) - 1)], world, c)
        buy, sell = planner.buy_price(spot, c), planner.sell_price(spot, c)
        soc, imp, exp, gc = physics(driver.mode, driver.power, soc, world.solar_actual_kw[q], world.load_kw[q], cap, p_max, lo, hi, ec, ed)
        cost += (imp * buy - exp * sell) * DT + c["degradation_sek_per_kwh"] * physics.throughput
        imported += imp * DT
        exported += exp * DT
        grid_charged += gc * DT
        min_soc, max_soc = min(min_soc, soc), max(max_soc, soc)
        base_soc, bimp, bexp, _ = physics("self_use", 0.0, base_soc, world.solar_actual_kw[q], world.load_kw[q], cap, p_max, lo, hi, ec, ed)
        base_cost += (bimp * buy - bexp * sell) * DT + c["degradation_sek_per_kwh"] * physics.throughput
    tomorrow = [planner.buy_price(v, c) for v in world.spot[96:192]]
    value = (sum(tomorrow) / len(tomorrow)) * ed * 0.8      # lagrad energi är värd en bit av morgondagens snittpris
    return Result(cost, base_cost, min_soc, max_soc, driver.writes, grid_charged, exported, imported, ctrl.report.failures,
                  ctrl.report.gave_up, modes, driver.mode, cap * soc0 / 100, soc, base_soc, value)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)
