"""3.6.0: kontroll efter installationen."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.axos_energy.core.install_check import InstallCheck

T0 = datetime(2027, 1, 4, 12, 0, tzinfo=ZoneInfo("Europe/Stockholm"))


def day(**kw):
    c = InstallCheck()
    for m in range(24 * 60 + 1):
        now = T0 + timedelta(minutes=m)
        night = 0 <= now.hour < 4
        c.feed(now, soc=kw.get("soc", lambda m: 30 + (m % 600) / 20)(m), load_kw=kw.get("load", 1.2),
               solar_kw=kw.get("night_solar", 0.0) if night else kw.get("solar", 2.0), price_ok=kw.get("price", True))
    return c


def test_a_good_installation_says_everything_looks_right():
    c = day()
    assert c.due(T0 + timedelta(hours=24))
    ok, warn = c.findings()
    assert not warn and len(ok) == 4 and "allt ser rätt ut" in c.message()


def test_stuck_soc_wrong_load_unit_and_solar_at_night_are_pointed_out():
    c = day(soc=lambda m: 55.0, load=1200.0, night_solar=0.9)
    _, warn = c.findings()
    text = " ".join(warn)
    assert "stått på 55" in text and "W" in text and "mitt i natten" in text


def test_missing_price_and_zero_load_are_pointed_out():
    _, warn = day(load=0.0, price=False).findings()
    assert any("nästan alltid 0" in w for w in warn) and any("Elpriset saknades" in w for w in warn)


def test_not_judged_before_a_full_day_and_only_once():
    c = InstallCheck()
    c.feed(T0, soc=50, load_kw=1, solar_kw=0, price_ok=True)
    assert not c.due(T0 + timedelta(hours=23))
    c.done = True
    assert not c.due(T0 + timedelta(days=3))
    assert InstallCheck.from_dict(c.to_dict()).done


def test_english_message_and_no_solar_claim_without_a_solar_sensor():
    c = InstallCheck()
    for m in range(24 * 60 + 1):
        c.feed(T0 + timedelta(minutes=m), soc=40 + (m % 300) / 10, load_kw=1.0, solar_kw=None, price_ok=True)
    ok, warn = c.findings(en=True)
    assert not warn and not any("Solar" in o for o in ok)
    assert "everything looks right" in c.message(en=True)


async def test_notifications_follow_the_home_assistant_language(hass):
    from unittest.mock import MagicMock
    from custom_components.axos_energy.coordinator import AxosCoordinator
    fake = MagicMock(); fake.hass = hass
    hass.config.language = "en"
    assert AxosCoordinator.english.fget(fake) is True
    hass.config.language = "sv"
    assert AxosCoordinator.english.fget(fake) is False
