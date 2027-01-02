"""Bygger planerarens indata från Home Assistants tillstånd."""
from __future__ import annotations

import math
from datetime import datetime
from datetime import datetime as _dt     # för typkollen, även när datetime byts ut i tester
from typing import Any

from homeassistant.core import HomeAssistant

from .prices import to_quarters
from .const import (CONF_EV_ENTITY, CONF_LOAD_ENTITY, CONF_PRICE_ENTITY,
                    CONF_SOC_ENTITY)


def _num(hass: HomeAssistant, entity_id: str | None) -> float | None:
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in ("unknown", "unavailable", ""):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(value):          # NaN och oändligheter är aldrig riktiga mätvärden
        return None
    return value


ENERGY_UNITS = {"wh", "kwh", "mwh", "gwh", "j", "kj", "mj", "gj"}
STALE_S = 90 * 60     # ett husmätvärde som inte rapporterats på 1,5 timme räknas som stoppat


def _unit(hass: HomeAssistant, entity_id: str | None) -> str:
    state = hass.states.get(entity_id) if entity_id else None
    return str(state.attributes.get("unit_of_measurement") or "").strip().lower() if state is not None else ""


def _soc(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Batterinivå i procent. En sensor med en annan enhet (till exempel kWh) är inte en procentsats."""
    if _unit(hass, entity_id) not in ("", "%"):
        return None
    value = _num(hass, entity_id)
    return value if value is not None and 0 <= value <= 100 else None


def _kw(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Effekt i kW oavsett om sensorn anger W, kW eller MW. En energiräknare (kWh) är ingen effekt."""
    value = _num(hass, entity_id)
    if value is None:
        return None
    unit = _unit(hass, entity_id)
    if unit == "w":
        return value / 1000
    if unit == "kw":
        return value
    if unit == "mw":
        return value * 1000
    if unit in ENERGY_UNITS or unit:
        return None                     # en annan uttalad enhet (V, A, °C, Hz, %, kWh …) är ingen effekt
    # Ingen eller okänd enhet: ett hushåll ligger på högst några tiotal kW, så ett större tal är watt.
    return value / 1000 if abs(value) > 100 else value


def _last_seen(state) -> _dt | None:
    seen = [t for t in (getattr(state, "last_reported", None), getattr(state, "last_updated", None))
            if isinstance(t, _dt) and t.tzinfo is not None]
    return max(seen) if seen else None


def _stale(hass: HomeAssistant, entity_id: str | None, siblings: bool = False) -> bool:
    """Har sensorn stannat? Med siblings=True räcker det att någon annan sensor från samma integration har
    rapporterat nyligen: många integrationer (till exempel FoxESS Modbus) skickar inte om ett oförändrat värde, och en
    batterinivå som AXOS håller still ändras inte på timmar. Före 4.0.16 tolkades det som att nivån hade stannat,
    AXOS slutade planera och släppte styrningen ungefär varannan timme (2 jan 2027)."""
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return False
    try:
        from homeassistant.util import dt as dt_util
        now = dt_util.utcnow()
    except ImportError:
        return False

    def too_old(t: _dt | None) -> bool | None:
        if t is None:
            return None
        try:
            age = (now - t).total_seconds()
        except (TypeError, ValueError):
            return None
        return age > STALE_S or age < -60    # en tid i framtiden (fel klocka) bevisar inte att värdet är färskt

    old = too_old(_last_seen(state))
    if not old:
        return False
    if not siblings:
        return True
    try:
        from homeassistant.helpers import entity_registry as er
        registry = er.async_get(hass)
        entry = registry.async_get(entity_id)
        if entry is None or not entry.config_entry_id:
            return True
        for other in er.async_entries_for_config_entry(registry, entry.config_entry_id):
            st = hass.states.get(other.entity_id)
            if st is None or st.state in ("unavailable", "unknown"):
                continue
            if too_old(_last_seen(st)) is False:
                return False                     # integrationen lever: batterinivån står bara still
    except (ImportError, AttributeError, KeyError, TypeError):
        return True
    return True


MAX_POWER_KW = 150.0   # allt över detta är ett trasigt mätvärde för ett hushåll


def _sane_kw(value: float | None) -> float | None:
    """Effekt som ett hushåll rimligen kan ha: 0 till 150 kW. Annat räknas som saknat."""
    if value is None or not math.isfinite(value) or value < 0 or value > MAX_POWER_KW:
        return None
    return value


def _scaled_prices(attrs: dict, factor: float | None = None) -> dict[str, list]:
    """Priserna i valuta per kWh. Faktorn kommer från enheten (öre/kWh, p/kWh, EUR/MWh, EUR/Wh …); utan uttalad
    faktor tolkas enheten här på samma sätt."""
    if factor is None:
        from .price_sources import per_kwh_factor
        factor = per_kwh_factor(attrs.get("unit_of_measurement"))[0] or 1.0
    out = {}
    for key, name in (("today", "raw_today"), ("tomorrow", "raw_tomorrow")):
        from .price_sources import valid_rows
        rows = to_quarters(valid_rows(attrs.get(name)))
        # Samma kvart flera gånger med olika pris: det högsta gäller (försiktigt, och samma resultat oavsett ordning).
        best: dict[str, dict] = {}
        for r in rows:
            try:
                k = str(_dt.fromisoformat(str(r.get("start"))).timestamp())
            except (TypeError, ValueError):
                k = str(r.get("start"))
            if k not in best or float(r["value"]) > float(best[k]["value"]):
                best[k] = r
        rows = list(best.values())
        out[key] = [{**r, "value": r["value"] * factor} for r in rows] if factor != 1.0 else rows
    return out


def build_live_input(hass: HomeAssistant, conf: dict[str, Any],
                     prices: dict[str, list] | None = None) -> dict[str, Any]:
    """Samma format som planeraren (core.planner.build_simulation) vill ha."""
    price = hass.states.get(conf[CONF_PRICE_ENTITY])
    attrs = price.attributes if price else {}
    factor = 1.0
    if prices is None and attrs:
        # En prissensor AXOS inte känner igen: samma säkra enhetstolkning som priskällorna, och valutan måste vara
        # Home Assistants.
        from .price_sources import price_unit
        factor, cur = price_unit(attrs)
        mine = str(getattr(getattr(hass, "config", None), "currency", "") or "").strip().upper()
        if cur and mine and cur != mine:
            raise ValueError(f"prissensorn anger priser i {cur}, men Home Assistant använder {mine}")
        from .price_sources import ambiguous_symbol
        could_be = ambiguous_symbol(attrs.get("unit_of_measurement"))
        if cur is None and could_be and mine and mine not in could_be:
            raise ValueError(f"prissensorns enhet {attrs.get('unit_of_measurement')!r} kan betyda flera valutor men "
                             f"inte {mine}: ange valutan i sensorn (attributet currency) eller välj en annan prissensor")
    soc = _soc(hass, conf[CONF_SOC_ENTITY])   # utanför 0 till 100, eller fel enhet, är inte trovärdigt
    load = _sane_kw(_kw(hass, conf[CONF_LOAD_ENTITY]))
    if soc is None or load is None:
        raise ValueError("batterinivå eller husets effekt saknas just nu")
    if _stale(hass, conf[CONF_LOAD_ENTITY]):
        # Husets effekt ändras hela tiden; har sensorn inte rapporterat på länge har den stannat.
        raise ValueError("husets effekt har inte uppdaterats på länge")
    if _stale(hass, conf[CONF_SOC_ENTITY], siblings=True):
        # Batterinivån kan stå still i timmar när AXOS håller den, och integrationen skickar inte alltid om ett
        # oförändrat värde. Den räknas som stannad först när inget värde från samma integration har rapporterats
        # på en och en halv timme.
        raise ValueError("batterinivån har inte uppdaterats på länge")
    ev = _sane_kw(_kw(hass, conf.get(CONF_EV_ENTITY))) or 0.0
    # Mäts laddboxen utanför husets lastsensor kan bilen vara större än hela "lasten". Då ingår den inte,
    # och ska inte dras bort (annars blir husets last 0).
    base_load = load - ev if ev <= load * 1.05 + 0.1 else load
    return {
        "mode": "simulation",
        "control_writes_enabled": False,
        "time_zone": getattr(getattr(hass, "config", None), "time_zone", None),
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        # Husets last utan bilen, så att laddningen inte räknas som normal förbrukning.
        "measurements": {"soc_pct": soc, "load_kw": max(0.0, base_load),
                         "ev_kw": ev},
        "prices": prices if prices is not None else _scaled_prices(attrs, factor),
        # TODO etapp 2b: solprognos (Forecast.Solar), hämtas från datainsamlingen.
        "solar_forecast": {"watts": {}},
    }
