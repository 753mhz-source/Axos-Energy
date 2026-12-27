"""En realistisk anläggning, minut för minut, i flera dygn: så som riktig hårdvara beter sig, inte som en lärobok.

Skillnaden mot sim_house.py (den perfekta växelriktaren):
- Växelriktaren tar effekt från nätet, batteriet får ungefär 5 % mindre (omvandlingsförlust), och lagrar ytterligare
  lite mindre (batteriets egen förlust).
- Effekten går upp gradvis efter ett nytt kommando (uppstart), och batteriet har ett eget tak som kan sjunka i kyla.
- Växelriktaren har ett eget tak (number max 10 kW) som inte är samma sak som batteriets.
- Modbus kan hacka: sensorn visar 0 och skrivningar misslyckas under några minuter.
- Växelriktaren kan själv hoppa tillbaka till Self Use (t.ex. efter ett avbrott).
- Huset drar ström per fas, med enfaslaster (vattenkokare, ugn) och trefaslaster (bastu), och huvudsäkringen gäller per fas.

Riktig planerare, riktig styrning, riktig inlärning av maxeffekt och samma koppling mellan dem som i coordinator.py.
Allt slumpmässigt har ett fast frö: samma körning ger alltid exakt samma siffror.
"""
from __future__ import annotations

import asyncio
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core import planner
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.core.charge_watch import ChargeWatch
from custom_components.axos_energy.core.fuse_guard import FuseGuard
from custom_components.axos_energy.core.charge_zones import ChargeZones
from custom_components.axos_energy.core.standby import StandbyLearner
from custom_components.axos_energy.core.installation_model import CapacityEstimator
from custom_components.axos_energy.core.power_learn import PowerLimitLearner
from custom_components.axos_energy.drivers.base import Driver
from custom_components.axos_energy.drivers.foxess_modbus import DriverError

TZ = ZoneInfo("Europe/Stockholm")
VOLT = 230.0


@dataclass
class Hardware:
    """Hur den riktiga anläggningen beter sig. Standard: en 15,6 kWh LFP med 8 kW-växelriktare, som hemma."""
    capacity_kwh: float = 15.6
    soc0_pct: float = 30.0
    inverter_ac_max_kw: float = 10.0          # vad växelriktarens number-entitet tillåter
    battery_dc_max_kw: float = 8.6            # batteriets verkliga laddtak (DC), i värme
    cold_dc_max_kw: float = 5.0               # batteriets tak när det är kallt
    cold_days: tuple[int, ...] = ()           # vilka dygn batteriet är kallt
    conversion: float = 7.143 / 7.5           # nät -> batteri (uppmätt hos en riktig anläggning)
    storage_eff: float = 0.98                 # batteri -> lagrat
    discharge_eff: float = 0.95               # lagrat -> huset
    ramp_kw_per_min: float = 3.5              # hur snabbt effekten går upp efter ett nytt kommando
    dropouts: tuple[tuple[int, int], ...] = ()   # (från minut, till minut): Modbus hackar
    reverts: tuple[int, ...] = ()             # minuter då växelriktaren själv hoppar till Self Use
    fuse_a: float = 20.0
    min_soc_pct: float = 10.0
    taper_from_pct: float | None = None       # batteriet bromsar själv ovanför denna nivå (mot fullt), None = aldrig
    taper_min_kw: float = 0.5                 # det som återstår av laddeffekten vid 100 %
    taper_kind: str = "linear"                # "linear": mjuk inbromsning, "step": BMS:en halverar i trappsteg
    noise_pct: float = 0.0                    # brus i den uppmätta batterieffekten (± procent)
    soc_lag_min: int = 0                      # batterinivån som AXOS ser släpar så här många minuter
    soc_jump_at: float | None = None          # BMS:en kalibrerar om: visad nivå hoppar upp 8 % när den passerar denna
    low_soc_below: float | None = None        # under denna nivå tar batteriet bara low_soc_kw
    low_soc_kw: float = 2.0
    restarts: tuple[int, ...] = ()            # minuter då Home Assistant startas om (AXOS sparar och läser tillbaka)
    counter_jumps: tuple[tuple[int, float], ...] = ()   # (minut, kWh): batteriets laddräknare hoppar, t.ex. vid omstart
    # --- konstiga växelriktare och tröga batterier ------------------------------------------------------------------------
    cmd_delay_min: int = 0                    # kommandon via moln: verkställs så här många minuter senare
    write_fail_rate: float = 0.0              # andel skrivningar som nekas (fel tillbaka), slumpmässigt
    wake_delay_min: int = 0                   # batteriet sover efter vila: tar ingen laddning de första minuterna
    cold_refuse_days: tuple[int, ...] = ()    # dygn då BMS:en vägrar ladda helt (under 0 °C i cellerna)
    frozen_power: tuple[tuple[int, int], ...] = ()   # (från, till): batterieffekten som AXOS ser står still
    frozen_soc: tuple[tuple[int, int], ...] = ()     # (från, till): batterinivån som AXOS ser står still
    power_sign_flipped: bool = False          # sensorn visar laddning som negativ effekt
    ignores_charge: bool = False              # växelriktaren tar emot kommandot men laddar aldrig (fel fjärrläge)
    fuse_sensors: str = "phases"              # belastningsskyddet ser "phases" (A per fas), "total" (husets kW) eller "none"
    learn_zones: bool = True                  # fart-zonerna lärs och planen räknar med dem
    standby_kw: float = 0.0                   # batteriets egen förbrukning (styrning, värme), förbi växelriktaren
    flat_prices: bool = False                 # nästan samma pris hela dygnet: inget lönar sig att ladda
    axos_3_1_0: bool = False                  # som före 3.1.1: planen låtsas att nivån är minst lägsta, inget skyddsnät


