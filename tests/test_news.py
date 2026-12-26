"""Nytt i AXOS: den som uppdaterar får veta om nya inställningar en gång, den som just installerat slipper."""
from homeassistant.core import HomeAssistant

from custom_components.axos_energy.news import async_show_news

async def test_update_without_peak_settings_hears_about_it_once(hass: HomeAssistant):
    shown = await async_show_news(hass, "e1", {"vat_multiplier": 1.25}, fresh_install=False)
    assert shown == ["3.2-effektavgift"]
    assert await async_show_news(hass, "e1", {"vat_multiplier": 1.25}, fresh_install=False) == []   # bara en gång

async def test_fresh_install_and_peak_already_on_show_nothing(hass: HomeAssistant):
    assert await async_show_news(hass, "e2", {"peak_enabled": False}, fresh_install=True) == []
    assert await async_show_news(hass, "e3", {"peak_enabled": True}, fresh_install=False) == []
