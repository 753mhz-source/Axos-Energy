"""Rimlighetskontroll av avgifterna. Ren logik. Fångar de vanligaste misstagen, t.ex. öre i stället för kronor."""
from __future__ import annotations

from typing import Any

PER_KWH_KEYS = ("buy_trade_fee_sek_kwh", "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
                "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh")
MAX_PER_KWH = 1.5  # kr/kWh. Över detta är det nästan säkert öre (t.ex. 21,04 i stället för 0,2104).


def check_fees(values: dict[str, Any]) -> str | None:
    """Returnerar en felnyckel (för översättningen) eller None om värdena ser rimliga ut."""
    try:
        vat = float(values.get("vat_multiplier", 1.25))
        per_kwh = [float(values.get(key, 0.0)) for key in PER_KWH_KEYS]
    except (TypeError, ValueError):
        return "implausible_fee"
    import math
    if not math.isfinite(vat) or not all(math.isfinite(v) for v in per_kwh):
        return "implausible_fee"
    if not 1.0 <= vat <= 1.3:
        return "implausible_vat"
    if any(value < 0 or value > MAX_PER_KWH for value in per_kwh):
        return "implausible_fee"
    return None
