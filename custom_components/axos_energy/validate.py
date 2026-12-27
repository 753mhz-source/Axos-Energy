"""Kontroll av inmatade värden. Ren logik, utan Home Assistant, så att den går att testa i alla vrår.

Tre skydd för varje värde (se docs/ARCHITECTURE.md): (1) rimlighetskontroll när det skrivs in,
(2) Auto där AXOS mäter själv, (3) kontroll i efterhand mot mätningar (anläggningsmodellen).
Här finns skydd 1, och en sanering som körs varje gång planen räknas, ifall något ändå har slunkit igenom
(en gammal inställning, en redigerad konfigurationsfil, ett värde från en tidigare version).
"""
from __future__ import annotations

import math
from typing import Any

MIN_CAPACITY_KWH, MAX_CAPACITY_KWH = 0.5, 300.0
MAX_POWER_KW = 100.0
MAX_C_RATE = 5.0           # över 5 kW per kWh finns inte som hembatteri
MIN_SOC_WINDOW_PCT = 10.0  # mindre spann än så ger ingen vits att planera


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def check_entities(values: dict[str, Any]) -> str | None:
    """Samma sensor får inte väljas för två olika uppgifter. Returnerar en felnyckel eller None."""
    chosen = [v for v in (values.get(k) for k in ("price_entity", "soc_entity", "load_power_entity",
                                                  "solar_power_entity", "ev_power_entity")) if v]
    if len(chosen) != len(set(chosen)):
        return "same_entity"
    return None


def check_grid(values: dict[str, Any]) -> str | None:
    """Huvudsäkring (A) och antal faser (1 eller 3)."""
    fuse = _finite(values.get("main_fuse_a"))
    phases = _finite(values.get("grid_phases"))
    if fuse is None or not 6 <= fuse <= 200:
        return "implausible_fuse"
    if phases not in (1.0, 3.0):
        return "implausible_phases"
    return None


def check_peak(values: dict[str, Any], currency: str | None = None) -> str | None:
    """Effektavgiften: bara när den är på behöver värdena vara rimliga."""
    if not values.get("peak_enabled"):
        return None
    high, low = _finite(values.get("peak_price_kw")), _finite(values.get("peak_price_low_kw", 0))
    from .core.money import limit_in
    top = limit_in(1000.0, currency)      # 1000 kr/kW eller motsvarande; utan känd valuta ingen övre gräns
    if (high is None or low is None or high < 0 or low < 0 or (top is not None and (high > top or low > top))
            or (high <= 0 and low <= 0)):
        return "peak_price"
    count = _finite(values.get("peak_count"))
    start, end = _finite(values.get("peak_start_h")), _finite(values.get("peak_end_h"))
    if count is None or not 1 <= count <= 10 or count != int(count) or start is None or end is None or not 0 <= start <= 23 or not 1 <= end <= 24:
        return "peak_rules"
    factor = _finite(values.get("peak_night_factor", 1))
    if factor is None or not 0 <= factor <= 1:
        return "peak_rules"
    if not values.get("peak_months") and low <= 0:
        return "peak_months"
    return None


def check_battery(values: dict[str, Any]) -> str | None:
    """Returnerar en felnyckel (för översättningen) eller None om värdena ser rimliga ut."""
    capacity = _finite(values.get("battery_capacity_kwh"))
    lo = _finite(values.get("soc_min_pct"))
    hi = _finite(values.get("soc_max_pct"))
    power = _finite(values.get("max_battery_power_kw", 0.0))
    if capacity is None or not (capacity == 0 or MIN_CAPACITY_KWH <= capacity <= MAX_CAPACITY_KWH):
        return "implausible_capacity"            # 0 = Auto: AXOS mäter kapaciteten själv
    if lo is None or hi is None or not 0 <= lo < hi <= 100 or hi - lo < MIN_SOC_WINDOW_PCT:
        return "soc_window"
    if power is None or power < 0 or power > MAX_POWER_KW:
        return "implausible_power"
    if power and capacity and power > capacity * MAX_C_RATE:
        return "implausible_power"        # t.ex. 30 kW på 5 kWh: troligen blandat ihop kW och kWh
    return None


def sanitize_cfg(cfg: dict[str, float]) -> dict[str, float]:
    """Gör planerarens inställningar säkra vad de än innehåller. Ändrar aldrig ett rimligt värde."""
    # NaN och text bort (standardvärdet gäller); tal skrivna som text ("16") räknas som tal.
    out = {}
    for k, v in cfg.items():
        if isinstance(v, bool):
            out[k] = v
            continue
        if isinstance(v, str):
            try:
                v = float(v.strip().replace(",", "."))
            except ValueError:
                continue
        if _finite(v) is not None:
            out[k] = v
    capacity = out.get("battery_capacity_kwh")
    if capacity is not None:
        out["battery_capacity_kwh"] = min(MAX_CAPACITY_KWH, max(MIN_CAPACITY_KWH, capacity))
    lo = min(100.0, max(0.0, out.get("soc_min_pct", 10.0)))
    hi = min(100.0, max(0.0, out.get("soc_max_pct", 90.0)))
    if hi - lo < MIN_SOC_WINDOW_PCT:      # omvänd eller för smal: gå tillbaka till standardspannet
        lo, hi = 10.0, 90.0
    out["soc_min_pct"], out["soc_max_pct"] = lo, hi
    power = out.get("max_battery_power_kw")
    if power is not None:
        cap = out.get("battery_capacity_kwh", 10.0)
        out["max_battery_power_kw"] = min(MAX_POWER_KW, cap * MAX_C_RATE, max(0.1, power))
    for key in ("charge_efficiency", "discharge_efficiency"):
        if key in out:
            out[key] = min(1.0, max(0.5, out[key]))
    if "grid_phases" in out:
        out["grid_phases"] = 1.0 if out["grid_phases"] < 2 else 3.0
    if "main_fuse_a" in out:
        out["main_fuse_a"] = min(400.0, max(6.0, out["main_fuse_a"]))
    if "vat_multiplier" in out and not 1.0 <= out["vat_multiplier"] <= 1.5:
        del out["vat_multiplier"]              # 0 eller orimligt: standardmomsen gäller (annars division med noll)
    if "degradation_sek_per_kwh" in out:
        out["degradation_sek_per_kwh"] = max(0.0, out["degradation_sek_per_kwh"])   # gränsen följer valutan (check_wear)
    return out


