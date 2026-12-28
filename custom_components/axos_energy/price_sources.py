"""Elpriser från de prisintegrationer som finns i Home Assistant, till ett gemensamt format.

AXOS hämtar inte priserna själv. Den läser dem från den integration användaren redan har (Nord Pool, EPEX Spot,
ENTSO-E, Tibber, Octopus Energy, Amber Electric, Energi Data Service, EnergyZero, easyEnergy, Frank Energie, OMIE,
PVPC) och gör om dem till samma sak: kvartar med pris per kWh i Home Assistants valuta.

Varje källa har ett "slag":
- "inc_vat":  spotpris med moms (som Nord Pool-sensorn med moms). AXOS lägger på avgifter, överföring och skatt.
- "ex_vat":   spotpris utan moms. AXOS lägger på momsen först, sedan som ovan.
- "all_in":   det fullständiga priset hos elhandlaren (Octopus, Amber): AXOS lägger inte på något. Säljpriset tas
              från källans egen exportserie om den finns, annars räknas försäljning som 0.

Formaten är tagna ur respektive integrations källkod (december 2026). Ändrar en integration sitt format hittar AXOS
inga rader och säger det, i stället för att gissa.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .prices import to_quarters

_LOGGER = logging.getLogger(__name__)

INC_VAT, EX_VAT, ALL_IN = "inc_vat", "ex_vat", "all_in"


@dataclass
class PriceData:
    """Priser för i dag och i morgon (kvartar), och vad de innehåller."""
    today: list[dict[str, Any]] = field(default_factory=list)
    tomorrow: list[dict[str, Any]] = field(default_factory=list)
    kind: str = INC_VAT
    currency: str | None = None
    source: str = ""
    sell_today: list[dict[str, Any]] | None = None
    sell_tomorrow: list[dict[str, Any]] | None = None

    def as_live(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, Any] = {"today": self.today, "tomorrow": self.tomorrow}
        if self.sell_today is not None or self.sell_tomorrow is not None:
            def k(r):
                t = _time(r["start"])
                return t.timestamp() if t else None
            sells = {k(r): r["value"] for r in (self.sell_today or []) + (self.sell_tomorrow or [])}
            for key in ("today", "tomorrow"):
                out[key] = [{**r, "sell": sells[k(r)]} if k(r) in sells else r for r in out[key]]
        return out


# ---------------------------------------------------------------------------------------------------------------
# Hjälpfunktioner
# ---------------------------------------------------------------------------------------------------------------
def _time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    return moment if moment.tzinfo else None


def _num(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


from .core.money import ISO_CURRENCIES  # noqa: E402  (en gemensam lista)


def per_kwh_factor(unit: Any) -> tuple[float | None, str | None]:
    """(faktor till valuta per kWh, valuta) ur en enhet som "EUR/MWh", "öre/kWh", "c/kWh" eller "£/kWh".
    (None, None) när enheten inte går att tolka säkert."""
    text = str(unit or "").strip()
    if not text:
        return 1.0, None
    m = re.match(r"^\s*([^/\s]+)\s*/\s*([kKmMgG]?[Ww]h)\s*$", text)
    if m:
        money, energy = m.group(1), m.group(2).lower()
    elif re.fullmatch(r"[^/\s]+", text):
        money, energy = text, "kwh"         # bara en valuta ("öre", "SEK"): ett elpris anges per kWh
    else:
        return None, None
    scale = {"wh": 1000.0, "kwh": 1.0, "mwh": 1 / 1000.0, "gwh": 1 / 1_000_000.0}.get(energy)
    if scale is None:
        return None, None
    symbols = {"€": "EUR", "£": "GBP", "$": None, "kr": None, "zł": "PLN"}
    minor = {"öre": "SEK", "ore": "SEK", "øre": None, "cent": None, "ct": "EUR", "c": None, "p": "GBP",
             "pence": "GBP", "rappen": "CHF", "rp": "CHF", "gr": "PLN", "grosz": "PLN"}
    low = money.lower()
    if low in minor:
        return scale / 100.0, minor[low]
    if money in symbols:
        return scale, symbols[money]
    if re.fullmatch(r"[A-Za-z]{3}", money) and money.upper() in ISO_CURRENCIES:
        return scale, money.upper()
    return None, None                       # okänd valuta (t.ex. "ZZZ") eller ingen valuta alls (V, A …)


# Tecken som flera valutor använder. Står ett sådant i enheten utan valuta-attribut gäller det bara om Home
# Assistants valuta är en av dem (kr i ett hem med EUR är inte euro).
AMBIGUOUS = {"$": {"USD", "AUD", "CAD", "NZD", "SGD", "HKD", "MXN"}, "kr": {"SEK", "NOK", "DKK", "ISK"},
             "øre": {"NOK", "DKK"}, "c": {"EUR", "USD", "AUD", "CAD", "NZD"}, "cent": {"EUR", "USD", "AUD", "CAD", "NZD"}}


def ambiguous_symbol(unit: Any) -> set[str] | None:
    """Valutorna ett tvetydigt tecken i enheten kan betyda, eller None om tecknet är entydigt (eller saknas)."""
    m = re.match(r"^\s*([^/\s]+)", str(unit or ""))
    if not m:
        return None
    money = m.group(1)
    return AMBIGUOUS.get(money) or AMBIGUOUS.get(money.lower())


def valid_rows(items: Any) -> list[dict[str, Any]]:
    """Rader med en uttalad sluttid behålls bara om intervallet är hela kvartar mellan 15 minuter och ett dygn och
    sluttiden går att läsa. Rader utan sluttid behålls (längden räknas fram av to_quarters)."""
    out = []
    for item in items if isinstance(items, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        if item.get("end") not in (None, ""):
            st, en = _time(item.get("start")), _time(item.get("end"))
            if st is None or en is None:
                continue
            length = en - st
            if not timedelta(minutes=15) <= length <= timedelta(days=1) or length % timedelta(minutes=15):
                continue
        out.append(item)
    return out


def price_unit(attrs: Any, label: str = "prissensorn") -> tuple[float, str | None]:
    """Gemensam, säker tolkning av en prissensors enhet och valuta: (faktor till valuta per kWh, valuta).
    En uttalad enhet som inte är pris per energi (V, A …) eller en okänd valuta (ZZZ) vägras, och likaså en enhet
    och ett valuta-attribut som säger olika valutor. Hellre inget pris än ett gissat."""
    attrs = attrs if isinstance(attrs, dict) or hasattr(attrs, "get") else {}
    unit = attrs.get("unit_of_measurement")
    factor, unit_cur = per_kwh_factor(unit)
    if factor is None:
        raise ValueError(f"{label}: enheten {unit!r} är inte ett pris per kWh/MWh i en känd valuta")
    raw_cur = attrs.get("currency")
    attr_cur = None
    if raw_cur not in (None, ""):
        attr_cur = str(raw_cur).strip().upper()
        if attr_cur not in ISO_CURRENCIES:
            raise ValueError(f"{label}: valutan {raw_cur!r} är ingen känd valuta")
    if unit_cur and attr_cur and unit_cur != attr_cur:
        raise ValueError(f"{label}: enheten säger {unit_cur} men valuta-attributet säger {attr_cur}")
    return factor, unit_cur or attr_cur


def _rows(items: Any, start_key: str, value_key: str, end_key: str | None = None,
          factor: float = 1.0, single: timedelta = timedelta(minutes=15)) -> list[dict[str, Any]]:
    """Rader {start, end, value} ur en lista med ordböcker. Trasiga rader hoppas över."""
    out = []
    for item in items if isinstance(items, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        start = _time(item.get(start_key))
        value = _num(item.get(value_key))
        if start is None or value is None:
            continue
        raw_end = item.get(end_key) if end_key else None
        end = _time(raw_end) if end_key else None
        if raw_end not in (None, "") and end is None:
            continue                # en uttalad sluttid som inte går att läsa: raden används inte
        if end is not None:
            length = end - start
            # Ett intervall måste vara hela kvartar (15 min till ett dygn). Kortare (5 eller 10 min) eller bakvänt
            # går inte att lägga på kvartar utan att hitta på: raden används inte.
            if not timedelta(minutes=15) <= length <= timedelta(days=1) or length % timedelta(minutes=15):
                continue
        out.append({"start": start.isoformat(), "end": end.isoformat() if end else None, "value": value * factor})
    return _fill_ends(out, single)


def _fill_ends(rows: list[dict[str, Any]], single: timedelta = timedelta(minutes=15)) -> list[dict[str, Any]]:
    """Rader utan sluttid får nästa rads start (eller samma längd som föregående) som slut."""
    rows = sorted(rows, key=lambda r: _time(r["start"]).timestamp())
    for i, r in enumerate(rows):
        if r.get("end"):
            continue
        start = _time(r["start"])
        if i + 1 < len(rows):
            nxt = _time(rows[i + 1]["start"])
            length = nxt - start
        elif i > 0:
            length = start - _time(rows[i - 1]["start"])
        else:
            length = single     # en ensam rad: källans kända steg (annars bara den kvarten)
        if not timedelta(minutes=15) <= length <= timedelta(hours=1) or length % timedelta(minutes=15):
            length = timedelta(minutes=15)
        r["end"] = (start + length).isoformat()
    return rows


def split_days(rows: list[dict[str, Any]], now: datetime,
               sell: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Kvartar för i dag och i morgon. Tiderna skrivs i Home Assistants lokala tid (samma ögonblick, men klockslag
    och veckodag stämmer för lastprognosen och nattlåset), och varje ögonblick finns bara en gång."""
    today = dt_util.as_local(now).date()
    best: dict[float, dict[str, Any]] = {}
    for q in to_quarters(rows):
        t = _time(q["start"])
        if t is None:
            continue
        k = t.timestamp()
        # Samma kvart två gånger med olika pris, oberoende av ordningen: försiktigt val. Köp: det högre. Sälj: det
        # lägre (en gissning på högre intäkt vore optimistisk).
        worse = (q["value"] < best[k]["value"]) if sell and k in best else (k in best and q["value"] > best[k]["value"])
        if k not in best or worse:
            local = dt_util.as_local(t)
            best[k] = {**q, "start": local.isoformat(),
                       "end": dt_util.as_local(t + timedelta(minutes=15)).isoformat()}
    out_today, out_tomorrow = [], []
    for k in sorted(best):
        d = dt_util.as_local(_time(best[k]["start"])).date()
        if d == today:
            out_today.append(best[k])
        elif d == today + timedelta(days=1):
            out_tomorrow.append(best[k])
    return out_today, out_tomorrow


