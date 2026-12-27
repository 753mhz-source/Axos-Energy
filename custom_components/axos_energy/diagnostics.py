"""Diagnostik: hjälper oss se vilka sensorer en användare har, utan att hen behöver skriva något.

I Home Assistant: Inställningar > Enheter & tjänster > AXOS Energy > ⋮ > Ladda ner diagnostik.
Filen innehåller sensorernas namn, enhet och typ, aldrig deras värden, och inga nycklar.
"""
from __future__ import annotations

import math

import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant

from .prices import guess_core_price
from .guess import guess_load, guess_price, guess_soc, guess_solar

TO_REDACT = {"api_key", "apikey", "token", "password", "secret", "serial", "serial_number", "sn"}


def relevant_sensors(hass: HomeAssistant) -> list[dict[str, Any]]:
    rows = []
    for state in hass.states.async_all("sensor"):
        a = state.attributes
        if ("raw_today" in a or a.get("device_class") in ("power", "battery", "energy", "temperature")
                or a.get("unit_of_measurement") == "%"):
            rows.append({
                "entity_id": state.entity_id, "name": a.get("friendly_name"),
                "device_class": a.get("device_class"), "unit": a.get("unit_of_measurement"),
                "has_raw_today": "raw_today" in a,
            })
    return rows


def _locale_block(hass: HomeAssistant) -> dict[str, Any] | None:
    """Land, valuta, tidszon, föreslaget elområde och moms (inga koordinater)."""
    try:
        from .locale_info import detect
        loc = detect(hass)
        return {"country": loc.country, "currency": loc.currency, "time_zone": loc.time_zone, "zone": loc.zone,
                "vat_suggestion": loc.vat}
    except Exception as err:   # noqa: BLE001
        return {"error": str(err)}


def _price_sources_block(hass: HomeAssistant) -> list[dict[str, str]]:
    """Prisintegrationer AXOS kan läsa (bara namn och entitet, inga priser)."""
    try:
        from .price_sources import discover
        return [{"entity_id": eid, "source": label} for eid, label in discover(hass)]
    except Exception as err:   # noqa: BLE001
        return [{"error": str(err)}]


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    candidates = [(s.entity_id, dict(s.attributes)) for s in hass.states.async_all("sensor")]
    return {
        "LÄS_MIG": (
            "Det här är AXOS diagnostikfil. Du kan öppna den i vilken textredigerare som helst och läsa allt själv. "
            "Den innehåller: vilka sensorer AXOS hittade eller du valde ('detection'), dina inställningar utan hemliga "
            "uppgifter ('config'), och namn, enhet och typ på sensorer som liknar de AXOS letar efter ('sensors_seen'). "
            "Den innehåller aldrig några mätvärden, inga lösenord eller API-nycklar (de är ersatta med **REDACTED**) "
            "och ingenting skickas någonstans av sig självt. Du bestämmer själv om du delar den, till exempel i ett "
            "ärende på https://github.com/753mhz-source/Axos-Energy/issues/new. Då hjälper du AXOS att fungera hos fler."),
        "ha_version": HA_VERSION,
        "config": async_redact_data({**entry.data, **entry.options}, TO_REDACT),
        "sensors_seen": relevant_sensors(hass),
        "detection": hass.data.get("axos_energy", {}).get(entry.entry_id).model.detection()
        if hass.data.get("axos_energy", {}).get(entry.entry_id) else None,
        "ev": _ev_block(hass, entry),
        "chosen_sensors": _chosen_sensors(hass, entry, candidates),
        "locale": _locale_block(hass),
        "price_sources_found": _price_sources_block(hass),
        "guess_now": {
            "price": guess_price(candidates), "soc": guess_soc(candidates),
            "load": guess_load(candidates), "solar": guess_solar(candidates),
        },
    }