def battery_type_note(battery_type: str | None, soc_max_pct: float | None) -> str | None:
    """Råd om högsta nivå beroende på batterityp. LFP tål 100 % och tillverkare vill ofta se det då och då."""
    high = soc_max_pct is not None and soc_max_pct >= 95
    if battery_type == "other_lithium" and high:
        return ("Du angav ett annat litiumbatteri än LFP och högsta nivån är satt till nästan 100 %. Många tillverkare "
                "av sådana batterier rekommenderar ett lägre tak (ofta 90 %) för lång livslängd. Kontrollera databladet "
                "eller tillverkarens rekommendation och ändra högsta nivå vid behov.")
    if battery_type == "unknown" and high:
        return ("Du vet inte vilken batterityp du har. LFP-batterier tål 100 %, men andra litiumtyper mår ofta bättre av "
                "ett tak runt 90 %. Titta i databladet eller fråga installatören, och ändra högsta nivå vid behov.")
    return None


def check_generic(values: dict[str, Any], hass: Any = None) -> str | None:
    """Annan växelriktare: alternativen måste skilja sig åt, och effektentiteten ska ha enheten W eller kW."""
    normal, charge = values.get("generic_normal_option"), values.get("generic_charge_option")
    if not normal or not charge or normal == charge:
        return "generic_same_option"
    hold, feed = values.get("generic_hold_option"), values.get("generic_feed_in_option")
    if hold and hold == charge or feed and feed == charge:
        return "generic_same_option"            # håll eller sälj får aldrig vara samma sak som att ladda från nätet
    power = values.get("generic_power_entity")
    if power and hass is not None:
        st = hass.states.get(power)
        unit = str(st.attributes.get("unit_of_measurement", "")).strip().lower() if st else ""
        if unit not in ("w", "kw"):
            return "generic_power_unit"
    return None


_TWELVE_V = ("12v", "12_v", "12-v", "12 v", "aux", "auxiliary", "12_volt", "12volt")


def check_ev_soc(values: dict[str, Any], hass: Any = None) -> str | None:
    """Bilens nivå får inte vara 12 V-batteriet: det ser alltid fullt ut och skulle få AXOS att tro att bilen är laddad.

    Gäller alla bilar (bil 1-4)."""
    if hass is None:
        return None
    for key in ("ev_soc_entity", "ev2_soc_entity", "ev3_soc_entity", "ev4_soc_entity"):
        entity = values.get(key)
        if not entity:
            continue
        st = hass.states.get(entity)
        text = f"{entity} {st.attributes.get('friendly_name', '') if st else ''}".lower()
        if any(w in text for w in _TWELVE_V):
            return "ev_soc_12v"
    return None


def check_ev_settings(values: dict[str, Any]) -> str | None:
    """Tidsfönstret måste ha olika start och slut, och tiderna måste gå att läsa."""
    from .core.ev_settings import parse_clock
    if values.get("ev_window_on"):
        start, end = parse_clock(values.get("ev_window_start")), parse_clock(values.get("ev_window_end"))
        if start is None or end is None:
            return "ev_time_invalid"
        if start == end:
            return "ev_window_same"
    if values.get("ev_weekend_on") and parse_clock(values.get("ev_ready_weekend")) is None:
        return "ev_time_invalid"
    if _bonus_on(values) and not values.get("ev_stop_at_target"):
        return "ev_bonus_needs_stop"
    return None


def _bonus_on(values: dict[str, Any]) -> bool:
    return bool(values.get("ev_bonus_on"))


def check_ev_cars(values: dict[str, Any]) -> str | None:
    """Två bilar får inte dela nivåsensor."""
    from .core.ev_cars import duplicate_soc_sensor
    if duplicate_soc_sensor(values):
        return "ev_cars_same_sensor"
    return None


MAX_WEAR_SEK_KWH = 2.0


def check_wear(values: dict[str, Any], currency: str | None = None) -> str | None:
    """Slitagekostnaden är pengar per kWh som går genom batteriet, åt varje håll. Över 2 kr (eller motsvarande i
    hemmets valuta) är nästan säkert fel enhet. Utan känd valuta kontrolleras bara att talet är giltigt."""
    raw = values.get("degradation_sek_per_kwh")
    if raw is None:
        return None
    value = _finite(raw)
    from .core.money import limit_in
    limit = limit_in(MAX_WEAR_SEK_KWH, currency)
    if value is None or value < 0 or (limit is not None and value > limit):
        return "implausible_wear"
    return None