def _entry(hass: HomeAssistant, entity_id: str) -> Any:
    try:
        return er.async_get(hass).async_get(entity_id)
    except Exception:   # noqa: BLE001
        return None


def platform_of(hass: HomeAssistant, entity_id: str | None) -> str | None:
    entry = _entry(hass, entity_id) if entity_id else None
    return getattr(entry, "platform", None)


# ---------------------------------------------------------------------------------------------------------------
# Källorna
# ---------------------------------------------------------------------------------------------------------------
class Source:
    domain = ""
    label = ""
    kind = INC_VAT

    def matches(self, hass: HomeAssistant, entity_id: str, state: Any) -> bool:
        return True

    async def read(self, hass: HomeAssistant, entity_id: str, state: Any, now: datetime) -> PriceData:
        raise NotImplementedError

    def _unit(self, state: Any) -> tuple[float | None, str | None]:
        """(faktor, valuta) ur sensorns enhet. En uttalad enhet som inte är pris per energi (V, A, kW …) stoppar
        läsningen: hellre inget pris än ett gissat."""
        attrs = state.attributes if state is not None else {}
        unit = attrs.get("unit_of_measurement")
        factor, cur = per_kwh_factor(unit)
        if factor is None:
            raise ValueError(f"{self.label}: enheten {unit!r} är inte ett pris per kWh/MWh i en känd valuta")
        return factor, cur


