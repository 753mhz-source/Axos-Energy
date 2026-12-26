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
    return {**URLS, **extra}

MONTHS = ["Januari", "Februari", "Mars", "April", "Maj", "Juni", "Juli", "Augusti", "September", "Oktober",
          "November", "December"]


def peak_fields(cur: dict[str, Any], hass) -> dict:
    """Effektavgiften: nätbolagets regler. Standard liknar de vanligaste (snitt av 3 toppar, en per dygn,
    vardagar 07-19, november-mars). Allt går att ändra efter ditt nätbolag."""
    return {
        vol.Required("peak_enabled", default=cur.get("peak_enabled", False)): bool,
        vol.Required("peak_price_kw", default=cur.get("peak_price_kw", 0)): _number(0, 1000, 0.01, "kr/kW"),
        vol.Required("peak_months", default=[str(m) for m in cur.get("peak_months", ["11", "12", "1", "2", "3"])]):
            sel.SelectSelector(sel.SelectSelectorConfig(
                options=[sel.SelectOptionDict(value=str(i), label=MONTHS[i - 1]) for i in range(1, 13)],
                multiple=True, mode=sel.SelectSelectorMode.DROPDOWN)),
        vol.Required("peak_price_low_kw", default=cur.get("peak_price_low_kw", 0)): _number(0, 1000, 0.01, "kr/kW"),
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
        return self.async_show_form(step_id="generic", description_placeholders=_ph(), errors=errors, data_schema=vol.Schema({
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
                return await self.async_step_entities()
            errors["base"] = error
        pick = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.DROPDOWN))
        d = user_input or {}
        return self.async_show_form(step_id="generic_modes", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_GEN_NORMAL, default=d.get(CONF_GEN_NORMAL, vol.UNDEFINED)): pick,
            vol.Required(CONF_GEN_CHARGE, default=d.get(CONF_GEN_CHARGE, vol.UNDEFINED)): pick,
            vol.Optional(CONF_GEN_HOLD, description={"suggested_value": d.get(CONF_GEN_HOLD)}): pick,
            vol.Optional(CONF_GEN_FEEDIN, description={"suggested_value": d.get(CONF_GEN_FEEDIN)}): pick,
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
        return self.async_show_form(step_id="cloud", description_placeholders=_ph(), errors=errors, data_schema=vol.Schema({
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
        price = guess_price(candidates) or guess_core_price(self.hass)
        soc = guess_soc(candidates)
        load = guess_load(candidates)
        solar = guess_solar(candidates)

        def req(key, guess):
            return vol.Required(key, default=guess) if guess else vol.Required(key)

        return self.async_show_form(step_id="entities", description_placeholders=_ph(), errors=errors, data_schema=vol.Schema({
            req(CONF_PRICE_ENTITY, price): SENSOR,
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
                return await self.async_step_grid()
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
        text = "Rulla ner i formuläret: sist finns ett fält till, Batterityp (förvalt LFP), som kan döljas bakom knappen. " + text
        return self.async_show_form(
            step_id="battery", errors=errors, description_placeholders={"detected": text},
            data_schema=vol.Schema({
                vol.Required(CONF_CAPACITY, default=found.get("capacity_kwh", 0)): _number(0, 300, 0.1, "kWh"),
                vol.Required(CONF_SOC_MIN, default=found.get("soc_min_pct", 10)): _number(0, 50, 1, "%"),
                vol.Required(CONF_SOC_MAX, default=found.get("soc_max_pct", 100)): _number(50, 100, 1, "%"),
                vol.Required(CONF_MAX_POWER, default=0): _number(0, 30, 0.1, "kW"),
                vol.Required(CONF_POWER_CALIBRATE, default=True): bool,
                vol.Required(CONF_BATTERY_TYPE, default=BATTERY_LFP): sel.SelectSelector(sel.SelectSelectorConfig(
                    options=[BATTERY_LFP, "other_lithium", "unknown"], translation_key="battery_type",
                    mode=sel.SelectSelectorMode.DROPDOWN)),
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
        return self.async_show_form(step_id="grid", errors=errors, data_schema=vol.Schema({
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
        """Effektavgift: har ditt nätbolag en avgift per kW för månadens högsta toppar? Då kapar AXOS topparna."""
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_peak(user_input)
            if error is None:
                self._data.update(clean_peak(user_input))
                return await self.async_step_fees()
            errors["base"] = error
        return self.async_show_form(step_id="peak", errors=errors, description_placeholders=_ph(),
                                    data_schema=vol.Schema(peak_fields(user_input or {}, self.hass)))

    async def async_step_fees(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            error = check_fees(user_input)
            if error is None:
                self._data.update(user_input)
                # Skuggläge på från start: AXOS planerar men styr inget.
                self._data.update({CONF_SHADOW: True, CONF_EV_PROTECT: True, CONF_EV_THRESHOLD_KW: 1.0})
                return await self.async_step_klart()
            errors["base"] = error
        d = user_input or {}
        return self.async_show_form(
            step_id="fees", errors=errors,
            description_placeholders={"prompt_url": FEES_HELP_URL},
            data_schema=vol.Schema({
                vol.Required(CONF_VAT, default=d.get(CONF_VAT, 1.25)): _number(1, 2, 0.01),
                vol.Required(CONF_TRADE_FEE, default=d.get(CONF_TRADE_FEE, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
                vol.Required(CONF_GRID_FEE, default=d.get(CONF_GRID_FEE, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
                vol.Required(CONF_ENERGY_TAX, default=d.get(CONF_ENERGY_TAX, 0.45)): _number(0, 100, 0.001, "kr/kWh"),
                vol.Required(CONF_SELL_DEDUCTION, default=d.get(CONF_SELL_DEDUCTION, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
                vol.Required(CONF_SELL_BENEFIT, default=d.get(CONF_SELL_BENEFIT, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
            }))

    async def async_step_klart(self, user_input: dict[str, Any] | None = None):
        """Sista steget: allt som kräver något utanför AXOS, så att ingen behöver läsa README för att hitta det."""
        if user_input is not None:
            return self.async_create_entry(title="AXOS Energy", data=self._data)
        return self.async_show_form(step_id="klart", description_placeholders=_ph(), data_schema=vol.Schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return AxosOptionsFlow()


def _extra_cars(cur: dict[str, Any]) -> dict:
    """Bil 2-4 (t.ex. partnerns bil): eget namn, batteri, laddeffekt och nivåsensor. Lämna tomt om du bara har en bil."""
    fields: dict = {}
    for n in (2, 3, 4):
        fields[vol.Optional(f"ev{n}_name", description={"suggested_value": cur.get(f"ev{n}_name")})] = str
        fields[vol.Required(f"ev{n}_battery_kwh", default=cur.get(f"ev{n}_battery_kwh", 0))] = _number(0, 250, 0.5, "kWh")
        fields[vol.Required(f"ev{n}_max_kw", default=cur.get(f"ev{n}_max_kw", 0))] = _number(0, 50, 0.1, "kW")
        fields[vol.Optional(f"ev{n}_soc_entity", description={"suggested_value": cur.get(f"ev{n}_soc_entity")})] = SENSOR
    return fields


EV_INFO = '• Ett sammanhängande block: AXOS väljer det billigaste sammanhängande laddblocket som hinner bli klart. Laddboxen pausas högst en gång före starten och slås aldrig av under laddningen. Bra för bilar som inte tycker om att laddningen slås av och på flera gånger per natt. Kan kosta lite mer än att välja de billigaste enstaka kvartarna.\n• Maxpris, tidsfönster och helg: personliga önskemål för billaddningen. Priset är hela elpriset du betalar (som i planen). Önskemålen är mjuka: behövs de förbjudna timmarna för att bilen ska hinna bli klar används de ändå, och AXOS säger det. Bilens miniminivå går alltid före. Klar-tid på helger gäller när klar-tiden faller på en lördag eller söndag. Extra marginal gör att AXOS siktar på att vara klar så många minuter före klar-tiden.\n• Husbatteriet laddar inte bilen: planen låter aldrig batteriet täcka bilen, bara husets egen last. Låt "Skydda batteriet när bilen laddas" vara på (standard) så fryser AXOS batteriet även när bilen laddar utanför planen. Det kräver att laddboxens effekt syns i Home Assistant (effektsensorn).\n• Flera bilar: bil 1 använder fälten för batteri, laddeffekt och nivå. Fyll i bil 2-4 om flera bilar delar laddboxen. Då dyker reglaget Vilken bil laddas upp på AXOS-enheten, och AXOS räknar med den valda bilens batteri och laddeffekt. Mål, klar-tid och miniminivå är gemensamma. AXOS styr en laddbox och en bil åt gången, och du väljer själv bil när du kopplar in den.\n• Bara solöverskott: AXOS försöker ladda bilen bara när solen väntas ge minst så här mycket över efter husets last (enligt prognosen, inte mätt i realtid). Behövs annan tid för att bilen ska bli klar laddar AXOS ändå.\n• Stoppa vid målet: AXOS pausar laddningen när bilens nivå nått målet, men först när den sett bilens nivå ändras under laddningen, så att den vet att sensorn lever. Kräver laddboxens effektsensor och bilens nivå. Utan det laddar bilen som vanligt tills den är full.\n• Extra laddning när elen är billig: bara tillsammans med Stoppa vid målet. När hela elpriset är under gränsen (0 betyder bara gratis eller negativ el) laddar AXOS vidare upp till extra-nivån, och pausar igen när priset stiger.'


class AxosOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        errors: dict[str, str] = {}
        if user_input is not None:
            error = (check_fees(user_input) or check_wear(user_input) or check_ev_soc(user_input, self.hass)
                     or check_ev_settings(user_input) or check_ev_cars(user_input)
                     or (check_grid(user_input) if "main_fuse_a" in user_input else None)
                     or check_peak(user_input))
            if error is None:
                if "grid_phases" in user_input:
                    user_input = {**user_input, "grid_phases": float(user_input["grid_phases"])}
                if "main_fuse_a" in user_input:
                    user_input = {**user_input, "main_fuse_a": float(user_input["main_fuse_a"])}
                return self.async_create_entry(data=clean_peak(user_input))
            errors["base"] = error
        cur = {**self.config_entry.data, **(user_input or self.config_entry.options)}
        return self.async_show_form(step_id="init", errors=errors,
                                    description_placeholders=_ph(ev_info="" if cur.get("ev_info_hidden") else EV_INFO),
                                    data_schema=vol.Schema({
            vol.Required("ev_info_hidden", default=cur.get("ev_info_hidden", False)): bool,
            vol.Required(CONF_VAT, default=cur.get(CONF_VAT, 1.25)): _number(1, 2, 0.01),
            vol.Required(CONF_TRADE_FEE, default=cur.get(CONF_TRADE_FEE, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
            vol.Required(CONF_GRID_FEE, default=cur.get(CONF_GRID_FEE, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
            vol.Required(CONF_ENERGY_TAX, default=cur.get(CONF_ENERGY_TAX, 0.45)): _number(0, 100, 0.001, "kr/kWh"),
            vol.Required(CONF_SELL_DEDUCTION, default=cur.get(CONF_SELL_DEDUCTION, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
            vol.Required(CONF_SELL_BENEFIT, default=cur.get(CONF_SELL_BENEFIT, 0.0)): _number(0, 100, 0.001, "kr/kWh"),
            vol.Required("degradation_sek_per_kwh", default=cur.get("degradation_sek_per_kwh", 0.25)):
                _number(0, 2, 0.01, "kr/kWh"),
            vol.Required(CONF_CAPACITY, default=cur.get(CONF_CAPACITY, 0)): _number(0, 300, 0.1, "kWh"),
            vol.Required("main_fuse_a", default=cur.get("main_fuse_a", 20)): _number(6, 200, 1, "A"),
            vol.Required("grid_phases", default=str(int(float(cur.get("grid_phases", 3))))): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["1", "3"], mode=sel.SelectSelectorMode.LIST)),
            vol.Optional(CONF_PHASE_CURRENTS, description={"suggested_value": cur.get(CONF_PHASE_CURRENTS)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="current", multiple=True)),
            vol.Optional(CONF_PHASE_POWERS, description={"suggested_value": cur.get(CONF_PHASE_POWERS)
                                                         or _guess_phase_powers(self.hass)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain="sensor", device_class="power", multiple=True)),
            **peak_fields(cur, self.hass),
            vol.Optional("compare_other_entity", description={"suggested_value": cur.get("compare_other_entity")}): SENSOR,
            vol.Optional("compare_other_name", description={"suggested_value": cur.get("compare_other_name", "EMHASS")}): str,
            vol.Required("compare_other_positive_discharge", default=cur.get("compare_other_positive_discharge", True)): bool,
            vol.Required(CONF_EV_PROTECT, default=cur.get(CONF_EV_PROTECT, True)): bool,
            vol.Optional("ev_name", description={"suggested_value": cur.get("ev_name")}): str,
            **_extra_cars(cur),
            vol.Required("ev_one_block", default=cur.get("ev_one_block", False)): bool,
            vol.Required("ev_max_price", default=cur.get("ev_max_price", 0)): _number(0, 20, 0.05, "kr/kWh"),
            vol.Required("ev_window_on", default=cur.get("ev_window_on", False)): bool,
            vol.Required("ev_window_start", default=cur.get("ev_window_start", "22:00:00")): sel.TimeSelector(),
            vol.Required("ev_window_end", default=cur.get("ev_window_end", "06:00:00")): sel.TimeSelector(),
            vol.Required("ev_weekend_on", default=cur.get("ev_weekend_on", False)): bool,
            vol.Required("ev_ready_weekend", default=cur.get("ev_ready_weekend", "09:00:00")): sel.TimeSelector(),
            vol.Required("ev_solar_only", default=cur.get("ev_solar_only", False)): bool,
            vol.Required("ev_solar_min_kw", default=cur.get("ev_solar_min_kw", 1.4)): _number(0.5, 20, 0.1, "kW"),
            vol.Required("ev_stop_at_target", default=cur.get("ev_stop_at_target", False)): bool,
            vol.Required("ev_bonus_on", default=cur.get("ev_bonus_on", False)): bool,
            vol.Required("ev_bonus_price", default=cur.get("ev_bonus_price", 0)): _number(-5, 20, 0.05, "kr/kWh"),
            vol.Required("ev_bonus_target_pct", default=cur.get("ev_bonus_target_pct", 100)): _number(50, 100, 1, "%"),
            vol.Required("ev_margin_min", default=cur.get("ev_margin_min", 30)): _number(0, 360, 5, "min"),
            vol.Required(CONF_EV_THRESHOLD_KW, default=cur.get(CONF_EV_THRESHOLD_KW, 1.0)):
                _number(0.5, 20, 0.1, "kW"),
            **{vol.Optional(key, description={"suggested_value": cur.get(key)}): SENSOR
               for key in (CONF_BATTERY_POWER_ENTITY, CONF_CHARGED_ENTITY, CONF_DISCHARGED_ENTITY, CONF_TEMP_ENTITY)},
            vol.Optional(CONF_EV_SWITCH_ENTITY, description={"suggested_value": cur.get(CONF_EV_SWITCH_ENTITY)}):
                sel.EntitySelector(sel.EntitySelectorConfig(domain=["switch", "input_boolean"])),
            vol.Required(CONF_EV_MAX_KW, default=cur.get(CONF_EV_MAX_KW, 0)): _number(0, 50, 0.1, "kW"),
            vol.Optional(CONF_EV_SOC_ENTITY, description={"suggested_value": cur.get(CONF_EV_SOC_ENTITY)}): SENSOR,
            vol.Required(CONF_EV_BATTERY_KWH, default=cur.get(CONF_EV_BATTERY_KWH, 0)): _number(0, 250, 0.5, "kWh"),
            vol.Required("solar_source", default=cur.get("solar_source", "forecast_solar")): sel.SelectSelector(
                sel.SelectSelectorConfig(options=["forecast_solar", "open_meteo", "average"],
                                         translation_key="solar_source", mode=sel.SelectSelectorMode.DROPDOWN)),
            vol.Required("solar_kwp", default=cur.get("solar_kwp", 0)): _number(0, 500, 0.1, "kWp"),
            vol.Required("solar_tilt", default=cur.get("solar_tilt", 30)): _number(0, 90, 1, "°"),
            vol.Required("solar_azimuth", default=cur.get("solar_azimuth", 180)): _number(0, 360, 1, "°"),
            vol.Required("solar_inverter_kw", default=cur.get("solar_inverter_kw", 0)): _number(0, 500, 0.1, "kW"),
            vol.Required("solar_losses_pct", default=cur.get("solar_losses_pct", 14)): _number(0, 60, 1, "%"),
            vol.Optional("notify_service", description={"suggested_value": cur.get("notify_service")}):
                sel.SelectSelector(sel.SelectSelectorConfig(
                    options=[f"notify.{n}" for n in notify_services(self.hass)] or ["notify.notify"],
                    mode=sel.SelectSelectorMode.DROPDOWN, custom_value=True)),
            vol.Required(CONF_QUIET_HOURS, default=cur.get(CONF_QUIET_HOURS, False)): bool,
            vol.Required(CONF_QUIET_START, default=cur.get(CONF_QUIET_START, 22)): _number(0, 23, 1, "h"),
            vol.Required(CONF_QUIET_END, default=cur.get(CONF_QUIET_END, 6)): _number(0, 23, 1, "h"),
        }))