class RealInverter(Driver):
    capabilities = frozenset({"limit_discharge"})

    def __init__(self, hw: Hardware) -> None:
        self.hw = hw
        self.mode = "self_use"
        self.cmd_kw = 0.0
        self.hold_soc = hw.min_soc_pct
        self.ac_now = 0.0                     # nuvarande laddeffekt från nätet (med uppstart)
        self.max_power_kw = 99.0              # sätts av AXOS (provvärdet), växelriktaren kapar till sitt eget tak
        self.writes = 0
        self.down = False
        self.minute = 0
        self.queue: list[tuple[int, str, float, float | None]] = []   # kommandon som väntar (moln)
        self.rng = random.Random(4711)
        self.failed_writes = 0

    def _set(self, mode: str, kw: float = 0.0, soc: float | None = None) -> None:
        if self.down:
            raise DriverError("Modbus svarar inte")
        kw = min(kw, self.max_power_kw, self.hw.inverter_ac_max_kw)
        last = self.queue[-1] if self.queue else (0, self.mode, self.cmd_kw, self.hold_soc)
        changed = mode != last[1] or abs(kw - last[2]) > 1e-9 or (soc is not None and soc != last[3])
        if changed and self.hw.write_fail_rate and self.rng.random() < self.hw.write_fail_rate:
            self.failed_writes += 1
            raise DriverError("växelriktaren nekade skrivningen")
        if changed:
            self.writes += 1
        if self.hw.cmd_delay_min:
            if changed:
                self.queue.append((self.minute + self.hw.cmd_delay_min, mode, kw, soc))
            return
        self._apply(mode, kw, soc)

    def _apply(self, mode: str, kw: float, soc: float | None) -> None:
        if mode != self.mode:
            self.ac_now = 0.0                 # nytt läge: effekten börjar om från noll
        self.mode, self.cmd_kw = mode, kw
        if soc is not None:
            self.hold_soc = soc

    def deliver_due(self, minute: int) -> None:
        while self.queue and self.queue[0][0] <= minute:
            _, mode, kw, soc = self.queue.pop(0)
            self._apply(mode, kw, soc)

    async def grid_charge(self, power_kw): self._set("grid_charge", power_kw)
    async def hold(self, soc_pct): self._set("hold", soc=float(soc_pct))
    async def normal(self): self._set("self_use", soc=self.hw.min_soc_pct)
    async def feed_in(self, soc_pct): self._set("feed_in", soc=float(soc_pct))
    async def limit_discharge(self, amps): pass