class NordpoolHacs(Source):
    """custom-components/nordpool: raw_today/raw_tomorrow [{start, end, value}]. Momsen enligt integrationens
    inställning (standard med moms)."""
    domain, label, kind = "nordpool", "Nord Pool (HACS)", INC_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and "raw_today" in state.attributes

    async def read(self, hass, entity_id, state, now):
        a = state.attributes
        uom_factor, _ = price_unit(a, self.label)   # vägrar V, okänd valuta och enhet/valuta som säger emot varandra
        factor = 1.0
        if "unit" not in a and "price_in_cents" not in a:
            factor = uom_factor            # bara visningsenheten finns (t.ex. EUR/MWh): den gäller
        unit = str(a.get("unit") or "kWh").lower()
        factor *= {"wh": 1000.0, "kwh": 1.0, "mwh": 1 / 1000.0}.get(unit, 1.0)
        if a.get("price_in_cents"):
            factor /= 100.0
        rows = _rows(a.get("raw_today"), "start", "value", "end", factor) + \
            _rows(a.get("raw_tomorrow"), "start", "value", "end", factor)
        today, tomorrow = split_days(rows, now)
        cur = a.get("currency")
        if not cur:
            _, cur = per_kwh_factor(a.get("unit_of_measurement"))      # t.ex. "EUR/kWh" utan currency-attribut
        # Integrationens egen momsinställning: utan moms (VAT av) läggs AXOS moms på, annars inte.
        kind = self.kind
        entry = _entry(hass, entity_id)
        try:
            cfg = hass.config_entries.async_get_entry(getattr(entry, "config_entry_id", None))
            vat_on = (getattr(cfg, "data", None) or {}).get("VAT") if cfg is not None else None
        except Exception:   # noqa: BLE001
            vat_on = None
        if vat_on is False:
            kind = EX_VAT
        return PriceData(today, tomorrow, kind, str(cur).upper() if cur else None, self.label)