def _ev_block(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any] | None:
    """Vad AXOS vet om bilen: vilka sensorer som valts, om bilens nivå går att läsa, och källan. Aldrig värden på sensorer."""
    coordinator = hass.data.get("axos_energy", {}).get(entry.entry_id)
    if coordinator is None:
        return None
    conf = {**entry.data, **entry.options}
    soc_entity = conf.get("ev_soc_entity")
    st = hass.states.get(soc_entity) if soc_entity else None
    return {
        "ev_power_sensor_chosen": bool(conf.get("ev_power_entity")),
        "ev_soc_sensor_chosen": bool(soc_entity),
        "ev_soc_sensor_readable": bool(st and st.state not in ("unknown", "unavailable", "")),
        "ev_battery_kwh_set": bool(float(conf.get("ev_battery_kwh") or 0)),
        "ev_charger_switch_chosen": bool(conf.get("ev_switch_entity")),
        "plan_source": coordinator.ev_source,
        "learned_car_charge_profiles_kw": coordinator.model.ev.profiles,
        "ev_soc_sensor_suspect": coordinator.ev_soc_suspect,
        "candidate_car_level_sensors": _car_candidates(hass),
    }


ROLES = (("price_entity", "elpris"), ("soc_entity", "batterinivå"), ("load_power_entity", "husets effekt"),
         ("solar_power_entity", "solproduktion"), ("ev_power_entity", "laddboxens effekt"),
         ("ev_soc_entity", "bilens batterinivå"), ("ev_switch_entity", "laddboxens brytare"),
         ("battery_power_entity", "batteriets effekt"), ("battery_charged_total_entity", "batteri totalt laddat"),
         ("battery_discharged_total_entity", "batteri totalt urladdat"), ("battery_temperature_entity", "batteritemperatur"))


def _chosen_sensors(hass: HomeAssistant, entry: ConfigEntry, candidates: list) -> list[dict[str, Any]]:
    """För varje sensor kunden valt eller ändrat: vad som valdes, vad AXOS själv hade gissat, och om den går att läsa.

    Det är så vi lär oss vilka sensorer riktiga installationer har och kan bli bättre på att hitta dem. Inga värden.
    """
    conf = {**entry.data, **entry.options}
    guesses = {"price_entity": guess_price(candidates) or guess_core_price(hass), "soc_entity": guess_soc(candidates),
               "load_power_entity": guess_load(candidates), "solar_power_entity": guess_solar(candidates)}
    out = []
    for key, role in ROLES:
        entity_id = conf.get(key)
        if not entity_id:
            out.append({"role": role, "entity_id": None, "chosen": False, "axos_guess": guesses.get(key)})
            continue
        st = hass.states.get(entity_id)
        a = st.attributes if st else {}
        try:
            readable = bool(st) and st.state not in ("unknown", "unavailable", "") and (
                "raw_today" in a or math.isfinite(float(st.state)))
        except ValueError:
            readable = bool(st) and key in ("ev_switch_entity",) and st.state in ("on", "off")
        out.append({"role": role, "entity_id": entity_id, "chosen": True, "name": a.get("friendly_name"),
                    "unit": a.get("unit_of_measurement"), "device_class": a.get("device_class"),
                    "state_class": a.get("state_class"), "readable_now": readable,
                    "same_as_axos_guess": (guesses[key] == entity_id) if key in guesses else None,
                    "axos_guess": guesses.get(key)})
    return out


_CAR_WORDS = {"car", "ev", "bil", "tesla", "volvo", "kia", "hyundai", "vw", "polestar", "mg", "nissan", "leaf", "bmw",
              "mini", "audi", "skoda", "seat", "cupra", "renault", "dacia", "zoe", "mercedes", "ford", "toyota", "byd",
              "id3", "id4", "ioniq", "ev6", "ev9", "model", "xc40", "c40", "enyaq"}
_LEVEL_WORDS = {"battery", "soc", "charge", "level", "laddning", "batteri"}
_TWELVE_V = ("12v", "12_v", "12-v", "12 v", "aux", "auxiliary", "12_volt", "12volt")


def _car_candidates(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Sensorer som kan vara bilens batterinivå. Namn och märke, aldrig värden. 12 V-batterier märks ut."""
    out = []
    for s in hass.states.async_all("sensor"):
        a = s.attributes
        text = f"{s.entity_id} {a.get('friendly_name', '')}".lower()
        tokens = set(re.split(r"[^a-z0-9åäö]+", text))
        percent = a.get("unit_of_measurement") == "%"
        if not percent or not (tokens & _LEVEL_WORDS) or not (tokens & _CAR_WORDS or a.get("device_class") == "battery"):
            continue
        out.append({"entity_id": s.entity_id, "name": a.get("friendly_name"),
                    "looks_like_12v_battery": any(w in text for w in _TWELVE_V)})
    return out
