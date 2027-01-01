"""Formuläret: välj växelriktare, entiteter, batteri och avgifter."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector as sel

from . import migrate
from .drivers.brands import BRANDS
from .const import CONF_PHASE_CURRENTS, CONF_PHASE_POWERS, CONF_PEAK_GRID_ENTITY

FOXESS_PHASE_POWERS = [f"sensor.foxess_modbus_grid_consumption_{p}" for p in ("r", "s", "t")]


def _guess_phase_powers(hass) -> list[str] | None:
    """Förslag: FoxESS Modbus effekt från nätet per fas, om de finns."""
    found = [e for e in FOXESS_PHASE_POWERS if hass.states.get(e) is not None]
    return found if len(found) == 3 else None
from .const import (CONF_EV_BATTERY_KWH, CONF_EV_SOC_ENTITY, CONF_EV_MAX_KW, CONF_EV_SWITCH_ENTITY, BATTERY_LFP, CONF_BATTERY_TYPE, CONF_BATTERY_POWER_ENTITY, CONF_CHARGED_ENTITY, CONF_DISCHARGED_ENTITY, CONF_TEMP_ENTITY, CONF_API_KEY, CONF_SERIAL, CONF_CAPACITY, CONF_CAPACITY_DETECTED, CONF_ENERGY_TAX, CONF_EV_ENTITY, CONF_EV_PROTECT,
                    CONF_EV_THRESHOLD_KW, CONF_GRID_FEE, CONF_INVERTER, CONF_LOAD_ENTITY,
                    CONF_MAX_POWER, CONF_MAX_POWER_DETECTED, CONF_POWER_CALIBRATE, CONF_PRICE_ENTITY, CONF_QUIET_END, CONF_QUIET_HOURS,
                    CONF_QUIET_START, CONF_SELL_BENEFIT, CONF_SELL_DEDUCTION, CONF_SHADOW,
                    CONF_SOC_ENTITY, CONF_SOC_MAX, CONF_SOC_MIN, CONF_SOLAR_ENTITY,
                    CONF_TRADE_FEE, CONF_VAT, DOMAIN, INVERTER_FOXESS_CLOUD,
                    INVERTER_FOXESS_MODBUS, INVERTER_GENERIC, CONF_GEN_MODE, CONF_GEN_NORMAL, CONF_GEN_CHARGE,
                    CONF_GEN_HOLD, CONF_GEN_FEEDIN, CONF_GEN_POWER, CONF_GEN_MINSOC)
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .alerts import notify_services
from .prices import guess_core_price
from .battery import detect_battery
from .drivers.foxess_cloud import CloudClient, CloudError
from .fees import check_fees
from .validate import check_peak, check_wear, check_ev_soc, check_ev_settings, check_ev_cars, check_generic, check_battery, check_entities, check_grid
from .guess import guess_load, guess_price, guess_soc, guess_solar

FEES_HELP_URL = "https://github.com/753mhz-source/Axos-Energy/blob/main/docs/FAKTURA-PROMPT.md"

URLS = {
    "url_foxess_modbus": "https://github.com/nathanmarlor/foxess_modbus",
    "url_nordpool": "https://www.home-assistant.io/integrations/nordpool",
    "url_nordpool_custom": "https://github.com/custom-components/nordpool",
    "url_forecast_solar": "https://www.home-assistant.io/integrations/forecast_solar/",
    "url_foxess_cloud": "https://www.foxesscloud.com/",
    "url_open_meteo": "https://open-meteo.com/",
    "url_hacs": "https://hacs.xyz/",
    "url_notifications": "https://companion.home-assistant.io/docs/notifications/notifications-basic/",
    "url_companion": "https://companion.home-assistant.io/",
    "url_integrations": "https://www.home-assistant.io/integrations/",
    "url_kia_uvo": "https://github.com/Hyundai-Kia-Connect/kia_uvo",
}


def _ph(**extra: str) -> dict[str, str]:
    """Länkar i guidens texter (Home Assistant vill inte ha adresser direkt i översättningarna)."""
    return {**URLS, "prompt_url": FEES_HELP_URL, **extra}

MONTHS = ["Januari", "Februari", "Mars", "April", "Maj", "Juni", "Juli", "Augusti", "September", "Oktober",
          "November", "December"]


def peak_fields(cur: dict[str, Any], hass) -> dict:
    """Effektavgiften: nätbolagets regler. Standard liknar de vanligaste (snitt av 3 toppar, en per dygn,
    vardagar 07-19, november-mars). Allt går att ändra efter ditt nätbolag."""
    return {
        vol.Required("peak_enabled", default=cur.get("peak_enabled", False)): bool,
        vol.Required("peak_price_kw", default=cur.get("peak_price_kw", 0)): _number(0, _peak_max(hass), 0.01, _per_kw(hass)),
        vol.Required("peak_months", default=[str(m) for m in cur.get("peak_months", ["11", "12", "1", "2", "3"])]):
            sel.SelectSelector(sel.SelectSelectorConfig(
                options=[sel.SelectOptionDict(value=str(i), label=MONTHS[i - 1]) for i in range(1, 13)],
                multiple=True, mode=sel.SelectSelectorMode.DROPDOWN)),
        vol.Required("peak_price_low_kw", default=cur.get("peak_price_low_kw", 0)): _number(0, _peak_max(hass), 0.01, _per_kw(hass)),
        vol.Required("peak_count", default=cur.get("peak_count", 3)): _number(1, 10, 1),
        vol.Required("peak_one_per_day", default=cur.get("peak_one_per_day", True)): bool,
        vol.Required("peak_weekdays_only", default=cur.get("peak_weekdays_only", True)): bool,
        vol.Required("peak_start_h", default=cur.get("peak_start_h", 7)): _number(0, 23, 1, "h"),
        vol.Required("peak_end_h", default=cur.get("peak_end_h", 19)): _number(1, 24, 1, "h"),
        vol.Required("peak_target_kw", default=cur.get("peak_target_kw", 0)): _number(0, 100, 0.1, "kW"),
        vol.Required("peak_night_factor", default=cur.get("peak_night_factor", 1.0)): _number(0, 1, 0.05),
        vol.Required("peak_period_min", default=str(int(float(cur.get("peak_period_min", 60))))): sel.SelectSelector(
            sel.SelectSelectorConfig(options=[sel.SelectOptionDict(value="60", label="Timme"),
                                              sel.SelectOptionDict(value="15", label="Kvart")],
                                     mode=sel.SelectSelectorMode.LIST)),
        vol.Optional(CONF_PEAK_GRID_ENTITY, description={"suggested_value": cur.get(CONF_PEAK_GRID_ENTITY)}):
            sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="power")),
    }


# Effektavgiften i fyra korta sidor i stället för en lång.
PEAK_PAGES: dict[str, tuple[str, ...]] = {
    "peak": ("peak_enabled",),
    "peak_price": ("peak_price_kw", "peak_price_low_kw", "peak_months"),
    "peak_rules": ("peak_count", "peak_one_per_day", "peak_weekdays_only", "peak_start_h", "peak_end_h"),
    "peak_more": ("peak_target_kw", "peak_night_factor", "peak_period_min", CONF_PEAK_GRID_ENTITY),
}
PEAK_DEFAULTS: dict[str, Any] = {
    "peak_enabled": False, "peak_price_kw": 0, "peak_months": ["11", "12", "1", "2", "3"], "peak_price_low_kw": 0,
    "peak_count": 3, "peak_one_per_day": True, "peak_weekdays_only": True, "peak_start_h": 7, "peak_end_h": 19,
    "peak_target_kw": 0, "peak_night_factor": 1.0, "peak_period_min": "60",
}


def peak_page(cur: dict[str, Any], hass, page: str) -> dict:
    keys = PEAK_PAGES[page]
    return {marker: value for marker, value in peak_fields(cur, hass).items() if marker.schema in keys}


def clean_peak(values: dict[str, Any]) -> dict[str, Any]:
    out = dict(values)
    for key in ("peak_count", "peak_start_h", "peak_end_h", "peak_period_min"):
        if key in out:
            out[key] = int(float(out[key]))
    for key in ("peak_price_kw", "peak_price_low_kw", "peak_night_factor", "peak_target_kw"):
        if key in out:
            out[key] = float(out[key])
    if "peak_months" in out:
        out["peak_months"] = sorted({str(int(m)) for m in out["peak_months"]}, key=int)
    return out


SENSOR = sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor"))
FEE_KEYS = ("buy_trade_fee_sek_kwh", "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
            "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh", "degradation_sek_per_kwh", "peak_price_kw")


def _currency(hass) -> str:
    from .locale_info import detect
    return detect(hass).currency


def _per_kw(hass) -> str:
    cur = _currency(hass)
    return "kr/kW" if cur == "SEK" else f"{cur}/kW"


def _peak_max(hass) -> float:
    from .core.money import limit_in
    return round(limit_in(1000.0, _currency(hass)) or 100000.0)


def _wear_check(hass):
    return lambda values: check_wear(values, _currency(hass))


def _default_wear(hass) -> float:
    from .core.money import default_wear
    return default_wear(_currency(hass))


def _fee_check(hass):
    return lambda values: check_fees(values, _currency(hass))


def _money(hass) -> str:
    """Enheten för pris per kWh i Home Assistants valuta ("kr/kWh" i Sverige)."""
    from .locale_info import detect, money_unit
    return money_unit(detect(hass).currency)


# Elpriset kan också komma från en händelseentitet (Octopus Energy: *_current_day_rates).
PRICE = sel.EntitySelector(sel.EntitySelectorConfig(domain=["sensor", "event"]))
AMP_NUMBER = sel.EntitySelector(sel.EntitySelectorConfig(domain=["number", "input_number"]))


def _number(minimum: float, maximum: float, step: float = 0.01, unit: str | None = None):
    config = {"min": minimum, "max": maximum, "step": step, "mode": sel.NumberSelectorMode.BOX}
    if unit:
        config["unit_of_measurement"] = unit
    return sel.NumberSelector(sel.NumberSelectorConfig(**config))


class AxosConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._heos_answered = False

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is None and not self._heos_answered and migrate.heos_entries(self.hass):
            return await self.async_step_import_heos()
        if user_input is not None:
            self._data.update(user_input)
            if user_input.get(CONF_INVERTER) == INVERTER_FOXESS_CLOUD:
                return await self.async_step_cloud()
            if user_input.get(CONF_INVERTER) == INVERTER_GENERIC:
                return await self.async_step_generic()
            return await self.async_step_entities()
        return self.async_show_form(step_id="user", description_placeholders=_ph(), data_schema=vol.Schema({
            vol.Required(CONF_INVERTER, default=INVERTER_FOXESS_MODBUS): sel.SelectSelector(
                sel.SelectSelectorConfig(
                    options=[INVERTER_FOXESS_MODBUS, INVERTER_FOXESS_CLOUD, *BRANDS, INVERTER_GENERIC],
                    translation_key="inverter", mode=sel.SelectSelectorMode.LIST)),
        }))

    async def async_step_import_heos(self, user_input: dict[str, Any] | None = None):
        """HEOS finns redan: flytta inställningar och allt inlärt i stället för att börja om."""
        if user_input is not None:
            self._heos_answered = True
            if user_input.get("flytta", True):
                old = migrate.heos_entries(self.hass)[0]
                return self.async_create_entry(title="AXOS", data={**old.data, migrate.MIGRATED_FROM: old.entry_id},
                                               options=dict(old.options))
            return await self.async_step_user()
        return self.async_show_form(step_id="import_heos", data_schema=vol.Schema({
            vol.Required("flytta", default=True): bool}))

    async def async_step_generic(self, user_input: dict[str, Any] | None = None):
        """Annan växelriktare, steg 1: vilken väljare i Home Assistant är arbetsläget?"""
        errors: dict[str, str] = {}
        if user_input is not None:
            st = self.hass.states.get(user_input[CONF_GEN_MODE])
            if st is None or not (st.attributes.get("options") or []):
                errors["base"] = "generic_no_options"
            else:
                self._data[CONF_GEN_MODE] = user_input[CONF_GEN_MODE]
                return await self.async_step_generic_modes()
        return self.async_show_form(step_id="generic", description_placeholders={**_ph(), **self._step("generic")},
                                    errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_GEN_MODE): sel.EntitySelector(sel.EntitySelectorConfig(domain=["select", "input_select"]))}))

    async def async_step_generic_modes(self, user_input: dict[str, Any] | None = None):
        """Annan växelriktare, steg 2: vilket alternativ betyder vad, och valfria entiteter för effekt och lägsta nivå."""
        errors: dict[str, str] = {}
        st = self.hass.states.get(self._data[CONF_GEN_MODE])
        options = list((st.attributes.get("options") if st else None) or [])
        if user_input is not None:
            error = check_generic(user_input, self.hass)
            if error is None:
                self._data.update({k: v for k, v in user_input.items() if v not in (None, "")})
                return await self.async_step_generic_limits()
            errors["base"] = error
        pick = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.DROPDOWN))
        d = user_input or {}
        return self.async_show_form(step_id="generic_modes", errors=errors,
                                    description_placeholders=self._step("generic_modes"), data_schema=vol.Schema({
            vol.Required(CONF_GEN_NORMAL, default=d.get(CONF_GEN_NORMAL, vol.UNDEFINED)): pick,
            vol.Required(CONF_GEN_CHARGE, default=d.get(CONF_GEN_CHARGE, vol.UNDEFINED)): pick,
            vol.Optional(CONF_GEN_HOLD, description={"suggested_value": d.get(CONF_GEN_HOLD)}): pick,
            vol.Optional(CONF_GEN_FEEDIN, description={"suggested_value": d.get(CONF_GEN_FEEDIN)}): pick,
        }))

    async def async_step_generic_limits(self, user_input: dict[str, Any] | None = None):
        """Annan växelriktare, steg 3: valfria entiteter för laddeffekt och lägsta nivå."""
        errors: dict[str, str] = {}
        if user_input is not None:
            merged = {k: self._data[k] for k in (CONF_GEN_NORMAL, CONF_GEN_CHARGE, CONF_GEN_HOLD, CONF_GEN_FEEDIN)
                      if k in self._data}
            error = check_generic({**merged, **user_input}, self.hass)
            if error is None:
                self._data.update({k: v for k, v in user_input.items() if v not in (None, "")})
                return await self.async_step_entities()
            errors["base"] = error
        d = user_input or {}
        return self.async_show_form(step_id="generic_limits", errors=errors,
                                    description_placeholders=self._step("generic_limits"), data_schema=vol.Schema({
            vol.Optional(CONF_GEN_POWER, description={"suggested_value": d.get(CONF_GEN_POWER)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain=["number", "input_number"])),
            vol.Optional(CONF_GEN_MINSOC, description={"suggested_value": d.get(CONF_GEN_MINSOC)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain=["number", "input_number"])),
        }))

    async def async_step_cloud(self, user_input: dict[str, Any] | None = None):
        """API-nyckel och serienummer för FoxESS Cloud. Provas mot molnet innan de sparas."""
        errors: dict[str, str] = {}
        if user_input is not None:
            key, serial = str(user_input[CONF_API_KEY]).strip(), str(user_input[CONF_SERIAL]).strip()
            try:
                client = CloudClient(async_get_clientsession(self.hass), key, serial)
                await client.call("GET", "/op/v0/device/battery/forceChargeTime/get", params={"sn": serial})
            except CloudError:
                errors["base"] = "cloud_auth"
            else:
                self._data.update({CONF_API_KEY: key, CONF_SERIAL: serial})
                return await self.async_step_entities()
        return self.async_show_form(step_id="cloud", description_placeholders={**_ph(), **self._step("cloud")},
                                    errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_API_KEY): sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.PASSWORD)),
            vol.Required(CONF_SERIAL): sel.TextSelector(),
        }))

    async def async_step_entities(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_entities(user_input)
            if error is None:
                self._data.update(user_input)
                return await self.async_step_battery()
            errors["base"] = error
        candidates = [(s.entity_id, dict(s.attributes)) for s in self.hass.states.async_all("sensor")]
        # Priskällan: den installerade prisintegration som passar hemmets elområde (Nord Pool, Tibber, EPEX Spot,
        # ENTSO-E, Octopus …), annars den gamla gissningen på namn.
        from .locale_info import detect, pick_price_entity
        price = pick_price_entity(self.hass, detect(self.hass)) or guess_price(candidates) or guess_core_price(self.hass)
        soc = guess_soc(candidates)
        load = guess_load(candidates)
        solar = guess_solar(candidates)

        def req(key, guess):
            return vol.Required(key, default=guess) if guess else vol.Required(key)

        return self.async_show_form(step_id="entities", description_placeholders={**_ph(), **self._step("entities")},
                                    errors=errors, data_schema=vol.Schema({
            req(CONF_PRICE_ENTITY, price): PRICE,
            req(CONF_SOC_ENTITY, soc): SENSOR,
            req(CONF_LOAD_ENTITY, load): SENSOR,
            req(CONF_SOLAR_ENTITY, solar): SENSOR,
            vol.Optional(CONF_EV_ENTITY): SENSOR,
        }))

    async def async_step_battery(self, user_input: dict[str, Any] | None = None):
        found = detect_battery([(s.entity_id, dict(s.attributes), s.state) for s in self.hass.states.async_all()])
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_battery(user_input)
            if error is None:
                self._data.update(user_input)
                if found.get("max_power_kw"):
                    self._data[CONF_MAX_POWER_DETECTED] = found["max_power_kw"]
                if found.get("capacity_kwh"):
                    self._data[CONF_CAPACITY_DETECTED] = found["capacity_kwh"]
                return await self.async_step_battery_power()
            errors["base"] = error
        lines = []
        names = (("capacity_kwh", "kapacitet", "kWh"), ("max_power_kw", "max effekt", "kW"),
                 ("soc_min_pct", "lägsta nivå", "%"), ("soc_max_pct", "högsta nivå", "%"))
        for key, label, unit in names:
            if key in found:
                lines.append(f"{label} {found[key]:g} {unit} (hämtat)")
        missing = [label for key, label, _ in names if key not in found]
        text = "Hämtat från din växelriktare: " + ", ".join(lines) + "." if lines else \
            "Inget kunde hämtas från växelriktaren."
        if missing:
            text += " Ange själv: " + ", ".join(missing) + " (står i FoxESS-appen eller på batteriet)."
        self._found = found
        return self.async_show_form(
            step_id="battery", errors=errors, description_placeholders={"detected": text, **self._step("battery")},
            data_schema=vol.Schema({
                vol.Required(CONF_CAPACITY, default=found.get("capacity_kwh", 0)): _number(0, 300, 0.1, "kWh"),
                vol.Required(CONF_SOC_MIN, default=found.get("soc_min_pct", 10)): _number(0, 50, 1, "%"),
                vol.Required(CONF_SOC_MAX, default=found.get("soc_max_pct", 100)): _number(50, 100, 1, "%"),
                vol.Required(CONF_BATTERY_TYPE, default=BATTERY_LFP): sel.SelectSelector(sel.SelectSelectorConfig(
                    options=[BATTERY_LFP, "other_lithium", "unknown"], translation_key="battery_type",
                    mode=sel.SelectSelectorMode.DROPDOWN)),
            }))

    async def async_step_battery_power(self, user_input: dict[str, Any] | None = None):
        """Batteriets effekt: hämtad från växelriktaren om det gick, och om AXOS får lära sig den verkliga."""
        errors: dict[str, str] = {}
        found = getattr(self, "_found", {}) or {}
        if user_input is not None:
            error = check_battery({**self._data, **user_input})
            if error is None:
                self._data.update(user_input)
                return await self.async_step_grid()
            errors["base"] = error
        hint = (f"Växelriktaren säger {found['max_power_kw']:g} kW. Lämna 0 för att använda det."
                if found.get("max_power_kw") else "Ange batteriets största laddeffekt i kW (står i appen eller på batteriet).")
        return self.async_show_form(
            step_id="battery_power", errors=errors, description_placeholders={"hint": hint, **self._step("battery_power")},
            data_schema=vol.Schema({
                vol.Required(CONF_MAX_POWER, default=(user_input or {}).get(CONF_MAX_POWER, 0)): _number(0, 30, 0.1, "kW"),
                vol.Required(CONF_POWER_CALIBRATE, default=(user_input or {}).get(CONF_POWER_CALIBRATE, True)): bool,
            }))

    async def async_step_grid(self, user_input: dict[str, Any] | None = None):
        """Huvudsäkring och faser. AXOS begränsar nätladdningen så att säkringen inte löser ut."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_grid(user_input)
            if error is None:
                self._data.update({"main_fuse_a": float(user_input["main_fuse_a"]),
                                   "grid_phases": float(user_input["grid_phases"])})
                for key in (CONF_PHASE_CURRENTS, CONF_PHASE_POWERS):
                    if user_input.get(key):
                        self._data[key] = list(user_input[key])
                return await self.async_step_peak()
            errors["base"] = error
        d = user_input or {}
        return self.async_show_form(step_id="grid", errors=errors, description_placeholders=self._step("grid"),
                                    data_schema=vol.Schema({
            vol.Required("main_fuse_a", default=d.get("main_fuse_a", 20)): _number(6, 200, 1, "A"),
            vol.Required("grid_phases", default=str(int(float(d.get("grid_phases", 3))))): sel.SelectSelector(sel.SelectSelectorConfig(
                options=["1", "3"], mode=sel.SelectSelectorMode.LIST)),
            vol.Optional(CONF_PHASE_CURRENTS, description={"suggested_value": d.get(CONF_PHASE_CURRENTS)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="current", multiple=True)),
            vol.Optional(CONF_PHASE_POWERS, description={"suggested_value": d.get(CONF_PHASE_POWERS)
                                                         or _guess_phase_powers(self.hass)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)),
        }))

    async def async_step_peak(self, user_input: dict[str, Any] | None = None):
        """Effektavgift, sida 1: har ditt nätbolag en avgift per kW för månadens högsta toppar?"""
        if user_input is not None:
            self._peak = {**PEAK_DEFAULTS, **getattr(self, "_peak", {}), **user_input}
            if not user_input.get("peak_enabled"):
                self._data.update(clean_peak({"peak_enabled": False}))
                return await self.async_step_fees()
            return await self.async_step_peak_price()
        return self._peak_form("peak", {})

    async def async_step_peak_price(self, user_input: dict[str, Any] | None = None):
        """Effektavgift, sida 2: pris per kW och vilka månader."""
        return await self._peak_page("peak_price", user_input, self.async_step_peak_rules)

    async def async_step_peak_rules(self, user_input: dict[str, Any] | None = None):
        """Effektavgift, sida 3: hur topparna räknas."""
        return await self._peak_page("peak_rules", user_input, self.async_step_peak_more)

    async def async_step_peak_more(self, user_input: dict[str, Any] | None = None):
        """Effektavgift, sida 4: egen maxnivå, nattrabatt, mätperiod och mätare. Sist: allt kontrolleras."""
        if user_input is not None:
            merged = {**PEAK_DEFAULTS, **getattr(self, "_peak", {}), **user_input}
            error = check_peak(merged, _currency(self.hass))
            if error is None:
                self._peak = merged
                self._data.update(clean_peak(merged))
                return await self.async_step_fees()
            self._peak = merged
            return self._peak_form("peak_more", {"base": error})
        return self._peak_form("peak_more", {})

    async def _peak_page(self, page: str, user_input, next_step):
        if user_input is not None:
            self._peak = {**PEAK_DEFAULTS, **getattr(self, "_peak", {}), **user_input}
            return await next_step()
        return self._peak_form(page, {})

    def _peak_form(self, page: str, errors: dict[str, str]):
        cur = {**PEAK_DEFAULTS, **getattr(self, "_peak", {})}
        return self.async_show_form(step_id=page, errors=errors, description_placeholders={**_ph(), **self._step(page)},
                                    data_schema=vol.Schema(peak_page(cur, self.hass, page)))

    async def async_step_fees(self, user_input: dict[str, Any] | None = None):
        """Avgifter, sida 1: det du betalar för köpt el."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_fees({**user_input, CONF_SELL_DEDUCTION: 0.0, CONF_SELL_BENEFIT: 0.0},
                               _currency(self.hass))
            if error is None:
                self._data.update(user_input)
                return await self.async_step_fees_sell()
            errors["base"] = error
        d = user_input or self._data
        from .locale_info import defaults, detect, money_unit, tax_hint
        loc = detect(self.hass)
        guess, unit = defaults(loc), money_unit(loc.currency)
        return self.async_show_form(
            step_id="fees", errors=errors,
            description_placeholders={"prompt_url": FEES_HELP_URL, "tax_hint": tax_hint(loc, self.hass.config.language),
                                     **self._step("fees")},
            data_schema=vol.Schema({
                # Momsen och energiskatten föreslås efter landet i Home Assistant (svensk energiskatt bara i Sverige).
                vol.Required(CONF_VAT, default=d.get(CONF_VAT, guess["vat_multiplier"])): _number(1, 2, 0.001),
                vol.Required(CONF_TRADE_FEE, default=d.get(CONF_TRADE_FEE, 0.0)): _number(0, 100, 0.001, unit),
                vol.Required(CONF_GRID_FEE, default=d.get(CONF_GRID_FEE, 0.0)): _number(0, 100, 0.001, unit),
                vol.Required(CONF_ENERGY_TAX, default=d.get(CONF_ENERGY_TAX, guess["energy_tax_inc_vat_sek_kwh"])):
                    _number(0, 100, 0.001, unit),
            }))

    async def async_step_fees_sell(self, user_input: dict[str, Any] | None = None):
        """Avgifter, sida 2: det du får för såld el."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_fees({**self._data, **user_input}, _currency(self.hass))
            if error is None:
                self._data.update(user_input)
                self._data["fee_currency"] = _currency(self.hass)
                # Skuggläge på från start: AXOS planerar men styr inget.
                self._data.update({CONF_SHADOW: True, CONF_EV_PROTECT: True, CONF_EV_THRESHOLD_KW: 1.0})
                return await self.async_step_klart()
            errors["base"] = error
        d = user_input or {}
        from .locale_info import detect, money_unit
        unit = money_unit(detect(self.hass).currency)
        return self.async_show_form(
            step_id="fees_sell", errors=errors,
            description_placeholders={"prompt_url": FEES_HELP_URL, **self._step("fees_sell")},
            data_schema=vol.Schema({
                vol.Required(CONF_SELL_DEDUCTION, default=d.get(CONF_SELL_DEDUCTION, 0.0)): _number(0, 100, 0.001, unit),
                vol.Required(CONF_SELL_BENEFIT, default=d.get(CONF_SELL_BENEFIT, 0.0)): _number(0, 100, 0.001, unit),
            }))

    def _step(self, step: str) -> dict[str, str]:
        """"Steg 4 av 11" högst upp på varje sida, så att man ser hur långt det är kvar."""
        inv = self._data.get(CONF_INVERTER)
        path = ["user"]
        if inv == INVERTER_FOXESS_CLOUD:
            path += ["cloud"]
        elif inv == INVERTER_GENERIC:
            path += ["generic", "generic_modes", "generic_limits"]
        path += ["entities", "battery", "battery_power", "grid", "peak"]
        if getattr(self, "_peak", {}).get("peak_enabled") or step in ("peak_price", "peak_rules", "peak_more"):
            path += ["peak_price", "peak_rules", "peak_more"]
        path += ["fees", "fees_sell", "klart"]
        n = path.index(step) + 1 if step in path else 1
        return {"steg": f"Steg {n} av {len(path)}"}

    async def async_step_klart(self, user_input: dict[str, Any] | None = None):
        """Sista steget: allt som kräver något utanför AXOS, så att ingen behöver läsa README för att hitta det."""
        if user_input is not None:
            return self.async_create_entry(title="AXOS Energy", data=self._data)
        return self.async_show_form(step_id="klart", description_placeholders={**_ph(), **self._step("klart")},
                                    data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return AxosOptionsFlow()


EV_INFO = '• Ett sammanhängande block: AXOS väljer det billigaste sammanhängande laddblocket som hinner bli klart. Laddboxen pausas högst en gång före starten och slås aldrig av under laddningen. Bra för bilar som inte tycker om att laddningen slås av och på flera gånger per natt. Kan kosta lite mer än att välja de billigaste enstaka kvartarna.\n• Maxpris, tidsfönster och helg: personliga önskemål för billaddningen. Priset är hela elpriset du betalar (som i planen). Önskemålen är mjuka: behövs de förbjudna timmarna för att bilen ska hinna bli klar används de ändå, och AXOS säger det. Bilens miniminivå går alltid före. Klar-tid på helger gäller när klar-tiden faller på en lördag eller söndag. Extra marginal gör att AXOS siktar på att vara klar så många minuter före klar-tiden.\n• Husbatteriet laddar inte bilen: planen låter aldrig batteriet täcka bilen, bara husets egen last. Låt "Skydda batteriet när bilen laddas" vara på (standard) så fryser AXOS batteriet även när bilen laddar utanför planen. Det kräver att laddboxens effekt syns i Home Assistant (effektsensorn).\n• Flera bilar: bil 1 använder fälten för batteri, laddeffekt och nivå. Fyll i bil 2-4 om flera bilar delar laddboxen. Då dyker reglaget Vilken bil laddas upp på AXOS-enheten, och AXOS räknar med den valda bilens batteri och laddeffekt. Mål, klar-tid och miniminivå är gemensamma. AXOS styr en laddbox och en bil åt gången, och du väljer själv bil när du kopplar in den.\n• Bara solöverskott: AXOS försöker ladda bilen bara när solen väntas ge minst så här mycket över efter husets last (enligt prognosen, inte mätt i realtid). Behövs annan tid för att bilen ska bli klar laddar AXOS ändå.\n• Stoppa vid målet: AXOS pausar laddningen när bilens nivå nått målet, men först när den sett bilens nivå ändras under laddningen, så att den vet att sensorn lever. Kräver laddboxens effektsensor och bilens nivå. Utan det laddar bilen som vanligt tills den är full.\n• Extra laddning när elen är billig: bara tillsammans med Stoppa vid målet. När hela elpriset är under gränsen (0 betyder bara gratis eller negativ el) laddar AXOS vidare upp till extra-nivån, och pausar igen när priset stiger.'


def _car_fields(cur: dict[str, Any], n: int) -> dict:
    return {
        vol.Optional(f"ev{n}_name", description={"suggested_value": cur.get(f"ev{n}_name")}): str,
        vol.Required(f"ev{n}_battery_kwh", default=cur.get(f"ev{n}_battery_kwh", 0)): _number(0, 250, 0.5, "kWh"),
        vol.Required(f"ev{n}_max_kw", default=cur.get(f"ev{n}_max_kw", 0)): _number(0, 50, 0.1, "kW"),
        vol.Optional(f"ev{n}_soc_entity", description={"suggested_value": cur.get(f"ev{n}_soc_entity")}): SENSOR,
    }


OPTION_MENU = ["fees", "sell", "battery", "inverter", "fuse", "peak", "solar", "ev", "ev_car", "ev_rules", "ev_window",
               "ev_extra", "ev_current", "ev_cars", "compare", "notify", "save"]


class AxosOptionsFlow(OptionsFlow):
    """Konfigurera: en meny med korta avdelningar (högst 5 frågor per sida). Ändringarna samlas och sparas med
    "Spara och stäng", så att man kan gå igenom flera avdelningar och se över dem innan något ändras."""

    def __init__(self) -> None:
        self._changes: dict[str, Any] = {}

    def _cur(self) -> dict[str, Any]:
        return {**self.config_entry.data, **self.config_entry.options, **self._changes}

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        brand = self._cur().get(CONF_INVERTER) in BRANDS
        menu = [m for m in OPTION_MENU if m != "inverter" or brand]     # bara märken som hittas via enheter
        return self.async_show_menu(step_id="init", menu_options=menu,
                                    description_placeholders={**_ph(), "changed": self._changed_text()})

    def _changed_text(self) -> str:
        if not self._changes:
            return "Inget ändrat än."
        return f"{len(self._changes)} värden ändrade, inte sparade än. Tryck Spara och stäng när du är klar."

    async def async_step_save(self, user_input: dict[str, Any] | None = None):
        data = {**self.config_entry.options, **self._changes}
        return self.async_create_entry(data=clean_peak({k: v for k, v in data.items() if v is not None}))

    async def _section(self, step: str, user_input, fields: dict, checks=(), next_step=None, placeholders=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            values = dict(user_input)
            if "grid_phases" in values:
                values["grid_phases"] = float(values["grid_phases"])
            if "main_fuse_a" in values:
                values["main_fuse_a"] = float(values["main_fuse_a"])
            merged = {**self._cur(), **values}
            error = next((e for e in (check(merged) for check in checks) if e), None)
            if error is None:
                # Tomma valfria fält betyder "ingen": ta bort dem i stället för att spara ett gammalt värde.
                for marker in fields:
                    key = str(marker)
                    if isinstance(marker, vol.Optional) and key not in values:
                        values[key] = None
                if step in ("fees", "sell", "peak") or any(k in values for k in FEE_KEYS):
                    # Beloppen gäller den valuta Home Assistant har när de sparas (se coordinator._planner_cfg).
                    # Har valutan bytts räknas ett belopp som bekräftat först när det sparats i den nya valutan.
                    # Alla sparade belopp måste vara bekräftade innan avgifterna byter valuta: ett belopp som
                    # ingen rört (t.ex. skatten 0,45 kr) får aldrig tyst bli 0,45 euro. Effektavgiftens belopp
                    # räknas bara när effektavgiften är på (ett gammalt belopp i en avstängd effektavgift används
                    # inte och får inte låsa bytet). Samma regel finns på effektavgiftens prissida.
                    money = ("buy_trade_fee_sek_kwh", "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
                             "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh", "degradation_sek_per_kwh",
                             "peak_price_kw", "peak_price_low_kw")
                    cur_now = _currency(self.hass)
                    old = self._cur()
                    old_cur = old.get("fee_currency") or "SEK"
                    if old_cur == cur_now:
                        values["fee_currency"] = cur_now
                    else:
                        pend = old.get("fee_pending") if isinstance(old.get("fee_pending"), dict) else {}
                        done = set(pend.get("keys") or []) if pend.get("currency") == cur_now else set()
                        done |= {k for k in money if k in values}
                        peak_on = bool({**old, **values}.get("peak_enabled"))
                        stored = {k for k in money if old.get(k) not in (None, 0, 0.0)
                                  and (peak_on or k not in ("peak_price_kw", "peak_price_low_kw"))}
                        if stored <= done:
                            values["fee_currency"], values["fee_pending"] = cur_now, None
                            # Ett gammalt belopp i en avstängd effektavgift som inte bekräftats tas bort, så att det
                            # aldrig tyst gäller i den nya valutan om effektavgiften slås på senare.
                            for k in ("peak_price_kw", "peak_price_low_kw"):
                                if k not in done and old.get(k) not in (None, 0, 0.0) and k not in values:
                                    values[k] = 0.0
                        else:
                            values["fee_pending"] = {"currency": cur_now, "keys": sorted(done)}
                self._changes.update(values)
                return await (next_step() if next_step else self.async_step_init())
            errors["base"] = error
        return self.async_show_form(step_id=step, errors=errors, data_schema=vol.Schema(fields),
                                    description_placeholders={**_ph(), **(placeholders or {})})

    # --- avgifter ---
    async def async_step_fees(self, user_input=None):
        cur = self._cur()
        from .locale_info import defaults, detect, tax_hint
        loc = detect(self.hass)
        guess = defaults(loc)
        return await self._section("fees", user_input, {
            vol.Required(CONF_VAT, default=cur.get(CONF_VAT, guess["vat_multiplier"])): _number(1, 2, 0.01),
            vol.Required(CONF_TRADE_FEE, default=cur.get(CONF_TRADE_FEE, 0.0)): _number(0, 100, 0.001, _money(self.hass)),
            vol.Required(CONF_GRID_FEE, default=cur.get(CONF_GRID_FEE, 0.0)): _number(0, 100, 0.001, _money(self.hass)),
            vol.Required(CONF_ENERGY_TAX, default=cur.get(CONF_ENERGY_TAX, guess["energy_tax_inc_vat_sek_kwh"])):
                _number(0, 100, 0.001, _money(self.hass)),
        }, checks=(_fee_check(self.hass),),
            placeholders={"tax_hint": tax_hint(loc, getattr(self.hass.config, "language", "sv"))})

    async def async_step_sell(self, user_input=None):
        cur = self._cur()
        return await self._section("sell", user_input, {
            vol.Required(CONF_SELL_DEDUCTION, default=cur.get(CONF_SELL_DEDUCTION, 0.0)): _number(0, 100, 0.001, _money(self.hass)),
            vol.Required(CONF_SELL_BENEFIT, default=cur.get(CONF_SELL_BENEFIT, 0.0)): _number(0, 100, 0.001, _money(self.hass)),
            vol.Required("degradation_sek_per_kwh", default=cur.get("degradation_sek_per_kwh",
                                                                    _default_wear(self.hass))):
                _number(0, max(2.0, round(_default_wear(self.hass) * 8, 2)), 0.01, _money(self.hass)),
        }, checks=(_fee_check(self.hass),
                   lambda values, h=self.hass: check_wear(values, getattr(h.config, "currency", None))))

    # --- batteri och säkring ---
    async def async_step_battery(self, user_input=None):
        cur = self._cur()
        fields = {vol.Required(CONF_CAPACITY, default=cur.get(CONF_CAPACITY, 0)): _number(0, 300, 0.1, "kWh")}
        fields.update({vol.Optional(key, description={"suggested_value": cur.get(key)}): SENSOR
                       for key in (CONF_BATTERY_POWER_ENTITY, CONF_CHARGED_ENTITY, CONF_DISCHARGED_ENTITY, CONF_TEMP_ENTITY)})
        return await self._section("battery", user_input, fields, placeholders={"found": self._found_sensors(cur)})

    def _found_sensors(self, cur: dict[str, Any]) -> str:
        """Det AXOS använder just nu för varje valfritt batterifält, så att man ser vad ett tomt fält betyder."""
        from .model_runtime import find_battery_power, find_energy_counters, find_temperature
        charged, discharged = find_energy_counters(self.hass)
        rows = (("Effekt", cur.get(CONF_BATTERY_POWER_ENTITY), find_battery_power(self.hass)),
                ("Totalt laddat", cur.get(CONF_CHARGED_ENTITY), charged),
                ("Totalt urladdat", cur.get(CONF_DISCHARGED_ENTITY), discharged),
                ("Temperatur", cur.get(CONF_TEMP_ENTITY), "hittad" if find_temperature(self.hass) is not None else None))
        out = []
        for label, manual, auto in rows:
            if manual:
                out.append(f"• {label}: {manual} (vald av dig)")
            elif auto:
                out.append(f"• {label}: {auto} (hittad av AXOS)")
            else:
                out.append(f"• {label}: ingen hittad. Välj en sensor om du har en.")
        return "\n".join(out)

    async def async_step_fuse(self, user_input=None):
        cur = self._cur()
        return await self._section("fuse", user_input, {
            vol.Required("main_fuse_a", default=cur.get("main_fuse_a", 20)): _number(6, 200, 1, "A"),
            vol.Required("grid_phases", default=str(int(float(cur.get("grid_phases", 3))))): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["1", "3"], mode=sel.SelectSelectorMode.LIST)),
            vol.Optional(CONF_PHASE_CURRENTS, description={"suggested_value": cur.get(CONF_PHASE_CURRENTS)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="current", multiple=True)),
            vol.Optional(CONF_PHASE_POWERS, description={"suggested_value": cur.get(CONF_PHASE_POWERS)
                                                         or _guess_phase_powers(self.hass)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)),
        }, checks=(check_grid,))

    # --- effektavgift, fyra sidor ---
    async def async_step_peak(self, user_input=None):
        if user_input is not None:
            self._changes.update(user_input)
            if not user_input.get("peak_enabled"):
                return await self.async_step_init()
            return await self.async_step_peak_price()
        return self._peak_form("peak", {})

    async def async_step_peak_price(self, user_input=None):
        if user_input is not None:
            values = dict(user_input)
            # Effektavgiftens pris är också ett belopp i valutan: samma regel som på avgiftssidorna (_section).
            money = ("buy_trade_fee_sek_kwh", "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
                     "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh", "degradation_sek_per_kwh",
                     "peak_price_kw", "peak_price_low_kw")
            try:
                cur_now = _currency(self.hass)
            except NameError:                       # fristående körning (testverktyg): Home Assistants valuta
                cur_now = str(getattr(getattr(self.hass, "config", None), "currency", "") or "SEK").upper()
            old = self._cur()
            if (old.get("fee_currency") or "SEK") == cur_now:
                values["fee_currency"] = cur_now
            else:
                pend = old.get("fee_pending") if isinstance(old.get("fee_pending"), dict) else {}
                done = set(pend.get("keys") or []) if pend.get("currency") == cur_now else set()
                done |= {k for k in money if k in values}
                peak_on = bool({**old, **values}.get("peak_enabled"))
                stored = {k for k in money if old.get(k) not in (None, 0, 0.0)
                          and (peak_on or k not in ("peak_price_kw", "peak_price_low_kw"))}
                if stored <= done:
                    values["fee_currency"], values["fee_pending"] = cur_now, None
                    for k in ("peak_price_kw", "peak_price_low_kw"):
                        if k not in done and old.get(k) not in (None, 0, 0.0) and k not in values:
                            values[k] = 0.0
                else:
                    values["fee_pending"] = {"currency": cur_now, "keys": sorted(done)}
            self._changes.update(values)
            return await self.async_step_peak_rules()
        return self._peak_form("peak_price", {})

    async def async_step_peak_rules(self, user_input=None):
        if user_input is not None:
            self._changes.update(user_input)
            return await self.async_step_peak_more()
        return self._peak_form("peak_rules", {})

    async def async_step_peak_more(self, user_input=None):
        if user_input is not None:
            values = dict(user_input)
            if CONF_PEAK_GRID_ENTITY not in values:
                values[CONF_PEAK_GRID_ENTITY] = None
            merged = {**PEAK_DEFAULTS, **self._cur(), **values}
            error = check_peak(merged, _currency(self.hass))
            self._changes.update(values)
            if error is None:
                return await self.async_step_init()
            return self._peak_form("peak_more", {"base": error})
        return self._peak_form("peak_more", {})

    def _peak_form(self, page: str, errors: dict[str, str]):
        cur = {**PEAK_DEFAULTS, **self._cur()}
        return self.async_show_form(step_id=page, errors=errors, description_placeholders=_ph(),
                                    data_schema=vol.Schema(peak_page(cur, self.hass, page)))

    # --- sol ---
    def _solar_found(self) -> str:
        """Vad AXOS läser ur Forecast.Solar, så att man ser att panelvärdena inte behöver skrivas in igen."""
        from .solar import panel_setup
        planes, inverter = panel_setup(self.hass, {})
        if not planes:
            return ("AXOS hittar ingen Forecast.Solar med panelvärden. Använd Open-Meteo och fyll i panelernas effekt i kWp, "
                    "så frågar nästa sida efter lutning och riktning.")
        rows = [f"• {p.kwp:g} kWp, lutning {p.tilt:g}°, riktning {p.azimuth:g}°" for p in planes]
        extra = f" Växelriktarens gräns: {inverter:g} kW." if inverter else ""
        return ("AXOS läser panelerna ur Forecast.Solar:\n" + "\n".join(rows) + extra +
                "\n\nLåt kWp stå på 0 så används de värdena, även av Open-Meteo. Fyll bara i kWp om du vill ange panelerna själv.")

    async def async_step_solar(self, user_input=None):
        cur = self._cur()
        return await self._section("solar", user_input, {
            vol.Required("solar_source", default=cur.get("solar_source", "forecast_solar")): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["forecast_solar", "open_meteo", "average"],
                                         translation_key="solar_source", mode=sel.SelectSelectorMode.DROPDOWN)),
            vol.Required("solar_kwp", default=cur.get("solar_kwp", 0)): _number(0, 500, 0.1, "kWp"),
            vol.Required("solar_inverter_kw", default=cur.get("solar_inverter_kw", 0)): _number(0, 500, 0.1, "kW"),
        }, next_step=self.async_step_solar_panels, placeholders={"found": self._solar_found()})

    async def async_step_solar_panels(self, user_input=None):
        """Bara det som faktiskt används: lutning och riktning om panelerna anges själv (kWp över 0), och förlusterna
        om Open-Meteo används. Annars hoppas sidan över."""
        cur = self._cur()
        own = float(cur.get("solar_kwp") or 0) > 0
        meteo = cur.get("solar_source", "forecast_solar") in ("open_meteo", "average")
        fields: dict = {}
        if own:
            fields[vol.Required("solar_tilt", default=cur.get("solar_tilt", 30))] = _number(0, 90, 1, "°")
            fields[vol.Required("solar_azimuth", default=cur.get("solar_azimuth", 180))] = _number(0, 360, 1, "°")
        if own or meteo:
            fields[vol.Required("solar_losses_pct", default=cur.get("solar_losses_pct", 14))] = _number(0, 60, 1, "%")
        if not fields:
            return await self.async_step_init()        # Forecast.Solar sköter allt: inget att fråga om
        return await self._section("solar_panels", user_input, fields)

    # --- billaddning ---
    def _ev_checks(self):
        return (lambda m: check_ev_soc(m, self.hass), check_ev_settings, check_ev_cars)

    async def async_step_ev(self, user_input=None):
        cur = self._cur()
        return await self._section("ev", user_input, {
            vol.Required(CONF_EV_PROTECT, default=cur.get(CONF_EV_PROTECT, True)): bool,
            vol.Required(CONF_EV_THRESHOLD_KW, default=cur.get(CONF_EV_THRESHOLD_KW, 1.0)): _number(0.5, 20, 0.1, "kW"),
            vol.Optional(CONF_EV_SWITCH_ENTITY, description={"suggested_value": cur.get(CONF_EV_SWITCH_ENTITY)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain=["switch", "input_boolean"])),
            vol.Required("ev_info_hidden", default=cur.get("ev_info_hidden", False)): bool,
        }, checks=self._ev_checks(), placeholders={"ev_info": "" if cur.get("ev_info_hidden") else EV_INFO})

    async def async_step_ev_car(self, user_input=None):
        cur = self._cur()
        return await self._section("ev_car", user_input, {
            vol.Optional("ev_name", description={"suggested_value": cur.get("ev_name")}): str,
            vol.Optional(CONF_EV_SOC_ENTITY, description={"suggested_value": cur.get(CONF_EV_SOC_ENTITY)}): SENSOR,
            vol.Required(CONF_EV_BATTERY_KWH, default=cur.get(CONF_EV_BATTERY_KWH, 0)): _number(0, 250, 0.5, "kWh"),
            vol.Required(CONF_EV_MAX_KW, default=cur.get(CONF_EV_MAX_KW, 0)): _number(0, 50, 0.1, "kW"),
        }, checks=self._ev_checks())

    async def async_step_ev_rules(self, user_input=None):
        cur = self._cur()
        return await self._section("ev_rules", user_input, {
            vol.Required("ev_one_block", default=cur.get("ev_one_block", False)): bool,
            vol.Required("ev_max_price", default=cur.get("ev_max_price", 0)): _number(0, 20, 0.05, _money(self.hass)),
            vol.Required("ev_margin_min", default=cur.get("ev_margin_min", 30)): _number(0, 360, 5, "min"),
            vol.Required("ev_stop_at_target", default=cur.get("ev_stop_at_target", False)): bool,
        }, checks=self._ev_checks())

    async def async_step_ev_window(self, user_input=None):
        cur = self._cur()
        return await self._section("ev_window", user_input, {
            vol.Required("ev_window_on", default=cur.get("ev_window_on", False)): bool,
            vol.Required("ev_window_start", default=cur.get("ev_window_start", "22:00:00")): sel.TimeSelector(),
            vol.Required("ev_window_end", default=cur.get("ev_window_end", "06:00:00")): sel.TimeSelector(),
            vol.Required("ev_weekend_on", default=cur.get("ev_weekend_on", False)): bool,
            vol.Required("ev_ready_weekend", default=cur.get("ev_ready_weekend", "09:00:00")): sel.TimeSelector(),
        }, checks=self._ev_checks())

    async def async_step_ev_extra(self, user_input=None):
        cur = self._cur()
        return await self._section("ev_extra", user_input, {
            vol.Required("ev_solar_only", default=cur.get("ev_solar_only", False)): bool,
            vol.Required("ev_solar_min_kw", default=cur.get("ev_solar_min_kw", 1.4)): _number(0.5, 20, 0.1, "kW"),
            vol.Required("ev_bonus_on", default=cur.get("ev_bonus_on", False)): bool,
            vol.Required("ev_bonus_price", default=cur.get("ev_bonus_price", 0)): _number(-5, 20, 0.05, _money(self.hass)),
            vol.Required("ev_bonus_target_pct", default=cur.get("ev_bonus_target_pct", 100)): _number(50, 100, 1, "%"),
        }, checks=self._ev_checks())

    async def async_step_inverter(self, user_input=None):
        cur = self._cur()
        cls = BRANDS.get(cur.get(CONF_INVERTER))
        integration = (cls.PLATFORMS or (cls.integration,))[0] if cls else None
        cfg = sel.DeviceSelectorConfig(integration=integration) if integration else sel.DeviceSelectorConfig()
        return await self._section("inverter", user_input, {
            vol.Optional("brand_device", description={"suggested_value": cur.get("brand_device")}): sel.DeviceSelector(cfg),
        })

    async def async_step_ev_current(self, user_input=None):
        cur = self._cur()
        return await self._section("ev_current", user_input, {
            vol.Required("ev_current_on", default=cur.get("ev_current_on", False)): bool,
            vol.Optional("ev_current_entity", description={"suggested_value": cur.get("ev_current_entity")}): AMP_NUMBER,
            vol.Required("ev_max_amps", default=cur.get("ev_max_amps", 16)): _number(6, 63, 1, "A"),
            vol.Required("ev_min_amps", default=cur.get("ev_min_amps", 6)): _number(6, 32, 1, "A"),
            vol.Required("ev_phases", default=str(cur.get("ev_phases", "3"))): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["1", "3"], mode=sel.SelectSelectorMode.LIST)),
        })

    async def async_step_ev_cars(self, user_input=None):
        return await self._section("ev_cars", user_input, _car_fields(self._cur(), 2), checks=self._ev_checks(),
                                   next_step=self.async_step_ev_car3)

    async def async_step_ev_car3(self, user_input=None):
        return await self._section("ev_car3", user_input, _car_fields(self._cur(), 3), checks=self._ev_checks(),
                                   next_step=self.async_step_ev_car4)

    async def async_step_ev_car4(self, user_input=None):
        return await self._section("ev_car4", user_input, _car_fields(self._cur(), 4), checks=self._ev_checks())

    # --- jämförelse och notiser ---
    async def async_step_compare(self, user_input=None):
        cur = self._cur()
        return await self._section("compare", user_input, {
            vol.Optional("compare_other_entity", description={"suggested_value": cur.get("compare_other_entity")}): SENSOR,
            vol.Optional("compare_other_name", description={"suggested_value": cur.get("compare_other_name", "EMHASS")}): str,
            vol.Required("compare_other_positive_discharge", default=cur.get("compare_other_positive_discharge", True)): bool,
            vol.Optional("compare_actual_name", description={"suggested_value": cur.get("compare_actual_name")}): str,
        })

    async def async_step_notify(self, user_input=None):
        cur = self._cur()
        return await self._section("notify", user_input, {
            vol.Optional("notify_service", description={"suggested_value": cur.get("notify_service")}):
                sel.SelectSelector(sel.SelectSelectorConfig(
                    options=[f"notify.{n}" for n in notify_services(self.hass)] or ["notify.notify"],
                    mode=sel.SelectSelectorMode.DROPDOWN, custom_value=True)),
            vol.Required(CONF_QUIET_HOURS, default=cur.get(CONF_QUIET_HOURS, False)): bool,
            vol.Required(CONF_QUIET_START, default=cur.get(CONF_QUIET_START, 22)): _number(0, 23, 1, "h"),
            vol.Required(CONF_QUIET_END, default=cur.get(CONF_QUIET_END, 6)): _number(0, 23, 1, "h"),
            vol.Required("dashboard_panel", default=cur.get("dashboard_panel", True)): bool,
        })