class EpexSpot(Source):
    """mampfes/ha_epex_spot, sensorn Market Price: data [{start_time, end_time, price_per_kwh}] utan moms."""
    domain, label, kind = "epex_spot", "EPEX Spot", EX_VAT

    def matches(self, hass, entity_id, state):
        entry = _entry(hass, entity_id)
        uid = str(getattr(entry, "unique_id", "") or "").lower()
        return state is not None and isinstance(state.attributes.get("data"), list) and (
            "market" in uid or "market" in entity_id)

    async def read(self, hass, entity_id, state, now):
        factor, cur = self._unit(state)
        data = state.attributes.get("data")
        keys = ("price_per_kwh", "price_eur_per_kwh", "price_gbp_per_kwh", "price_ct_per_kwh")
        first = next((r for r in (data if isinstance(data, list) else []) if isinstance(r, dict)
                      and any(k in r for k in keys)), {})
        key = next((k for k in keys if k in first), "price_per_kwh")
        if key == "price_ct_per_kwh":
            factor = 1 / 100.0
        named = {"price_eur_per_kwh": "EUR", "price_gbp_per_kwh": "GBP"}.get(key)
        if named:
            # Radens nyckel säger valutan och att värdet redan är per kWh: den gäller, inte sensorns visade enhet.
            if cur and cur != named:
                raise ValueError(f"EPEX Spot: raderna är i {named} men sensorn anger {cur}")
            factor, cur = 1.0, named
        rows = _rows(data, "start_time", key, "end_time", factor or 1.0)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, cur, self.label)


class Entsoe(Source):
    """JaccoR/hass-entso-e, sensorn med medelpriset: prices_today/prices_tomorrow [{time, price}].
    Priset är spotpriset (utan moms om integrationens mall inte ändrats)."""
    domain, label, kind = "entsoe", "ENTSO-E", EX_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and ("prices_today" in state.attributes or "prices" in state.attributes)

    async def read(self, hass, entity_id, state, now):
        factor, cur = self._unit(state)
        a = state.attributes
        def lst(v):
            return v if isinstance(v, list) else []     # en trasig behållare tar inte bort de andra
        items = lst(a.get("prices_today")) + lst(a.get("prices_tomorrow")) if "prices_today" in a else lst(a.get("prices"))
        rows = _rows(items, "time", "price", None, factor if factor is not None else 1.0)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, cur, self.label)


class EnergiDataService(Source):
    """MTrab/energidataservice: raw_today/raw_tomorrow [{hour, price}] med moms (och de tariffer användaren valt)."""
    domain, label, kind = "energidataservice", "Energi Data Service", INC_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and "raw_today" in state.attributes

    async def read(self, hass, entity_id, state, now):
        a = state.attributes
        factor, cur = self._unit(state)          # t.ex. "DKK/kWh" eller "øre/kWh"
        rows = _rows(a.get("raw_today"), "hour", "price", None, factor or 1.0) + \
            _rows(a.get("raw_tomorrow"), "hour", "price", None, factor or 1.0)
        today, tomorrow = split_days(rows, now)
        cur = str(a.get("currency")).upper() if a.get("currency") else cur
        return PriceData(today, tomorrow, self.kind, cur, self.label)


class FrankEnergie(Source):
    """HiDiHo01/home-assistant-frank_energie, sensorn med marknadspriset: prices [{from, till, price}] (EUR/kWh)."""
    domain, label, kind = "frank_energie", "Frank Energie", EX_VAT

    def matches(self, hass, entity_id, state):
        prices = state.attributes.get("prices") if state is not None else None
        return isinstance(prices, list) and (not prices or (isinstance(prices[0], dict) and "from" in prices[0]))

    async def read(self, hass, entity_id, state, now):
        rows = _rows(state.attributes.get("prices"), "from", "price", "till", 1.0)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, "EUR", self.label)


