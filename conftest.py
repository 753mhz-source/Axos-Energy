import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations, hass):
    hass.config.language = "sv"          # testerna läser de svenska notiserna; engelska provas för sig
    hass.config.currency = "SEK"         # testernas anläggningar är svenska (avgifterna anges i kronor)
    yield


@pytest.fixture(autouse=True)
async def _select_component_first(hass):
    """3.7: AXOS har egna väljare (dashboardens period och flik), så select-komponenten laddas med AXOS. Den laddas
    här först, så att testernas låtsastjänst select.select_option (för växelriktarens arbetsläge) inte skrivs över."""
    from homeassistant.setup import async_setup_component
    await async_setup_component(hass, "select", {})
    yield


# --- snabbtest och fullt facit --------------------------------------------------------------------------------------
# Snabbtest medan vi sitter och jobbar:  python -m pytest -m "not slow"     (under en minut)
# Fullt facit (allt, två gånger, plus 109 simulerade dygn) körs efter kvällens arbete och före varje offentlig release.
SLOW_MODULES = {"test_brands_stress", "test_unknown_batteries", "test_real_nights", "test_whole_system", "test_odd_inverters"}
SLOW_TESTS = {"test_engine_agrees_with_the_full_house_simulation_on_what_axos_gains_over_self_use"}
# Ett representativt långt test får vara med i snabbtestet: ditt eget batteri med kyla och laddning till 100 %.
KEEP_IN_QUICK = {"test_unknown_battery[som_hemma_kallt_100]", "test_watch_warns_when_the_inverter_never_charges"}


def pytest_collection_modifyitems(config, items):
    for item in items:
        module = item.module.__name__.rsplit(".", 1)[-1]
        if item.name in KEEP_IN_QUICK:
            continue
        if module in SLOW_MODULES or item.originalname in SLOW_TESTS:
            item.add_marker(pytest.mark.slow)


# --- tidsberoende tester -------------------------------------------------------------------------------------------
# Kör sviten som om klockan vore något annat, för att hitta tester som bara fungerar vid vissa klockslag:
#   AXOS_FAKE_NOW=2026-12-21T06:50 python -m pytest -m "not slow"      (kräver: pip install time-machine)
@pytest.fixture(autouse=True)
def _fake_now(request):
    import os
    when = os.environ.get("AXOS_FAKE_NOW")
    if not when or request.node.get_closest_marker("freeze_time"):
        yield
        return
    import time_machine
    from datetime import datetime
    from zoneinfo import ZoneInfo
    with time_machine.travel(datetime.fromisoformat(when).replace(tzinfo=ZoneInfo("Europe/Stockholm")), tick=True):
        yield