def winter_prices(days: int, seed: int, flat: bool = False) -> list[float]:
    """Spotpris per kvart (kr/kWh inkl. moms), svensk vinter: billig natt, dyr morgon och kväll.
    flat=True: nästan samma pris hela dygnet (som 22-23 dec), så att det inte lönar sig att ladda alls."""
    rnd = random.Random(seed)
    out = []
    for d in range(days):
        level = rnd.uniform(0.7, 1.4)
        for q in range(96):
            h = q / 4
            base = 0.35 if h < 5 else 1.6 if 6.5 <= h < 9 else 0.9 if h < 16 else 2.4 if h < 20.5 else 1.0
            if flat:
                base = 1.45 + (0.15 if 16 <= h < 20 else 0.0)
            out.append(round(max(0.02, base * level + rnd.uniform(-0.12, 0.12)), 4))
    return out


@dataclass
class House:
    """Last per fas, minut för minut. Grundlast plus enfas- och trefaslaster vid realistiska tider."""
    seed: int
    extra: list[tuple[int, int, int, float]] = field(default_factory=list)   # (från minut, till minut, fas eller -1, kW)

    def __post_init__(self) -> None:
        self.rnd = random.Random(self.seed)

    def phases_kw(self, minute: int) -> list[float]:
        h = (minute % 1440) / 60
        base = 0.35 + (0.5 if 6.5 <= h < 8.5 or 16.5 <= h < 22 else 0.0) + 0.6 * math.sin(minute / 97.0) ** 2
        p = [base * 0.4, base * 0.35, base * 0.25]
        for start, end, phase, kw in self.extra:
            if start <= minute < end:
                if phase < 0:
                    p = [x + kw / 3 for x in p]
                else:
                    p[phase] += kw
        return p


@dataclass
class NightLog:
    minutes: int = 0
    max_phase_a: float = 0.0
    fuse_minutes_over: int = 0
    fuse_max_run: int = 0                     # längsta följd av minuter över säkringen
    fuse_avoidable_run: int = 0               # längsta följd över säkringen som batteristyrningen hade kunnat undvika
    writes: int = 0
    failures_max: int = 0
    gave_up: bool = False
    planning_kw: list[float] = field(default_factory=list)      # vad planen räknade med, varje timme
    learned_kw: float = 0.0
    morning_soc: list[float] = field(default_factory=list)      # batterinivå kl 07:00 varje dygn
    planned_morning_soc: list[float] = field(default_factory=list)
    ignored_windows: int = 0
    cost_sek: float = 0.0
    reverts_fixed_within: list[int] = field(default_factory=list)
    capacity_estimates: list[float] = field(default_factory=list)   # varje godkänd kapacitetsmätning
    capacity_kwh: float = 0.0                                        # vad planen skulle räkna med i slutet
    capacity_used: list[float] = field(default_factory=list)
    charge_alerts: list[tuple[int, str]] = field(default_factory=list)   # (dygn, bedömning) från laddvakten
    zones: tuple = (None, None)                                      # uppmätt fart 78–90 % och 90–100 %
    min_soc_pct: float = 100.0                                       # lägsta verkliga nivå (efter de första 3 h)
    standby_kw: float | None = None                                  # uppmätt egen förbrukning