class Omie(Source):
    """luuuis/hass_omie: today_hours/tomorrow_hours {tidpunkt: pris} i EUR/MWh."""
    domain, label, kind = "omie", "OMIE", EX_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and isinstance(state.attributes.get("today_hours"), dict)

    async def read(self, hass, entity_id, state, now):
        factor, cur = self._unit(state)
        items = []
        for key in ("today_hours", "tomorrow_hours"):
            part = state.attributes.get(key)
            for t, v in (part.items() if isinstance(part, dict) else []):
                items.append({"start": t, "value": v})
        rows = _rows(items, "start", "value", None, factor if factor is not None else 1 / 1000.0)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, cur or "EUR", self.label)


class OmieOfficial(Source):
    """Home Assistants officiella OMIE: sensorn visar bara nuvarande pris, så AXOS hämtar dagens och morgondagens
    priser med tjänsten omie.get_prices_for_date ({es|pt: [{start, end, price}]}, EUR/kWh utan moms)."""
    domain, label, kind = "omie", "OMIE", EX_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and not isinstance(state.attributes.get("today_hours"), dict)

    async def read(self, hass, entity_id, state, now):
        # Sensorns eget land går före hemmets (en uttryckligen vald spansk sensor i ett portugisiskt hem).
        eid = entity_id.lower()
        if "spain" in eid or "espana" in eid or re.search(r"(^|[._])es([._]|$)", eid):
            country = "es"
        elif "portugal" in eid or re.search(r"(^|[._])pt([._]|$)", eid):
            country = "pt"
        else:
            cc = str(getattr(getattr(hass, "config", None), "country", "") or "").upper()
            country = "pt" if cc == "PT" else "es"
        local = dt_util.as_local(now).date()
        rows = []
        for day in (local, local + timedelta(days=1)):
            try:
                response = await hass.services.async_call("omie", "get_prices_for_date",
                                                          {"date": day.isoformat(), "countries": [country]},
                                                          blocking=True, return_response=True)
            except Exception as err:   # noqa: BLE001 - morgondagen finns först runt 13.30
                _LOGGER.debug("OMIE %s: %s", day, err)
                continue
            items = (response or {}).get(country) if isinstance(response, dict) else None
            key = "price" if isinstance(items, list) and any(isinstance(r, dict) and "price" in r for r in items) else "value"
            rows += _rows(items, "start", key, "end", 1.0)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, "EUR", self.label)


class Pvpc(Source):
    """Home Assistants PVPC (Spanien): price_00h … price_23h och price_next_day_00h … (EUR/kWh).
    PVPC är den reglerade konsumenttariffens energipris: AXOS lägger bara på momsen."""
    domain, label, kind = "pvpc_hourly_pricing", "PVPC (Spanien)", EX_VAT

    def matches(self, hass, entity_id, state):
        return state is not None and "price_00h" in state.attributes

    async def read(self, hass, entity_id, state, now):
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Madrid")
        local = now.astimezone(tz)
        rows = []
        for prefix, day in (("price_", local.date()), ("price_next_day_", local.date() + timedelta(days=1))):
            for hour in range(24):
                for suffix, fold in (("", 0), ("_d", 1)):
                    v = _num(state.attributes.get(f"{prefix}{hour:02d}h{suffix}"))
                    if v is None:
                        continue
                    # Väggklockans timme i Madrid; "02h_d" är den upprepade timmen när sommartiden slutar.
                    local_t = datetime(day.year, day.month, day.day, hour, tzinfo=tz, fold=fold)
                    t = local_t.astimezone(timezone.utc)
                    back = t.astimezone(tz)
                    if back.hour != hour or (fold and back.fold != 1):
                        continue        # timmen finns inte den dagen (sommartiden börjar), eller ingen upprepning

                    rows.append({"start": t.isoformat(), "end": (t + timedelta(hours=1)).isoformat(), "value": v})
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, "EUR", self.label)


