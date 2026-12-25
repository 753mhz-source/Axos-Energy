"""Hela nätter, minut för minut, med riktig laddboxstyrning och en låtsasbil som bara laddar när brytaren är på.

Mål: noll bilar som missar klar-tiden på grund av AXOS, hur planen, sensorerna och omstarterna än beter sig.
Undantag (som AXOS inte kan rå på): brytaren är otillgänglig medan AXOS har pausat, eller målet är fysiskt omöjligt.
"""
import random
from datetime import datetime, timedelta

import pytest

from custom_components.axos_energy.ev_charge import (DEADLINE_MARGIN_MIN, NEED_BUFFER, POWER_FACTOR, EvChargerControl,
                                                     decide)

T0 = datetime(2026, 12, 16, 21, 0)


class State:
    def __init__(self, state):
        self.state = state


class FakeServices:
    def __init__(self, hass):
        self.hass = hass

    async def async_call(self, domain, service, data, blocking=True):
        if self.hass.available:
            self.hass.sw = "on" if service == "turn_on" else "off"


class FakeHass:
    def __init__(self):
        self.sw = "on"
        self.available = True
        self.services = FakeServices(self)

    class _S:
        def __init__(self, h):
            self.h = h

        def get(self, entity_id):
            return State(self.h.sw if self.h.available else "unavailable")

    @property
    def states(self):
        return FakeHass._S(self)


async def night(seed, *, restarts=False, plan_bad=False, soc_unknown=False, unavailable=False, wants_never=True):
    rng = random.Random(seed)
    kw = rng.choice([1.4, 2.3, 3.7, 7.4, 11.0, 22.0])
    delivered_total = rng.uniform(3, 55)               # det bilen verkligen behöver
    hours = rng.uniform(2, 14)
    ready = T0 + timedelta(hours=hours)
    hass = FakeHass()
    charger = EvChargerControl(hass, "switch.laddbox")
    delivered, now, step = 0.0, T0, timedelta(minutes=1)
    unavailable_until = None
    ever_unavailable_while_paused = False
    while now < ready and delivered < delivered_total - 1e-9:
        if unavailable and rng.random() < 0.002 and unavailable_until is None:
            unavailable_until = now + timedelta(minutes=rng.randint(2, 40))
        hass.available = unavailable_until is None or now >= unavailable_until
        if hass.available:
            unavailable_until = None
        elif charger.we_turned_off:
            ever_unavailable_while_paused = True
        if restarts and rng.random() < 0.003:          # HA startas om: AXOS laddas om, släpper allt
            await charger.release()
            charger = EvChargerControl(hass, "switch.laddbox")
        remaining = delivered_total - delivered
        need = remaining
        if soc_unknown and rng.random() < 0.3:
            need = float("nan")                        # bilens nivå okänd just nu
        ok = not (plan_bad and rng.random() < 0.5)
        wants = False if wants_never else rng.random() < 0.5
        action, why = decide(now, need_kwh=need, max_kw=kw, ready_by=ready, plan_ok=ok, plan_wants_charge=wants,
                             paused_since=charger.paused_since)
        if action == "release":
            await charger.release()
        else:
            await charger.apply(now, action == "on", why)
        if hass.sw == "on" and hass.available:
            delivered += kw * POWER_FACTOR * step.total_seconds() / 3600
        now += step
    feasible = kw * POWER_FACTOR * (hours - DEADLINE_MARGIN_MIN / 60) >= delivered_total * NEED_BUFFER * 1.01
    return delivered, delivered_total, feasible, ever_unavailable_while_paused


@pytest.mark.parametrize("flags", [
    {}, {"restarts": True}, {"plan_bad": True}, {"soc_unknown": True},
    {"restarts": True, "plan_bad": True, "soc_unknown": True}, {"wants_never": False},
])
async def test_car_is_always_full_in_time_when_it_is_physically_possible(flags):
    failures = []
    for seed in range(120):
        delivered, needed, feasible, _ = await night(seed, **flags)
        if feasible and delivered < needed - 1e-6:
            failures.append((seed, round(delivered, 2), round(needed, 2)))
    assert failures == [], f"{len(failures)} bilar blev inte fulla: {failures[:5]}"


async def test_unavailable_charger_only_hurts_when_it_happens_during_a_pause():
    """Brytaren försvinner slumpmässigt. Faller det mitt i en paus kan AXOS inte slå på: det räknas separat och rapporteras."""
    failures_outside_pause, hurt_in_pause = [], 0
    for seed in range(150):
        delivered, needed, feasible, hit_pause = await night(seed, unavailable=True)
        if feasible and delivered < needed - 1e-6:
            if hit_pause:
                hurt_in_pause += 1
            else:
                failures_outside_pause.append(seed)
    assert failures_outside_pause == []
    assert hurt_in_pause <= 15            # sällsynt, och det är därför pausen kräver gott om tid över