async def run_days(days: int, hw: Hardware, house: House, *, seed: int = 1, tmp: Path,
                   start: datetime = datetime(2026, 12, 21, 0, 0, tzinfo=TZ),
                   nominal_kwh: float | None = None) -> NightLog:
    spot = winter_prices(days + 2, seed, flat=hw.flat_prices)
    utc0 = start.astimezone(timezone.utc)

    def at(minutes: int) -> datetime:
        """Riktig tid: räknas i UTC och visas i svensk tid, så att natten med sommar- eller vintertid blir rätt."""
        return (utc0 + timedelta(minutes=minutes)).astimezone(TZ)
    cfg = {**planner.DEFAULTS, "battery_capacity_kwh": hw.capacity_kwh, "soc_min_pct": hw.min_soc_pct,
           "soc_max_pct": 100.0, "main_fuse_a": hw.fuse_a, "grid_phases": 3,
           "grid_transfer_ex_vat_sek_kwh": 0.25, "sell_deduction_sek_kwh": 0.0}
    if cfg.get("degradation_sek_per_kwh") is None:      # som coordinator._planner_cfg: standard i kronor
        cfg["degradation_sek_per_kwh"] = 0.25
    if hw.axos_3_1_0:
        cfg["battery_standby_kw"], cfg["soc_reserve_pct"] = 0.0, 0.0
    standby = StandbyLearner()
    inv = RealInverter(hw)
    cap = CapacityEstimator(nominal_kwh=nominal_kwh or hw.capacity_kwh)
    charged_total = discharged_total = 0.0
    learner = PowerLimitLearner(limit_kw=7.5, hard_max_kw=min(150.0, hw.capacity_kwh * 5), efficiency=0.95)
    inv.max_power_kw = learner.limit_kw
    ctrl = AxosController(inv, EvProtector(EvConfig()), soc_min_pct=hw.min_soc_pct, soc_max_pct=100.0)
    if hw.axos_3_1_0:
        ctrl.rescue_below = 1000.0                    # inget skyddsnät
    ctrl.power_for_command = learner.command_kw
    stored = hw.capacity_kwh * hw.soc0_pct / 100
    log = NightLog()
    plan = None
    plan_at = None
    hist = []
    for i in range(96 * 7):
        t = at(-15 * (96 * 7 - i))
        load = sum(house.phases_kw(i * 15 + 7))
        hist.append({"start": t.isoformat(), "load_kw": round(load, 3)})
    revert_pending: int | None = None
    soc_hist: list[float] = []
    charging_for = idle_for = 0
    watch = ChargeWatch()
    guard = FuseGuard(main_fuse_a=hw.fuse_a, phases=3)
    zones = ChargeZones()
    prev_charge_ac, over_run, avoid_run = 0.0, 0, 0
    last_seen_power, last_seen_soc = 0.0, hw.soc0_pct
    rng = random.Random(seed * 7919)
    for minute in range(days * 1440):
        now = at(minute)
        day = minute // 1440
        soc_pct = stored / hw.capacity_kwh * 100
        inv.down = any(a <= minute < b for a, b in hw.dropouts)
        inv.minute = minute
        phases = house.phases_kw(minute)
        load = sum(phases)
        if minute in hw.reverts and inv.mode != "self_use":
            inv.mode, inv.ac_now = "self_use", 0.0          # växelriktaren hoppar själv tillbaka
            revert_pending = minute
        if minute % 60 == 0:                                  # ny plan varje timme
            q0 = minute // 15
            known = (day + 2) * 96 if now.hour >= 13 else (day + 1) * 96
            rows = [{"start": at(15 * q).isoformat(), "value": spot[q]} for q in range(q0, known)]
            live = {"mode": "simulation", "control_writes_enabled": False, "generated_at": now.isoformat(),
                    "measurements": {"soc_pct": max(soc_pct, hw.min_soc_pct) if hw.axos_3_1_0 else soc_pct,
                                     "load_kw": load},
                    "prices": {"today": rows, "tomorrow": []}, "solar_forecast": {"watts": {}}}
            cfg["max_battery_power_kw"] = learner.planning_kw
            if standby.kw is not None and not hw.axos_3_1_0:
                cfg["battery_standby_kw"] = standby.kw
            for k in [k for k in cfg if k.startswith("taper_")]:
                del cfg[k]
            if hw.learn_zones:
                for zone_at, zone_kw in zones.points(learner.planning_kw)[1:]:
                    cfg[f"taper_{int(zone_at)}_kw"] = zone_kw
            plan = planner.build_simulation(live, hist, [], tmp / f"solar_{seed}.json", now, cfg)
            plan_at = now
            log.planning_kw.append(learner.planning_kw)
            if now.hour == 0:
                target = (start + timedelta(days=day, hours=6, minutes=45)).isoformat()
                for row in plan["optimizer"]["plan"]:
                    if row["start"] == target:                       # nivån när kvarten 06:45-07:00 är slut
                        log.planned_morning_soc.append(float(row["soc_end_pct"]))
                        break
        idx = min(int((now - plan_at).total_seconds() // 900), len(plan["optimizer"]["plan"]) - 1)
        decision = plan["optimizer"]["plan"][idx]
        shown = {"generated_at": now.isoformat(), "optimizer": {"current_decision": decision}}
        # Belastningsskyddet, som coordinator._update_fuse_guard: elmätaren ser huset plus batteriets laddning just nu.
        if hw.fuse_sensors == "phases":
            seen_amps = [(p + prev_charge_ac / 3) * 1000 / VOLT for p in phases]
            fuse_cap = guard.update(now, house_kw=None, phase_amps=seen_amps, battery_ac_kw=prev_charge_ac)
        elif hw.fuse_sensors == "total":
            fuse_cap = guard.update(now, house_kw=load, battery_ac_kw=prev_charge_ac)
        else:
            fuse_cap = None
        ctrl.fuse_cap_kw, ctrl.house_over_fuse = fuse_cap, guard.house_over if fuse_cap is not None else False
        await ctrl.tick(now, shown, soc_pct=soc_pct, load_kw=load, ev_kw=None)
        log.failures_max = max(log.failures_max, ctrl.report.failures)
        log.gave_up = log.gave_up or ctrl.report.gave_up
        if revert_pending is not None and inv.mode != "self_use":
            log.reverts_fixed_within.append(minute - revert_pending)
            revert_pending = None
        # --- fysiken, en minut -------------------------------------------------------------------------------------------
        inv.deliver_due(minute)
        dc_max = hw.cold_dc_max_kw if day in hw.cold_days else hw.battery_dc_max_kw
        if day in hw.cold_refuse_days:
            dc_max = 0.0                                      # BMS:en vägrar ladda i kylan
        if inv.mode == "grid_charge":
            charging_for += 1
        else:
            charging_for = 0
            idle_for += 1
        if hw.wake_delay_min and inv.mode == "grid_charge" and charging_for <= hw.wake_delay_min and idle_for >= 30:
            dc_max = 0.0                                      # batteriet vaknar fortfarande
        elif inv.mode == "grid_charge" and charging_for > hw.wake_delay_min:
            idle_for = 0
        if hw.taper_from_pct is not None and soc_pct > hw.taper_from_pct:   # batteriet bromsar mot fullt
            if hw.taper_kind == "step":
                dc_max = max(hw.taper_min_kw, dc_max * (0.5 if soc_pct < hw.taper_from_pct + 10 else 0.25))
            else:
                left = (100.0 - soc_pct) / (100.0 - hw.taper_from_pct)
                dc_max = max(hw.taper_min_kw, dc_max * left)
        if hw.low_soc_below is not None and soc_pct < hw.low_soc_below:
            dc_max = min(dc_max, hw.low_soc_kw)
        room_dc = max(0.0, (hw.capacity_kwh - stored) / hw.storage_eff * 60)
        charge_ac = discharge_ac = 0.0
        if inv.mode == "grid_charge" and soc_pct < 99.9 and not hw.ignores_charge:
            inv.ac_now = min(inv.cmd_kw, inv.ac_now + hw.ramp_kw_per_min)
            dc = min(inv.ac_now * hw.conversion, dc_max, room_dc)
            charge_ac = dc / hw.conversion
            stored += dc * hw.storage_eff / 60
            measured_dc = dc
        elif inv.mode == "self_use" and soc_pct > hw.min_soc_pct + 0.01:
            avail = (stored - hw.capacity_kwh * hw.min_soc_pct / 100) * hw.discharge_eff * 60
            discharge_ac = max(0.0, min(load, dc_max, avail))
            stored -= discharge_ac / hw.discharge_eff / 60
            measured_dc = -discharge_ac / hw.discharge_eff    # urladdning syns som negativ effekt på sensorn
        else:
            measured_dc = 0.0
        stored -= hw.standby_kw / 60                          # batteriets egen förbrukning, syns inte i växelriktaren
        stored = min(hw.capacity_kwh, max(0.0, stored))
        if minute >= 180:
            log.min_soc_pct = min(log.min_soc_pct, 100 * stored / hw.capacity_kwh)
        inverter_phase = (charge_ac - discharge_ac) / 3
        amps = [(p + inverter_phase) * 1000 / VOLT for p in phases]
        log.max_phase_a = max(log.max_phase_a, max(amps))
        if max(amps) > hw.fuse_a:
            log.fuse_minutes_over += 1
            over_run += 1
            log.fuse_max_run = max(log.fuse_max_run, over_run)
            # Oundvikligt bara om huset ensamt tar mer än säkringen och batteriet redan är på lägsta nivå.
            house_alone_over = max(p * 1000 / VOLT for p in phases) > hw.fuse_a
            if house_alone_over and soc_pct <= hw.min_soc_pct + 0.5:
                avoid_run = 0
            else:
                avoid_run += 1
                log.fuse_avoidable_run = max(log.fuse_avoidable_run, avoid_run)
        else:
            over_run = avoid_run = 0
        prev_charge_ac = charge_ac
        grid_kw = load + charge_ac - discharge_ac
        log.cost_sek += max(0.0, grid_kw) * planner.buy_price(spot[minute // 15], cfg) / 60
        # --- inlärningen, som coordinator._learn_power --------------------------------------------------------------------
        soc_hist.append(soc_pct)
        seen_soc = soc_hist[max(0, len(soc_hist) - 1 - hw.soc_lag_min)]
        if hw.soc_jump_at is not None and seen_soc > hw.soc_jump_at:
            seen_soc = min(100.0, seen_soc + 8.0)
        if hw.noise_pct:
            measured_dc *= 1 + rng.uniform(-hw.noise_pct, hw.noise_pct) / 100
        counter_dc = max(0.0, measured_dc)                    # energiräknaren är en annan sensor än effekten
        if any(a <= minute < b for a, b in hw.frozen_power):
            measured_dc = last_seen_power                     # sensorn har fastnat
        last_seen_power = measured_dc
        if any(a <= minute < b for a, b in hw.frozen_soc):
            seen_soc = last_seen_soc
        last_seen_soc = seen_soc
        seen_power = -measured_dc if hw.power_sign_flipped else measured_dc
        raw_power = seen_power                                # batterieffekten som sensorn visar (för kapaciteten)
        seen_power = abs(seen_power)                          # som coordinator: power_kw läser beloppet
        charged_total += (counter_dc if inv.mode == "grid_charge" else 0.0) / 60
        discharged_total += discharge_ac / hw.discharge_eff / 60
        for jm, jk in hw.counter_jumps:
            if jm == minute:
                charged_total += jk
        if minute in hw.restarts:
            fresh = CapacityEstimator(nominal_kwh=cap.nominal_kwh)
            fresh._now = now
            fresh.restore(cap.to_state())
            cap = fresh
        if not inv.down and minute % 15 == 0:
            standby.observe(now, round(seen_soc), raw_power, hw.capacity_kwh)   # nivån visas i hela procent
        if not inv.down and minute % 5 == 0:
            got = cap.update(seen_soc, charged_total, discharged_total, now, power_kw=raw_power)
            if got is not None:
                log.capacity_estimates.append(round(got, 2))
        charging_cmd = ctrl.report.action == "grid_charge"
        got_watch = watch.observe(now, charging_cmd, float(decision.get("axos_power_kw") or 0.0) if charging_cmd else 0.0,
                                  seen_power if charging_cmd else None, seen_soc)
        if got_watch is not None:
            log.charge_alerts.append((day, got_watch))
        if ctrl.report.action == "grid_charge" and not inv.down and not ctrl.report.fuse_limited:
            commanded = min(learner.command_kw(float(decision.get("axos_power_kw") or 0.0)), inv.max_power_kw)
            zones.observe(now, commanded, seen_power, seen_soc, learner.efficiency)
            if learner.observe(commanded, seen_power, seen_soc, now):
                inv.max_power_kw = learner.limit_kw
        if now.hour == 7 and now.minute == 0:
            log.morning_soc.append(round(soc_pct, 1))
        log.minutes += 1
    log.writes = inv.writes
    log.learned_kw = learner.planning_kw
    log.ignored_windows = learner.ignored_windows
    log.capacity_kwh = cap.effective_kwh
    log.zones = (zones.zone_kw(0), zones.zone_kw(1))
    log.standby_kw = standby.kw
    log.capacity_used = cap._values()
    return log


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)