class Amber(Source):
    """Home Assistants Amber Electric (Australien): sensorn med prognos för kanalen general, attributet forecasts
    [{start_time, end_time, per_kwh}] i AUD/kWh, hela priset. Säljpriset från kanalen feed_in om den finns."""
    domain, label, kind = "amberelectric", "Amber Electric", ALL_IN

    def matches(self, hass, entity_id, state):
        return state is not None and isinstance(state.attributes.get("forecasts"), list)

    async def read(self, hass, entity_id, state, now):
        rows = _rows(state.attributes.get("forecasts"), "start_time", "per_kwh", "end_time", 1.0)
        today, tomorrow = split_days(rows, now)
        data = PriceData(today, tomorrow, self.kind, "AUD", self.label)
        # Kanalen feed_in (samma enhet): Amber vänder tecknet så att ett positivt värde är det man får betalt.
        feed = entity_id.replace("general", "feed_in")
        fst = hass.states.get(feed) if feed != entity_id else None
        # Bara en feed_in-sensor från samma Amber-integration och samma enhet (inte en annan sensor med liknande namn).
        mine, other = _entry(hass, entity_id), _entry(hass, feed)
        same = (other is not None and getattr(other, "platform", None) == "amberelectric"
                and (mine is None or getattr(mine, "device_id", None) == getattr(other, "device_id", None)))
        if fst is not None and same and isinstance(fst.attributes.get("forecasts"), list):
            sell = _rows(fst.attributes.get("forecasts"), "start_time", "per_kwh", "end_time", 1.0)
            # Samma kvart flera gånger med olika säljpris: det lägsta gäller (försiktigt).
            data.sell_today, data.sell_tomorrow = split_days(sell, now, sell=True)
        return data


def _meter(state: Any, entity_id: str) -> str:
    """En Octopus-mätares identitet: MPAN och serienummer om händelsen har dem, annars entitetens bas."""
    a = state.attributes if state is not None else {}
    ident = "/".join(str(a.get(k)) for k in ("mpan", "serial_number") if a.get(k))
    return ident or re.sub(r"_(current|next|previous)_day_rates$", "", entity_id)


class Octopus(Source):
    """BottlecapDave/HomeAssistant-OctopusEnergy: händelseentiteterna *_current_day_rates och *_next_day_rates med
    rates [{start, end, value_inc_vat}] i GBP/kWh, hela priset. Export från motsvarande *_export_* om den finns."""
    domain, label, kind = "octopus_energy", "Octopus Energy", ALL_IN

    def matches(self, hass, entity_id, state):
        return entity_id.startswith("event.") and "rates" in entity_id and "gas" not in entity_id

    def _rates(self, hass, entity_id):
        st = hass.states.get(entity_id)
        return st.attributes.get("rates") if st is not None else None

    async def read(self, hass, entity_id, state, now):
        uid = str(getattr(_entry(hass, entity_id), "unique_id", "") or "").lower()
        if "gas" in uid:
            raise ValueError("Octopus: den valda händelsen är en gasmätare (enligt dess id), inte el")
        base = re.sub(r"_(current|next|previous)_day_rates$", "", entity_id)
        rows = []
        for which in ("current", "next"):
            rows += _rows(self._rates(hass, f"{base}_{which}_day_rates"), "start", "value_inc_vat", "end", 1.0)
        today, tomorrow = split_days(rows, now)
        data = PriceData(today, tomorrow, self.kind, "GBP", self.label)
        sell: list[dict[str, Any]] = []
        meters: dict[str, list[dict[str, Any]]] = {}
        mine = getattr(_entry(hass, entity_id), "config_entry_id", None)
        for st in hass.states.async_all("event"):
            eid = st.entity_id
            if "_export_" not in eid or not re.search(r"_(current|next)_day_rates$", eid) or "gas" in eid:
                continue
            other = _entry(hass, eid)
            # Bara exporten från samma Octopus-konto (samma integration och post), aldrig ett annat hem eller en
            # annan integration med liknande namn.
            if getattr(other, "platform", None) != "octopus_energy" or getattr(other, "config_entry_id", None) != mine:
                continue
            meters.setdefault(_meter(st, eid), []).extend(
                _rows(st.attributes.get("rates"), "start", "value_inc_vat", "end", 1.0))
        imports = {re.sub(r"_(current|next|previous)_day_rates$", "", st.entity_id)
                   for st in hass.states.async_all("event")
                   if re.search(r"_(current|next)_day_rates$", st.entity_id) and "_export_" not in st.entity_id
                   and "gas" not in st.entity_id and getattr(_entry(hass, st.entity_id), "platform", None) == "octopus_energy"
                   and getattr(_entry(hass, st.entity_id), "config_entry_id", None) == mine}
        if len(imports) > 1 and meters:
            # Flera importmätare (flera hus) på kontot: exportmätaren kan höra till ett annat hus.
            _LOGGER.warning("Octopus: flera importmätare på kontot; exportpriset används inte")
            meters = {}
        if len(meters) > 1:
            # Flera exportmätare på samma konto och ingen koppling till den valda importen: AXOS väljer ingen
            # (såld el räknas som 0) hellre än fel mätares pris.
            _LOGGER.warning("Octopus: flera exportmätare (%s); exportpriset används inte", ", ".join(sorted(meters)))
        elif meters:
            sell = next(iter(meters.values()))
        if sell:
            data.sell_today, data.sell_tomorrow = split_days(sell, now, sell=True)
        return data


