"""Stresstest för alla märken: slumpade dygn med planbyten, säkringsgränser, avbrott, tysta fel och batterinivå
som försvinner. Kontrollerar det som aldrig får hända: laddning över säkringsgränsen, laddning utan batterinivå
efter två rundor, en växelriktare som inte släpps, och fel som når Home Assistant."""
from __future__ import annotations

import random
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from tests import brand_fakes as bf
from tests.test_brands import KEYS, MAX_KW, make


ALLOWED_OVER = {"huawei_solar": 20, "sonnen": 10}


@pytest.mark.parametrize("seed", range(30))
@pytest.mark.parametrize("key", KEYS)
async def test_random_days_never_break_the_rules(hass: HomeAssistant, freezer, key, seed):
    rng = random.Random(f"{key}-{seed}")
    fake, driver, ctrl = make(hass, key)
    mode, kw, soc, cap = "self_use", 0.0, 50.0, None
    soc_missing = 0
    outage = None
    over = 0
    violations = []
    for minute in range(1440):
        if rng.random() < 0.05:
            mode = rng.choice(["grid_charge", "grid_charge", "hold", "self_use", "feed_in"])
            kw = round(rng.uniform(0.5, MAX_KW + 2), 1)
        if rng.random() < 0.03:
            cap = rng.choice([None, None, round(rng.uniform(0, MAX_KW + 1), 2)])
        fake.fail = rng.random() < 0.02
        fake.ignore = rng.random() < 0.01
        main = bf.MAIN_ENTITY[key]
        if outage and outage[0] <= minute:
            hass.states.async_set(main, outage[1], outage[2])            # integrationen tillbaka
            outage = None
        if main and outage is None and rng.random() < 0.01:
            st = hass.states.get(main)
            outage = (minute + rng.randint(1, 5), st.state, dict(st.attributes))
            hass.states.async_set(main, "unavailable", dict(st.attributes))
        soc_value = None if rng.random() < 0.02 else soc
        soc_missing = soc_missing + 1 if soc_value is None else 0
        ctrl.fuse_cap_kw = cap
        now = bf.now()
        plan = {"generated_at": now.isoformat(),
                "optimizer": {"current_decision": {"axos_mode": mode, "axos_power_kw": kw}}}
        try:
            r = await ctrl.tick(now, plan, soc_pct=soc_value, load_kw=1.0, ev_kw=None)
        except Exception as err:   # noqa: BLE001
            violations.append(f"{minute}: fel nådde Home Assistant: {err!r}")
            break
        await hass.async_block_till_done()
        fake.fail = fake.ignore = False
        dev = fake.mode()
        if r.action == "grid_charge" and cap is not None and driver.power_control and fake.power() is not None \
                and fake.power() > cap * 1000 + 100:
            over += 1
            # Ett tyst ignorerat kommando kan inte märkas i samma runda. Nästa runda skriver igen (en minut). Huawei och
            # sonnen styrs med tjänster som inte går att läsa tillbaka: de skickas om var 20:e respektive 10:e minut.
            if over > ALLOWED_OVER.get(key, 1):
                violations.append(f"{minute}: laddar {fake.power()} W över gränsen {cap} kW i {over} minuter")
        else:
            over = 0
        if r.action == "grid_charge" and cap is not None:
            if not driver.power_control and cap < MAX_KW:
                violations.append(f"{minute}: full effekt fast gränsen är {cap} kW")
        if soc_missing >= 3 and dev == "charge" and not ctrl.report.gave_up and r.action != "fel":
            violations.append(f"{minute}: laddar utan batterinivå ({r.action})")
        if dev == "charge":
            soc = min(95.0, soc + 0.3)
        elif dev == "normal":
            soc = max(8.0, soc - 0.1)
        freezer.tick(timedelta(minutes=1))
    if outage:
        hass.states.async_set(bf.MAIN_ENTITY[key], outage[1], outage[2])
    fake.fail = fake.ignore = False
    await ctrl.release()
    await hass.async_block_till_done()
    assert not violations, violations[:5]
    assert fake.mode() == "normal" and not ctrl.release_pending
    assert fake.writes() <= 600, fake.writes()          # slumpen byter läge ofta; ett vanligt dygn är under 40

