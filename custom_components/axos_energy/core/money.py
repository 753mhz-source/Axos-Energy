"""Valutor utan Home Assistant: ungefärligt värde i kronor, för standardvärden och rimlighetsgränser (aldrig för
att räkna om priser)."""
from __future__ import annotations

SEK_PER_UNIT = {"SEK": 1.0, "NOK": 1.0, "DKK": 1.5, "EUR": 11.0, "GBP": 13.0, "CHF": 12.0, "USD": 10.0,
                "AUD": 6.5, "PLN": 2.7, "CZK": 0.45, "HUF": 0.03, "RON": 2.2, "BGN": 5.6, "ISK": 0.075}

ISO_CURRENCIES = {
    "SEK", "NOK", "DKK", "ISK", "EUR", "GBP", "CHF", "PLN", "CZK", "HUF", "RON", "BGN", "HRK", "RSD", "BAM", "MKD",
    "ALL", "TRY", "UAH", "MDL", "GEL", "AMD", "AZN", "BYN", "RUB", "USD", "CAD", "MXN", "BRL", "ARS", "CLP", "COP",
    "PEN", "UYU", "AUD", "NZD", "JPY", "CNY", "HKD", "TWD", "KRW", "SGD", "MYR", "THB", "IDR", "PHP", "VND", "INR",
    "PKR", "BDT", "LKR", "ILS", "AED", "SAR", "QAR", "KWD", "BHD", "OMR", "JOD", "EGP", "MAD", "TND", "ZAR", "NGN",
    "KES", "GHS"}

WEAR_SEK_PER_KWH = 0.25


def in_currency(sek_amount: float, currency: str | None) -> float:
    """Ett belopp angivet i kronor, ungefär uttryckt i valutan. Okänd valuta: oförändrat."""
    rate = SEK_PER_UNIT.get(str(currency or "SEK").upper())
    return sek_amount / rate if rate else sek_amount


def default_wear(currency: str | None) -> float:
    """Standardslitaget i valutan, avrundat till en läsbar siffra."""
    v = in_currency(WEAR_SEK_PER_KWH, currency)
    from math import floor, log10
    if v <= 0:
        return 0.0
    digits = max(0, 1 - int(floor(log10(v))))
    return round(v, digits + 1)


def valid_currency(code) -> str | None:
    """En ISO-valutakod (tre bokstäver som AXOS känner till eller Home Assistant brukar ha), annars None."""
    c = str(code or "").strip().upper()
    if len(c) != 3 or not c.isalpha():
        return None
    return c if c in ISO_CURRENCIES else None


def limit_in(sek_limit: float, currency: str | None) -> float | None:
    """Rimlighetsgräns för ett belopp som i kronor är sek_limit. Gränsen finns för att fånga delvalutan (öre, cent)
    i stället för hela: för valutor värda minst en krona räcker samma tal, för valutor med stora tal (HUF, ISK)
    skalas den upp med god marginal. Okänd eller ingen valuta: ingen övre gräns (det går inte att veta)."""
    rate = SEK_PER_UNIT.get(str(currency or "").upper())
    if rate is None:
        return None
    return sek_limit if rate >= 1 else sek_limit * 3 / rate