class Tibber(Source):
    """Home Assistants Tibber: tjänsten tibber.get_prices ger {prices: {hem: [{start_time, price}]}}. Priset är
    Tibbers totalpris (energi och moms; överföring och energiskatt betalas till nätägaren i Norden)."""
    domain, label, kind = "tibber", "Tibber", INC_VAT

    async def read(self, hass, entity_id, state, now):
        start = dt_util.start_of_local_day(dt_util.as_local(now)) if hasattr(dt_util, "start_of_local_day") else now
        end = start + timedelta(days=2)
        response = await hass.services.async_call(
            "tibber", "get_prices", {"start": start.isoformat(), "end": end.isoformat()},
            blocking=True, return_response=True)
        homes = (response or {}).get("prices") if isinstance(response, dict) else None
        items = []
        if isinstance(homes, dict) and homes:
            # Flera hem: det hem vars namn står som hela ord i sensorns namn (längsta namnet först, så att "Home
            # North" vinner över "Home"). Går det inte att avgöra väljer AXOS inget hem.
            if len(homes) == 1:
                key = next(iter(homes))
            else:
                text = " " + re.sub(r"[^\w]+", " ", " ".join(
                    str(x) for x in (getattr(state, "name", ""), state.attributes.get("friendly_name") if state else "",
                                     entity_id.replace("_", " ")) if x)).lower() + " "
                def norm(k):
                    return re.sub(r"[^\w]+", " ", str(k)).lower().strip()
                hits = [k for k in sorted(homes, key=lambda k: -len(str(k))) if " " + norm(k) + " " in text]
                if len(hits) > 1 and norm(hits[0]) == norm(hits[1]):
                    raise ValueError("Tibber har två hem med samma namn (" + ", ".join(map(str, hits[:2])) + "): "
                                     "döp om ett av dem i Tibber-appen så att AXOS kan skilja dem åt")
                if not hits:
                    raise ValueError("Tibber har flera hem och prissensorns namn säger inte vilket: välj sensorn för "
                                     "rätt hem (den som har hemmets namn)")
                key = hits[0]
            items = homes.get(key) or []
        # Tibbers priser är timpriser eller kvartspriser; en ensam rad räknas som en timme (Tibbers äldre steg).
        rows = _rows(items, "start_time", "price", None, 1.0, timedelta(hours=1))
        today, tomorrow = split_days(rows, now)
        factor, cur = self._unit(state)
        return PriceData(today, tomorrow, self.kind, cur, self.label)


class EnergyZero(Source):
    """Home Assistants EnergyZero (Nederländerna): tjänsten energyzero.get_energy_prices utan moms
    ({prices: [{timestamp, price}]}, EUR/kWh)."""
    domain, label, kind = "energyzero", "EnergyZero", EX_VAT
    service = "get_energy_prices"

    quarter = {"interval": "quarter"}

    async def read(self, hass, entity_id, state, now):
        entry = _entry(hass, entity_id)
        start = dt_util.as_local(now).replace(hour=0, minute=0, second=0, microsecond=0)
        data = {"config_entry": getattr(entry, "config_entry_id", None), "incl_vat": False,
                "start": start.isoformat(), "end": (start + timedelta(days=2)).isoformat()}
        try:
            # Kvartspriser om integrationen har det (nyare Home Assistant), annars timpriser.
            response = await hass.services.async_call(self.domain, self.service, {**data, **self.quarter},
                                                      blocking=True, return_response=True)
        except Exception:   # noqa: BLE001 - äldre version utan kvartsval
            response = await hass.services.async_call(self.domain, self.service, data, blocking=True,
                                                      return_response=True)
        items = (response or {}).get("prices") if isinstance(response, dict) else None
        has_end = isinstance(items, list) and any(isinstance(r, dict) and "end" in r for r in items)
        rows = _rows(items, "start" if has_end else "timestamp", "price", "end" if has_end else None)
        today, tomorrow = split_days(rows, now)
        return PriceData(today, tomorrow, self.kind, "EUR", self.label)


class EasyEnergy(EnergyZero):
    """Home Assistants easyEnergy (Nederländerna): tjänsten easyenergy.get_energy_usage_prices utan moms."""
    domain, label, kind = "easyenergy", "easyEnergy", EX_VAT
    service = "get_energy_usage_prices"
    quarter = {"granularity": "quarter"}


