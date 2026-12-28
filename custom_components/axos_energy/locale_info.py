"""Det AXOS kan veta om installationen utan att fråga: land, valuta, tidszon, elområde, moms och priskälla.

Allt tas ur Home Assistant (Inställningar → System → Allmänt: land, valuta, tidszon och hemmets position) och ur de
prisintegrationer som redan är installerade. Det som räknas fram är förslag som användaren ser och kan ändra i
installationen; inget av det låses.

Elområdet räknas fram ur hemmets koordinater. Gränserna mellan områdena följer inte breddgrader exakt, så nära en
gräns kan förslaget bli fel: finns en Nord Pool-sensor för ett visst område går den före.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant

# Tidszon → land, när landet inte är inställt i Home Assistant.
TZ_COUNTRY = {
    "Europe/Stockholm": "SE", "Europe/Oslo": "NO", "Europe/Copenhagen": "DK", "Europe/Helsinki": "FI",
    "Europe/Tallinn": "EE", "Europe/Riga": "LV", "Europe/Vilnius": "LT", "Europe/Berlin": "DE",
    "Europe/Amsterdam": "NL", "Europe/Brussels": "BE", "Europe/Luxembourg": "LU", "Europe/Vienna": "AT",
    "Europe/Paris": "FR", "Europe/Madrid": "ES", "Europe/Lisbon": "PT", "Europe/Rome": "IT", "Europe/Warsaw": "PL",
    "Europe/Prague": "CZ", "Europe/Bratislava": "SK", "Europe/Budapest": "HU", "Europe/Ljubljana": "SI",
    "Europe/Zagreb": "HR", "Europe/Bucharest": "RO", "Europe/Sofia": "BG", "Europe/Athens": "GR",
    "Europe/London": "GB", "Europe/Dublin": "IE", "Europe/Zurich": "CH",
    "Australia/Sydney": "AU", "Australia/Melbourne": "AU", "Australia/Brisbane": "AU", "Australia/Adelaide": "AU",
}

# Normal moms på hushållsel 2026 (multiplikator). Några länder har sänkt moms på el (GB 5 %, IE 9 %, IT 10 %,
# GR 6 %, LU 8 %, HR 13 %). Förslag: kontrollera mot elräkningen.
VAT = {
    "SE": 1.25, "NO": 1.25, "DK": 1.25, "FI": 1.255, "EE": 1.24, "LV": 1.21, "LT": 1.21, "DE": 1.19, "NL": 1.21,
    "BE": 1.06, "LU": 1.08, "AT": 1.20, "FR": 1.20, "ES": 1.21, "PT": 1.23, "IT": 1.10, "PL": 1.23, "CZ": 1.21,
    "SK": 1.23, "HU": 1.27, "SI": 1.22, "HR": 1.13, "RO": 1.21, "BG": 1.20, "GR": 1.06, "GB": 1.05, "IE": 1.09,
    "CH": 1.081, "AU": 1.10,
}

# Länder med ett enda elområde (budområde) på elbörsen.
SINGLE_ZONE = {
    "FI": "FI", "EE": "EE", "LV": "LV", "LT": "LT", "DE": "DE-LU", "LU": "DE-LU", "NL": "NL", "BE": "BE", "AT": "AT",
    "FR": "FR", "ES": "ES", "PT": "PT", "PL": "PL", "CZ": "CZ", "SK": "SK", "HU": "HU", "SI": "SI", "HR": "HR",
    "RO": "RO", "BG": "BG", "GR": "GR", "GB": "GB", "IE": "IE", "CH": "CH",
}

# Priskällor som brukar finnas för landet (det som är installerat går alltid först).
SOURCES_BY_COUNTRY = {
    "SE": ["Nord Pool", "Tibber"], "NO": ["Nord Pool", "Tibber"], "DK": ["Energi Data Service", "Nord Pool"],
    "FI": ["Nord Pool", "ENTSO-E"], "DE": ["EPEX Spot", "Tibber", "ENTSO-E"], "AT": ["EPEX Spot", "ENTSO-E"],
    "NL": ["EnergyZero", "easyEnergy", "Frank Energie", "ENTSO-E", "Tibber"], "BE": ["ENTSO-E", "EPEX Spot"],
    "FR": ["EPEX Spot", "ENTSO-E"], "ES": ["OMIE", "PVPC (Spanien)", "ENTSO-E"], "PT": ["OMIE", "ENTSO-E"],
    "GB": ["Octopus Energy"], "AU": ["Amber Electric"],
}


@dataclass
class Locale:
    country: str | None
    currency: str
    time_zone: str | None
    zone: str | None
    vat: float | None
    sources: list[str]
    latitude: float | None = None

    @property
    def swedish(self) -> bool:
        return self.country == "SE"


def bidding_zone(country: str | None, lat: float | None, lon: float | None) -> str | None:
    """Elområdet ur land och koordinater (ett förslag; nära en gräns kan det bli fel)."""
    if not country:
        return None
    if country in SINGLE_ZONE:
        return SINGLE_ZONE[country]
    import math
    try:
        ok = lat is not None and lon is not None and math.isfinite(lat) and math.isfinite(lon) \
            and -90 <= lat <= 90 and -180 <= lon <= 180
    except TypeError:
        ok = False
    if not ok:
        return None         # trasiga koordinater: hellre inget elområde än ett säkert felaktigt
    if country == "SE":
        # Ungefärliga gränser: SE1 norr om Skellefteå, SE2 ned till södra Hälsingland, SE4 söder om Småland.
        if lat >= 65.1:
            return "SE1"
        if lat >= 61.0:
            return "SE2"
        if lat >= 57.2:
            return "SE3"
        return "SE4"
    if country == "DK":
        return "DK1" if lon < 11.0 else "DK2"        # Jylland och Fyn väster om Stora Bält
    if country == "NO":
        if lat >= 65.5:
            return "NO4"
        if lat >= 62.0:
            return "NO3"
        if lon < 6.5 and lat > 59.5:
            return "NO5"
        if lon < 9.8 and lat < 60.2:
            return "NO2"
        if lon < 7.5:
            return "NO5"
        return "NO1"
    if country == "IT":
        if 38.8 < lat < 41.3 and lon < 9.9:
            return "SARD"
        if lat < 38.3 and lon > 12.0:
            return "SICI"
        if lat > 44.2:
            return "NORD"
        if lat > 42.6:
            return "CNOR"
        if lon > 15.6 and lat < 40.2:
            return "CALA"
        if lat > 41.0:
            return "CSUD"
        return "SUD"
    return None


def detect(hass: HomeAssistant) -> Locale:
    cfg = getattr(hass, "config", None)
    country = str(getattr(cfg, "country", "") or "").strip().upper() or None
    tz = getattr(cfg, "time_zone", None)
    if not country and tz in TZ_COUNTRY:
        country = TZ_COUNTRY[tz]
    cur = str(getattr(cfg, "currency", "") or "").strip().upper()
    currency = cur if len(cur) == 3 and cur.isalpha() else "SEK"
    lat, lon = getattr(cfg, "latitude", None), getattr(cfg, "longitude", None)
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        lat = lon = None
    import math
    if lat is not None and not (math.isfinite(lat) and -90 <= lat <= 90):
        lat = None
    return Locale(country, currency, tz, bidding_zone(country, lat, lon), VAT.get(country or ""),
                  SOURCES_BY_COUNTRY.get(country or "", []), lat)


ZONE_RE = None


def _area_of(hass: HomeAssistant, eid: str) -> str | None:
    """Prisområdet en priskälla gäller, om det syns: registrets unika id, attribut, annars entitetens namn."""
    import re
    st = hass.states.get(eid)
    attrs = st.attributes if st is not None else {}
    texts = []
    try:
        from homeassistant.helpers import entity_registry as er
        ent = er.async_get(hass).async_get(eid)
        if ent is not None and ent.unique_id:
            texts.append(str(ent.unique_id))
    except Exception:   # noqa: BLE001
        pass
    # Det stabila registret går före attribut och namn (ett attribut eller namn kan vara fel eller omdöpt).
    try:
        from .prices import core_nordpool_entry
        core = core_nordpool_entry(hass, eid)
        if core and core[1]:
            return str(core[1]).upper()
    except Exception:   # noqa: BLE001
        pass
    for t in texts:
        m = re.search(r"(?<![a-z0-9])(se[1-4]|no[1-5]|dk[12])(?![a-z0-9])", t.lower())
        if m:
            return m.group(1).upper()
    for key in ("region", "area", "market_area", "bidding_zone", "price_area"):
        if attrs.get(key):
            return str(attrs[key]).upper().replace("_", "-")
    texts.append(eid)
    for t in texts:
        m = re.search(r"(?<![a-z0-9])(se[1-4]|no[1-5]|dk[12]|fi|ee|lv|lt|de[-_]?lu|nl|be|fr|at|pl|sys)(?![a-z0-9])",
                      t.lower())
        if m:
            return m.group(1).upper().replace("_", "-").replace("DELU", "DE-LU")
    return None


def pick_price_entity(hass: HomeAssistant, locale: Locale) -> str | None:
    """Den installerade priskälla som passar hemmet bäst: rätt prisområde först, sedan källor som inte tydligt
    gäller ett annat område eller en annan valuta, sist resten (i källornas egen ordning)."""
    from .price_sources import discover
    found = discover(hass)
    if not found:
        return None
    zone = (locale.zone or "").upper().replace("_", "-")

    def rank(item):
        eid = item[0]
        area = _area_of(hass, eid)
        st = hass.states.get(eid)
        cur = str((st.attributes.get("currency") if st is not None else "") or "").upper()
        if st is not None:
            # Enheten och valuta-attributet måste säga samma sak. Säger enheten en annan valuta än attributet
            # räknas sensorn som fel valuta (den skulle ändå vägras när priserna läses).
            from .price_sources import per_kwh_factor as _pkf
            unit_cur = _pkf(st.attributes.get("unit_of_measurement"))[1] or ""
            if unit_cur and cur and unit_cur != cur:
                cur = unit_cur
        if not cur and st is not None:
            from .price_sources import per_kwh_factor
            cur = per_kwh_factor(st.attributes.get("unit_of_measurement"))[1] or ""   # valutan bara i enheten
        wrong_cur = bool(cur and locale.currency and cur != locale.currency)
        if wrong_cur:
            return 3                                        # fel valuta: kan inte användas utan omräkning
        if zone and area == zone:
            return 0
        return 2 if (zone and area and area != zone) else 1
    return min(found, key=lambda item: (rank(item), found.index(item)))[0]


MINOR = {"SEK": "öre", "NOK": "øre", "DKK": "øre", "EUR": "ct", "GBP": "p", "CHF": "Rp", "PLN": "gr", "AUD": "c",
         "USD": "¢", "CZK": "hal", "HUF": "fillér"}


def money_unit(currency: str) -> str:
    """Enheten för pris per kWh i formulären: "kr/kWh" för svenska kronor, annars valutakoden."""
    return "kr/kWh" if currency == "SEK" else f"{currency}/kWh"


# Svensk energiskatt på el, inklusive 25 % moms (Skatteverket: 36,0 öre/kWh 2026; 36,2 öre från 1 jan 2027 och
# föreslaget 36,0 igen från 1 feb 2027). Nedsättningen 9,6 öre/kWh gäller 46 kommuner i norr. Uppdateras i nya
# versioner; användarens eget värde gäller alltid.
SE_ENERGY_TAX_INC_VAT = 0.45
SE_ENERGY_TAX_REDUCED_INC_VAT = 0.33
# Norr om 64:e breddgraden ligger bara kommuner med nedsatt skatt (Norrbotten, Västerbotten, norra Jämtland).
# Mellan 61,5 och 64 finns både och: där visas bara en påminnelse.
SE_REDUCED_SURE_LAT = 64.0
SE_REDUCED_MAYBE_LAT = 61.5


def tax_hint(locale: Locale, language: str | None = "sv") -> str:
    """Kort text till avgiftssidan om energiskatten: vad förslaget bygger på, eller att det saknas."""
    sv = str(language or "").lower().startswith("sv")
    if locale.swedish and locale.currency == "SEK":
        lat = locale.latitude
        if lat is not None and lat >= SE_REDUCED_SURE_LAT:
            return ("Energiskatten är förifylld med den nedsatta nivån för norra Sverige. Kontrollera mot din "
                    "elnätsfaktura." if sv else "Energy tax is prefilled with the reduced rate for northern Sweden. "
                    "Check it against your grid bill.")
        if lat is not None and lat >= SE_REDUCED_MAYBE_LAT:
            return ("Energiskatten är förifylld med den vanliga nivån. I vissa kommuner i norr är den 12 öre lägre "
                    "(inkl. moms): kontrollera mot din elnätsfaktura." if sv else "Energy tax is prefilled with the "
                    "standard rate. Some northern municipalities pay 12 öre less (incl. VAT): check your grid bill.")
        return ("Energiskatten är förifylld med årets nivå. Kontrollera mot din elnätsfaktura." if sv else
                "Energy tax is prefilled with this year's Swedish rate. Check it against your grid bill.")
    return ("Energiskatten är inte förifylld: AXOS vet inte skatten för ditt land eller din valuta. Fyll i den från "
            "elräkningen (0 om den redan ingår i ett annat fält)." if sv else "Energy tax is not prefilled: AXOS "
            "does not know the tax for your country or currency. Enter it from your electricity bill (0 if it is "
            "already included in another field).")


def defaults(locale: Locale) -> dict[str, Any]:
    """Förslag till avgiftssidan. Svensk energiskatt föreslås bara i ett svenskt hem som räknar i kronor; annars 0,
    eftersom AXOS inte vet skatten i andra länder (den beror ofta på nätbolag och avtal)."""
    tax = 0.0
    if locale.swedish and locale.currency == "SEK":
        lat = locale.latitude
        tax = SE_ENERGY_TAX_REDUCED_INC_VAT if lat is not None and lat >= SE_REDUCED_SURE_LAT \
            else SE_ENERGY_TAX_INC_VAT
    return {
        "vat_multiplier": locale.vat if locale.vat is not None else 1.25,
        "energy_tax_inc_vat_sek_kwh": tax,
    }


from .core.money import SEK_PER_UNIT, default_wear, in_currency  # noqa: E402,F401
