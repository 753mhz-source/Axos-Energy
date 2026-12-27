"""Billaddningsskydd: batteriet ska inte tömmas in i bilen, oavsett tid på dygnet.

Ren logik utan Home Assistant. Anropas en gång per minut med aktuella mätvärden
och svarar med vad styrningen ska göra just nu.

Två lägen:
- "freeze": batteriet urladdas inte alls medan bilen laddar (hold på nuvarande nivå).
- "allow":  inget skydd, batteriet får täcka bilen också (t.ex. panikladdning
            mitt på dagen när batteriet ändå ska användas).
- "auto":   väljer själv: "allow" när elpriset nu är högre än batteriets värde
            senare (planerarens uppskattning), annars "freeze".
- "limit":  batteriet får täcka husets egen last men inte bilens. Kräver att
            växelriktaren kan begränsa urladdningsströmmen.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class EvConfig:
    threshold_kw: float = 1.0          # över detta räknas bilen som laddande (minsta laddning, 6 A på en fas, är ca 1,4 kW)
    use_load_fallback: bool = False    # utan laddboxsensor: gissa på husets last? AV som standard: en ugn eller värmepump är ingen bil
    fallback_load_kw: float = 2.5      # gäller bara om use_load_fallback är på: husets last över detta
    on_delay_s: int = 60               # så länge måste det vara över tröskeln
    off_delay_s: int = 300             # så länge måste det vara under innan skyddet släpps
    min_soc_pct: float = 10.0
    mode: str = "freeze"               # "freeze", "limit", "allow" eller "auto"
    battery_voltage_v: float | None = None
    max_discharge_a: float = 26.0      # växelriktarens normala max
    ratchet_pct: int = 2               # höj frysnivån när batteriet laddats upp så här mycket


@dataclass
class Action:
    kind: str                          # "none" | "hold" | "limit" | "release"
    soc_target: int | None = None      # för "hold"
    discharge_a: float | None = None   # för "limit"
    reason: str = ""


@dataclass
class EvProtector:
    cfg: EvConfig = field(default_factory=EvConfig)
    active: bool = False
    target: int | None = None
    _above_since: datetime | None = None
    _below_since: datetime | None = None
    _last_limit: float | None = None
    _ev_seen: bool = False                 # laddboxens effektsensor har visat ett värde (finns alltså)
    _lost_since: datetime | None = None    # sensorn försvann medan skyddet var aktivt

    def _charging_signal(self, ev_kw: float | None, load_kw: float) -> bool:
        if ev_kw is not None:
            return ev_kw >= self.cfg.threshold_kw
        return self.cfg.use_load_fallback and load_kw >= self.cfg.fallback_load_kw

    def _mode(self, buy_price: float | None, battery_value: float | None) -> str:
        if self.cfg.mode != "auto":
            return self.cfg.mode
        if buy_price is None or battery_value is None:
            return "freeze"  # saknas underlag: säkra valet
        return "allow" if buy_price > battery_value else "freeze"

    def update(self, now: datetime, soc_pct: float, load_kw: float,
               ev_kw: float | None = None, buy_price: float | None = None,
               battery_value: float | None = None) -> Action:
        cfg = self.cfg
        mode = self._mode(buy_price, battery_value)
        if mode == "allow":
            was_active, self.active, self.target = self.active, False, None
            self._above_since = self._below_since = self._last_limit = None
            return Action("release", reason="skydd av") if was_active else Action("none")
        if ev_kw is None and self.active and self._ev_seen:
            # Laddboxens effektsensor försvann medan bilen laddade: tolka det inte som att bilen slutat ladda.
            # Skyddet ligger kvar (högst en timme utan sensor), och släpps först när sensorn visar att laddningen slutat.
            if self._lost_since is None:
                self._lost_since = now
            if now - self._lost_since < timedelta(hours=1):
                return Action("none")
        else:
            self._lost_since = None
        if ev_kw is not None:
            self._ev_seen = True
        charging = self._charging_signal(ev_kw, load_kw)
        if charging:
            self._below_since = None
            self._above_since = self._above_since or now
        else:
            self._above_since = None
            self._below_since = self._below_since or now

        if not self.active:
            if charging and now - self._above_since >= timedelta(seconds=cfg.on_delay_s):
                self.active = True
                self.target = min(100, max(math.ceil(cfg.min_soc_pct), math.ceil(soc_pct)))
                return self._engage(load_kw, ev_kw, "bil laddar")
            return Action("none")

        # Aktivt: släpp när det varit lugnt tillräckligt länge.
        if not charging and now - self._below_since >= timedelta(seconds=cfg.off_delay_s):
            self.active, self.target, self._last_limit = False, None, None
            return Action("release", reason="bilen har slutat ladda")
        # Solen kan ha laddat batteriet: höj nivån så att vinsten behålls.
        if mode == "freeze" and soc_pct - (self.target or 0) >= cfg.ratchet_pct:
            self.target = min(100, math.ceil(soc_pct))
            return Action("hold", soc_target=self.target, reason="höjer frysnivån")
        if mode == "limit":
            before = self._last_limit
            action = self._engage(load_kw, ev_kw, "")
            if action.discharge_a != before:
                return action
        return Action("none")

    def _engage(self, load_kw: float, ev_kw: float | None, reason: str) -> Action:
        cfg = self.cfg
        if cfg.mode == "limit" and cfg.battery_voltage_v:
            base_kw = max(0.0, load_kw - (ev_kw or 0.0))
            # Ingen husförbrukning utöver bilen: ingen urladdning alls (annars går den ström som tillåts till bilen).
            amps = 0.0 if base_kw <= 0.05 else round(min(cfg.max_discharge_a,
                                                          max(1.0, base_kw * 1000 / cfg.battery_voltage_v * 1.1)), 1)
            self._last_limit = amps
            return Action("limit", discharge_a=amps, reason=reason or "följer husets last")
        return Action("hold", soc_target=self.target, reason=reason)