SOURCES: list[Source] = [NordpoolHacs(), EpexSpot(), Entsoe(), EnergiDataService(), FrankEnergie(), Omie(), OmieOfficial(), Pvpc(),
                         Amber(), Octopus(), Tibber(), EnergyZero(), EasyEnergy()]
DOMAINS = {s.domain for s in SOURCES}


def source_for(hass: HomeAssistant, entity_id: str | None) -> Source | None:
    """Källan för en prisentitet (efter integrationen den hör till). None för den officiella Nord Pool-integrationen
    (den har en egen väg) och för okända entiteter."""
    if not entity_id:
        return None
    platform = platform_of(hass, entity_id)
    state = hass.states.get(entity_id)
    for src in SOURCES:
        if src.domain == platform and src.matches(hass, entity_id, state):
            return src
    return None


async def async_read(hass: HomeAssistant, entity_id: str, vat: float, now: datetime) -> PriceData | None:
    """Priser från källan, i spotpris med moms (eller hela priset för "all_in"). None = ingen känd källa."""
    src = source_for(hass, entity_id)
    if src is None:
        return None
    state = hass.states.get(entity_id)
    # Samma metadatakontroll för alla källor: en uttalad enhet och ett valuta-attribut som säger olika valutor
    # vägras, och valutan tas från attributet när enheten saknas.
    _, meta_cur = price_unit(state.attributes if state is not None else {}, src.label) if state is not None \
        else (1.0, None)
    data = await src.read(hass, entity_id, state, now)
    if meta_cur and data.currency and meta_cur != data.currency:
        raise ValueError(f"{src.label}: sensorn säger {meta_cur} men priserna är i {data.currency}")
    if data.currency is None and meta_cur:
        data.currency = meta_cur
    if data.kind == EX_VAT:
        data.today = [{**r, "value": r["value"] * vat} for r in data.today]
        data.tomorrow = [{**r, "value": r["value"] * vat} for r in data.tomorrow]
        data.kind = INC_VAT
    return data


# ---------------------------------------------------------------------------------------------------------------
# Upptäckt: vilka priskällor finns installerade?
# ---------------------------------------------------------------------------------------------------------------
PREFERENCE = ["nordpool", "tibber", "energidataservice", "epex_spot", "entsoe", "octopus_energy", "amberelectric",
              "frank_energie", "energyzero", "easyenergy", "omie", "pvpc_hourly_pricing"]


def discover(hass: HomeAssistant) -> list[tuple[str, str]]:
    """(entitet, källans namn) för alla prisentiteter AXOS kan läsa, bästa först."""
    found = []
    try:
        entities = list(er.async_get(hass).entities.values())
    except Exception:   # noqa: BLE001
        return []
    for entry in entities:
        platform = getattr(entry, "platform", None)
        if platform not in DOMAINS and platform != "nordpool":
            continue
        eid = entry.entity_id
        if getattr(entry, "disabled", False) or not (eid.startswith("sensor.") or eid.startswith("event.")):
            continue
        state = hass.states.get(eid)
        # Gas (eller något annat än el) syns i registrets stabila id eller i enheten, även om entiteten döpts om.
        uid = str(getattr(entry, "unique_id", "") or "").lower()
        uom = str((state.attributes.get("unit_of_measurement") if state is not None else "") or "").lower()
        if "gas" in uid or "m³" in uom or "m3" in uom:
            continue
        if platform == "nordpool":
            from .prices import core_nordpool_entry
            if core_nordpool_entry(hass, eid) is not None:
                rank_name = "current_price" in eid or "current" in str(getattr(entry, "translation_key", ""))
                found.append((PREFERENCE.index("nordpool"), 0 if rank_name else 1, eid, "Nord Pool"))
                continue
        for src in SOURCES:
            if src.domain == platform and src.matches(hass, eid, state):
                if src.domain == "octopus_energy" and ("_export_" in eid or not eid.endswith("current_day_rates")):
                    continue
                if src.domain == "amberelectric" and "feed_in" in eid:
                    continue
                if src.domain == "tibber" and not ("price" in eid or "pris" in eid):
                    continue
                if src.domain in ("energyzero", "easyenergy") and ("gas" in eid or not ("energy" in eid or "elec" in eid)):
                    continue
                if src.domain == "octopus_energy" and "gas" in eid:
                    continue
                found.append((PREFERENCE.index(src.domain), len(eid), eid, src.label))
                break
    return [(eid, label) for *_, eid, label in sorted(found)]
