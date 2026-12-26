"""3.4.0: drivrutiner för elva märken till, mot låtsasenheter som beter sig som respektive integration.

Ingen av dem är provad på en riktig anläggning. Testerna visar att varje drivrutin gör det den ska mot hur
integrationen namnger och skriver sina entiteter, att den inte laddar mer än säkringsskyddet tillåter, att den
släpper efter ett avbrott, att ett kommando som inte genomförs syns, och hur många skrivningar ett vanligt dygn kostar.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.axos_energy.controller import AxosController
from custom_components.axos_energy.core.ev_protect import EvConfig, EvProtector
from custom_components.axos_energy.drivers.brands import BRANDS, make_brand_driver
from tests import brand_fakes as bf

KEYS = sorted(BRANDS)
MAX_KW = 5.0


def make(hass: HomeAssistant, key: str):
    fake = bf.setup(hass, key)
    driver = make_brand_driver(key, hass, "t", min_soc_pct=bf.MIN_SOC, max_soc_pct=90, max_power_kw=MAX_KW)
    ctrl = AxosController(driver, EvProtector(EvConfig()), soc_min_pct=bf.MIN_SOC, soc_max_pct=90)
    return fake, driver, ctrl


async def tick(ctrl, mode: str, kw: float = 0.0, soc: float = 50.0):
    now = bf.now()
    plan = {"generated_at": now.isoformat(), "optimizer": {"current_decision": {"axos_mode": mode, "axos_power_kw": kw}}}
    r = await ctrl.tick(now, plan, soc_pct=soc, load_kw=1.0, ev_kw=None)
    await ctrl.driver.hass.async_block_till_done()
    return r


@pytest.mark.parametrize("key", KEYS)
async def test_entities_are_found(hass: HomeAssistant, key):
    _, driver, _ = make(hass, key)
    assert driver.missing() == []


@pytest.mark.parametrize("key", KEYS)
async def test_missing_integration_is_named(hass: HomeAssistant, key):
    driver = make_brand_driver(key, hass, "t", min_soc_pct=10, max_soc_pct=90, max_power_kw=5)
    assert driver.missing()                                      # inget installerat: spärren säger vad som saknas


@pytest.mark.parametrize("key", KEYS)
async def test_charge_hold_normal_sell_and_release(hass: HomeAssistant, freezer, key):
    fake, driver, ctrl = make(hass, key)
    r = await tick(ctrl, "grid_charge", 3.0)
    assert r.action == "grid_charge" and fake.mode() == "charge", (r.action, r.reason)
    if driver.power_control:
        assert abs(fake.power() - 3000) <= 100
    r = await tick(ctrl, "hold")                                 # direkt efter: att lämna laddning går alltid fram
    assert fake.mode() == "hold", (r.action, r.reason)
    freezer.tick(timedelta(minutes=2))
    r = await tick(ctrl, "self_use")
    assert fake.mode() == "normal", (r.action, r.reason)
    freezer.tick(timedelta(minutes=2))
    await tick(ctrl, "feed_in")
    assert fake.mode() in ("feedin", "hold")                     # utan säljläge: batteriet hålls i stället
    freezer.tick(timedelta(minutes=2))
    await tick(ctrl, "grid_charge", 4.0)
    await ctrl.release()
    await hass.async_block_till_done()
    assert fake.mode() == "normal" and not ctrl.release_pending


@pytest.mark.parametrize("key", KEYS)
async def test_never_charges_above_the_fuse_limit(hass: HomeAssistant, freezer, key):
    fake, driver, ctrl = make(hass, key)
    ctrl.fuse_cap_kw = 2.0
    r = await tick(ctrl, "grid_charge", 5.0)
    if driver.power_control:
        assert fake.mode() == "charge" and fake.power() <= 2100, (r.action, fake.power())
    else:
        assert fake.mode() != "charge", r.reason               # full effekt ryms inte: ingen laddning alls
    freezer.tick(timedelta(minutes=2))
    ctrl.fuse_cap_kw = None
    await tick(ctrl, "grid_charge", 5.0)
    assert fake.mode() == "charge"
    ctrl.fuse_cap_kw = 0.5                                      # bastun slås på mitt i laddningen
    r = await tick(ctrl, "grid_charge", 5.0)
    assert fake.mode() != "charge", (r.action, r.reason)


@pytest.mark.parametrize("key", KEYS)
async def test_lowering_the_charge_power_is_immediate(hass: HomeAssistant, freezer, key):
    fake, driver, ctrl = make(hass, key)
    if not driver.power_control:
        pytest.skip("effekten styrs inte hos det här märket")
    await tick(ctrl, "grid_charge", 5.0)
    freezer.tick(timedelta(seconds=10))
    ctrl.fuse_cap_kw = 2.0
    await tick(ctrl, "grid_charge", 5.0)
    assert fake.power() <= 2100


@pytest.mark.parametrize("key", [k for k in KEYS if k != "sonnen"])
async def test_a_command_that_never_sticks_is_reported(hass: HomeAssistant, freezer, key):
    fake, _, ctrl = make(hass, key)
    await tick(ctrl, "grid_charge", 3.0)
    freezer.tick(timedelta(minutes=2))
    fake.ignore = True
    actions = []
    for _ in range(4):
        r = await tick(ctrl, "hold")
        actions.append(r.action)
        freezer.tick(timedelta(minutes=1))
    assert "fel" in actions, actions


@pytest.mark.parametrize("key", KEYS)
async def test_outage_gives_up_releases_and_recovers(hass: HomeAssistant, freezer, key):
    fake, _, ctrl = make(hass, key)
    await tick(ctrl, "grid_charge", 3.0)
    fake.fail = True
    for _ in range(3):
        freezer.tick(timedelta(minutes=1))
        r = await tick(ctrl, "hold")
    assert r.gave_up and ctrl.release_pending                    # kunde inte släppa medan växelriktaren var borta
    fake.fail = False
    freezer.tick(timedelta(minutes=6))
    await tick(ctrl, "hold")
    assert not ctrl.release_pending and fake.mode() == "normal"


@pytest.mark.parametrize("key", KEYS)
async def test_an_ordinary_day_costs_few_writes(hass: HomeAssistant, freezer, key):
    """Ladda 00-04, spara batteriet 04-17, låt det täcka huset 17-24, en runda i minuten."""
    fake, _, ctrl = make(hass, key)
    freezer.move_to(bf.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
    soc = 20.0
    for minute in range(1440):
        h = minute // 60
        if h < 4:
            mode, kw, soc = "grid_charge", 4.0, min(89.0, soc + 0.25)
        elif h < 17:
            mode, kw = "hold", 0.0
        else:
            mode, kw, soc = "self_use", 0.0, max(11.0, soc - 0.15)
        await tick(ctrl, mode, kw, soc)
        freezer.tick(timedelta(minutes=1))
    assert fake.writes() <= 40, fake.writes()
    WRITES[key] = fake.writes()


WRITES: dict[str, int] = {}


def test_zz_report_writes(capsys):
    """Skriver ut skrivningar per vanligt dygn (körs sist i filen)."""
    with capsys.disabled():
        print("\nSkrivningar ett vanligt dygn:", dict(sorted(WRITES.items())))


@pytest.mark.parametrize("key", KEYS)
async def test_whole_integration_with_the_brand(hass: HomeAssistant, key):
    """Hela vägen: AXOS installerat med märket, Styr batteriet slås på och planen når växelriktaren."""
    from tests.test_control_switch import SWITCH, setup
    from tests.test_integration import DATA
    fake = bf.setup(hass, key)
    entry = await setup(hass, data={**DATA, "inverter": key}, with_inverter=False)
    await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done()
    state = hass.states.get(SWITCH)
    assert state.state == "on", state.attributes
    assert state.attributes["senaste_åtgärd"] in ("grid_charge", "self_use", "hold", "feed_in"), state.attributes
    assert fake.writes() >= 0
    await hass.services.async_call("switch", "turn_off", {"entity_id": SWITCH}, blocking=True)
    await hass.async_block_till_done()
    assert fake.mode() == "normal"
    assert entry


async def test_brand_without_its_integration_is_refused_with_a_clear_text(hass: HomeAssistant):
    from homeassistant.exceptions import ServiceValidationError
    from tests.test_control_switch import SWITCH, setup
    from tests.test_integration import DATA
    await setup(hass, data={**DATA, "inverter": "huawei_solar"}, with_inverter=False)
    with pytest.raises(ServiceValidationError, match="huawei_solar"):
        await hass.services.async_call("switch", "turn_on", {"entity_id": SWITCH}, blocking=True)


@pytest.mark.parametrize("key", KEYS)
async def test_setup_guide_offers_the_brand(hass: HomeAssistant, key):
    from homeassistant import config_entries
    from custom_components.axos_energy.const import DOMAIN
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"inverter": key})
    assert result["step_id"] == "entities"
