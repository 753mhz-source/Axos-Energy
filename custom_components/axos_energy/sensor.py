"""Plansensorn: vad AXOS vill att batteriet gör just nu."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import AxosCoordinator
from .data import _num


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry,
                            async_add_entities: AddEntitiesCallback) -> None:
    c = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AxosPlanSensor(c, entry), AxosEvStatusSensor(c, entry), AxosComparisonSensor(c, entry),
                        AxosLearnedSensor(c, entry), AxosPeakSensor(c, entry)]
                       + [AxosFlowSensor(c, entry, *spec) for spec in FLOW_SENSORS]
                       + [AxosPriceSensor(c, entry), AxosMonthSensor(c, entry)])


class AxosPriceSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Hela elpriset (spot, moms, avgifter, skatt) just nu, och per kvart för i går, i dag och i morgon (attributet
    prices: [millisekunder, kr/kWh]). Samma pris som planen räknar med."""
    _attr_has_entity_name = True
    _attr_name = "Elpris"
    _attr_icon = "mdi:cash-clock"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_price"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_unit_of_measurement(self) -> str:
        """Valutan från Home Assistant (SEK, EUR, NOK …) per kWh."""
        cur = getattr(getattr(self.hass, "config", None), "currency", None) if self.hass else None
        cur = cur.strip().upper() if isinstance(cur, str) else ""
        return f"{cur if len(cur) == 3 and cur.isalpha() else 'SEK'}/kWh"

    def _rows(self) -> list[list[float]]:
        hist = getattr(self.coordinator, "price_history", None) or {}
        return [[ms, hist[ms]] for ms in sorted(hist)]

    @property
    def native_value(self) -> float | None:
        import time
        now = time.time() * 1000
        rows = [r for r in self._rows() if r[0] <= now]
        return rows[-1][1] if rows else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"prices": self._rows()}


class AxosMonthSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Månadssammanfattning: köpt och såld el, sol, batteri, snittpris och vad AXOS sparat mot Self Use."""
    _attr_has_entity_name = True
    _attr_name = "Månadssammanfattning"
    _attr_icon = "mdi:calendar-month"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_month"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_value(self) -> str | None:
        e = getattr(self.coordinator, "energy", None)
        return e.month if e and e.month else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from .coordinator import CO2_G_PER_KWH
        try:
            months = self.coordinator.month_summary()
        except Exception:   # noqa: BLE001
            months = {}
        return {"months": months, "co2_g_per_kwh": CO2_G_PER_KWH, "co2_source": "IVL, nordisk elmix"}


# (nyckel, namn, enhet, ikon) – husets energiflöden som AXOS räknar själv (core/energy_day.py), för dashboarden.
FLOW_SENSORS = [
    ("solar_kw", "Soleffekt", "kW", "mdi:solar-power"),
    ("load_kw", "Husets effekt", "kW", "mdi:home-lightning-bolt"),
    ("ev_kw", "Laddboxens effekt", "kW", "mdi:ev-station"),
    ("battery_kw", "Batterieffekt", "kW", "mdi:battery-charging"),
    ("grid_kw", "Näteffekt", "kW", "mdi:transmission-tower"),
    ("charge_kw", "Batteriet laddar", "kW", "mdi:battery-arrow-up"),
    ("discharge_kw", "Batteriet laddar ur", "kW", "mdi:battery-arrow-down"),
    ("import_kw", "Köper från nätet", "kW", "mdi:transmission-tower-import"),
    ("export_kw", "Säljer till nätet", "kW", "mdi:transmission-tower-export"),
    ("solar_kwh", "Solproduktion idag", "kWh", "mdi:white-balance-sunny"),
    ("load_kwh", "Förbrukning idag", "kWh", "mdi:home-lightning-bolt"),
    ("import_kwh", "Köpt idag", "kWh", "mdi:transmission-tower-import"),
    ("export_kwh", "Sålt idag", "kWh", "mdi:transmission-tower-export"),
    ("charge_kwh", "Laddat idag", "kWh", "mdi:battery-arrow-up"),
    ("discharge_kwh", "Urladdat idag", "kWh", "mdi:battery-arrow-down"),
    ("self_solar_kwh", "Egen solel idag", "kWh", "mdi:leaf"),
    ("buy_sek", "Nätkostnad idag", "SEK", "mdi:cash-minus"),
    ("buy_sek_month", "Nätkostnad månad", "SEK", "mdi:cash-minus"),
    ("sell_sek", "Exportintäkt idag", "SEK", "mdi:cash-plus"),
    ("sell_sek_month", "Exportintäkt månad", "SEK", "mdi:cash-plus"),
    ("avg_price", "Snittpris idag", "SEK/kWh", "mdi:cash"),
]


class AxosFlowSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Ett av husets energiflöden. Visar "okänt" hellre än en gissning (till exempel innan AXOS lärt sig vilket
    tecken batteriets effektsensor har)."""
    _attr_has_entity_name = True

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry, key: str, name: str, unit: str,
                 icon: str) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{entry.entry_id}_flow_{key}"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}
        self._attr_native_unit_of_measurement = unit
        if unit.startswith("SEK"):
            # Beloppen räknas i Home Assistants valuta (SEK är bara platshållaren i listan).
            cur = str(getattr(getattr(coordinator.hass, "config", None), "currency", "") or "SEK").strip().upper()
            self._attr_native_unit_of_measurement = unit.replace("SEK", cur if len(cur) == 3 else "SEK", 1)
            unit = unit.replace("SEK", "MONEY", 1)
        if unit == "kW":
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.POWER, SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 2
        elif unit == "kWh":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING      # nollställs vid midnatt
            self._attr_suggested_display_precision = 2
        elif unit == "MONEY":
            self._attr_device_class, self._attr_state_class = SensorDeviceClass.MONETARY, SensorStateClass.TOTAL
            self._attr_suggested_display_precision = 2
        else:
            self._attr_suggested_display_precision = 2

    @property
    def native_value(self) -> float | None:
        e = getattr(self.coordinator, "energy", None)
        if e is None:
            return None
        k = self._key
        b, g = e.battery_kw, e.grid_kw
        if k in ("solar_kw", "load_kw", "ev_kw"):
            v = getattr(e, k, None)
        elif k == "battery_kw":
            v = b
        elif k == "grid_kw":
            v = g
        elif k == "charge_kw":
            v = None if b is None else max(0.0, -b)
        elif k == "discharge_kw":
            v = None if b is None else max(0.0, b)
        elif k == "import_kw":
            v = None if g is None else max(0.0, g)
        elif k == "export_kw":
            v = None if g is None else max(0.0, -g)
        elif k == "avg_price":
            v = e.average_buy_price()
        elif k.endswith("_month"):
            v = e.this_month.get(k[:-6])
        else:
            v = e.today.get(k)
        return round(v, 4) if v is not None else None

    @property
    def last_reset(self):
        """Kronorna nollställs varje dygn (eller månad), så att statistiken räknar varje period för sig."""
        if self._key not in ("buy_sek", "sell_sek", "buy_sek_month", "sell_sek_month"):
            return None
        from homeassistant.util import dt as dt_util
        start = dt_util.start_of_local_day()
        return start.replace(day=1) if self._key.endswith("_month") else start


class AxosPlanSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Batteriplan"
    _attr_icon = "mdi:brain"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_plan"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def _decision(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        return data["optimizer"]["current_decision"] if data else None

    @property
    def native_value(self) -> str | None:
        decision = self._decision
        return decision["axos_mode"] if decision else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        decision, data = self._decision, self.coordinator.data
        if not decision:
            return {}
        optimizer = data["optimizer"]
        return {
            "shadow_mode": not self.coordinator.control_on,
            "planned_start": decision["start"],
            "axos_mode": decision["axos_mode"],
            "axos_power_kw": decision["axos_power_kw"],
            "action": decision["action"],
            "battery_power_kw": decision["battery_power_kw"],
            "grid_import_kw": decision["grid_import_kw"],
            "grid_export_kw": decision["grid_export_kw"],
            "soc_end_pct": decision["soc_end_pct"],
            "buy_price_sek_kwh": decision["buy_price_sek_kwh"],
            "horizon_slots": optimizer["horizon_slots"],
            "solver": optimizer.get("solver"),
            "generated_at": data["generated_at"],
            # Vad planen bygger på (etapp 2b): historik och prognoser.
            "history_source": self.coordinator.history_source,
            "load_forecast_quality": data["assumptions"]["load_forecast_quality"],
            "load_history_samples": data["assumptions"]["load_history_samples"],
            "solar_forecast_quality": data["assumptions"]["solar_forecast_quality"],
            "solar_samples_usable": data["assumptions"]["solar_samples_usable"],
            "solar_forecast_raw_kwh": data["assumptions"]["solar_forecast_raw_kwh"],
            "solar_forecast_used_kwh": data["assumptions"]["solar_forecast_used_kwh"],
            # Billaddning: planen för bilen (tom om kunden inte bett om något).
            "ev_status": optimizer.get("ev_status"),
            "ev_planned_kwh": (optimizer.get("ev") or {}).get("planned_kwh"),
            "ev_unmet_kwh": (optimizer.get("ev") or {}).get("unmet_kwh"),
            "ev_now_kw": decision.get("ev_kw", 0.0),
            "ev_source": self.coordinator.ev_source,
            "ev_target_pct": self.coordinator.ev_target_used,
            "ev_ready_by": self.coordinator.ev_ready_by.isoformat() if self.coordinator.ev_ready_by else None,
            "ev_car_soc_pct": self.coordinator.ev_car_soc,
            "ev_need_kwh": round(self.coordinator.ev_effective_need, 2),
            "ev_slots": [f"{s['start']}|{s['ev_kw']}" for s in optimizer["plan"] if s.get("ev_kw", 0) > 0.01],
            # Anläggningsmodellen: vad AXOS har lärt sig om just den här anläggningen.
            **self.coordinator.model.attributes(),
            # Hela planen, för visning: start|läge|effekt|import|export|nivå efter|köppris (kr/kWh).
            "slots": [
                f"{s['start']}|{s['axos_mode']}|{s['axos_power_kw']}|{s['grid_import_kw']}"
                f"|{s['grid_export_kw']}|{s['soc_end_pct']}|{s.get('buy_price_sek_kwh', '')}"
                for s in optimizer["plan"]
            ],
        }


class AxosEvStatusSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Klartext om bilen: planeras den att bli full, och hinner den? Visar TYDLIGT när den inte planeras."""
    _attr_has_entity_name = True
    _attr_name = "Billaddning"
    _attr_icon = "mdi:ev-station"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_ev_status"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    def _summary(self) -> dict[str, Any]:
        from datetime import datetime as _dt
        return self.coordinator.ev_summary(_dt.now().astimezone())

    @property
    def native_value(self) -> str:
        return self._summary()["state"] or "okänd"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c, summary = self.coordinator, self._summary()
        return {"förklaring": summary["reason"], "problem": summary["problem"], "bilens_nivå_pct": c.ev_car_soc,
                "målnivå_pct": c.ev_target_used, "klar_senast": c.ev_ready_by.isoformat() if c.ev_ready_by else None,
                "behov_kwh": round(c.ev_effective_need, 1), "källa": c.ev_source,
                "axos_styr_laddboxen": c.ev_charger is not None, "bilar": self._cars()}

    def _cars(self) -> list[dict[str, Any]]:
        """Alla bilar AXOS känner till, med nivå och om det är den som laddas nu (för dashboarden)."""
        c, active = self.coordinator, self.coordinator.active_car()
        cars = []
        for car in c.ev_cars():
            soc = _num(self.hass, car["soc_entity"])
            cars.append({"namn": car["name"], "nivå_pct": round(soc, 1) if soc is not None and 0 <= soc <= 100 else None,
                         "batteri_kwh": car["battery_kwh"], "vald": car["index"] == active["index"]})
        return cars


class AxosComparisonSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Vilken batteristyrning hade varit billigast med just ditt hus? Simulerat, samma förutsättningar för alla."""
    _attr_has_entity_name = True
    _attr_name = "Jämförelse"
    _attr_icon = "mdi:scale-balance"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_comparison"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    def _names(self) -> dict[str, str]:
        return {"no_battery": "Utan batteri", "self_use": "Self Use", "axos": "AXOS",
                "other": self.coordinator.comparison_other_name(), "actual": (str(self.coordinator.conf.get("compare_actual_name") or "").strip() or "Verkligt utfall")}

    def _summary(self) -> dict[str, Any]:
        from datetime import datetime as _dt
        c = self.coordinator
        return c.comparison.summary(_dt.now().astimezone(), c.comparison_params(), c.comparison_other_on)

    @property
    def native_value(self) -> str:
        total = self._summary()["windows"]["total"]
        return self._names()[total["cheapest"]] if total["cheapest"] else "samlar data"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        summary = self._summary()
        return {"names": self._names(), "started_at": summary["started_at"], "windows": summary["windows"],
                "days": summary.get("days", {}),
                "other_enabled": self.coordinator.comparison_other_on,
                "other_entity": self.coordinator.comparison_other()[0], "other_source": self.coordinator.comparison_other()[1],
                "note": "Simulering med samma hus, elpris och batterimodell för alla system. Justerat värde tar hänsyn till batteriets nivå."}


class AxosLearnedSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """ALLT AXOS har lärt sig, med varje enskild mätning. Inget är dolt: det som sparas visas här."""
    _attr_has_entity_name = True
    _attr_name = "Inlärda värden"
    _attr_icon = "mdi:book-open-variant"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_learned"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    def _report(self) -> dict[str, Any]:
        from datetime import datetime as _dt
        c = self.coordinator
        report = c.model.learned_report(_dt.now().astimezone())
        a = (c.data or {}).get("assumptions") or {}
        report["sol"] = {
            "kvalitet": a.get("solar_forecast_quality"),
            "historik_dagar": a.get("solar_history_days"),
            "sparade_matpunkter": a.get("solar_samples_stored"),
            "anvandbara_matpunkter": a.get("solar_samples_usable"),
            "prognos_ratt_kwh": a.get("solar_forecast_raw_kwh"),
            "prognos_anvand_kwh": a.get("solar_forecast_used_kwh"),
            "korrigering_medel": a.get("solar_correction_factor_avg"),
            "korrigering_min": a.get("solar_correction_factor_min"),
            "korrigering_max": a.get("solar_correction_factor_max"),
            "sakerhet_medel": a.get("solar_confidence_avg"),
        }
        report["forbrukning"] = {
            "kvalitet": a.get("load_forecast_quality"),
            "historik_dagar": a.get("load_history_days"),
            "matpunkter": a.get("load_history_samples"),
            "metod": a.get("load_method"),
            "prognos_kwh": a.get("load_forecast_kwh"),
            "kalla": c.history_source,
        }
        return report

    @property
    def native_value(self) -> str:
        report = self._report()
        learning = report["batteri"]["status"] == "lär" or report["verkningsgrad"]["status"] == "lär"
        return "lär sig" if learning else "mätt"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._report()


class AxosPeakSensor(CoordinatorEntity[AxosCoordinator], SensorEntity):
    """Effektavgiften: snittet av månadens räknade toppar, och allt AXOS vet om dem."""
    _attr_has_entity_name = True
    _attr_name = "Effekttoppar"
    _attr_icon = "mdi:chart-bell-curve-cumulative"
    _attr_native_unit_of_measurement = "kW"

    def __init__(self, coordinator: AxosCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_peaks"
        self._attr_device_info = {"identifiers": {(DOMAIN, entry.entry_id)}, "name": "AXOS"}

    @property
    def native_value(self) -> float | None:
        c = self.coordinator
        return round(c.peak.average_kw(), 2) if c.peak.rules.enabled else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        from datetime import datetime as _dt
        c, now = self.coordinator, _dt.now().astimezone()
        r, t = c.peak.rules, c.peak
        if not r.enabled:
            return {"på": False}
        plan = ((c.data or {}).get("optimizer") or {}).get("peak") or {}
        today = (plan.get("days") or {}).get(now.date().isoformat()) or {}
        current = t.period_avg_so_far()
        return {
            "på": True,
            "toppar": [{"kw": p["kw"], "när": p["at"]} for p in t.top()],
            "antal_toppar": r.count,
            "tröskel_kw": round(t.threshold_kw(), 2),
            "egen_maxnivå_kw": r.target_kw or None,
            "pris_kr_per_kw": r.price(now.month),
            "avgift_hittills_kr": t.fee_so_far(now.month),
            "räknas_nu": r.weight(now) > 0,
            "pågående_period_kw": round(current, 2) if current is not None else None,
            "gräns_nu_kw": c.peak_guard.limit_kw,
            "planerad_topp_idag_kw": today.get("planned_peak_kw"),
            "mätning": c.peak_source,
            "regler": (f"snitt av {r.count} toppar, " + ("en per dygn, " if r.one_per_day else "")
                       + ("vardagar " if r.weekdays_only else "alla dagar ") + f"kl {r.start_h:02d}-{r.end_h:02d}"
                       + (f", natten räknas till {r.night_factor:.0%}" if r.night_factor < 1 else "")
                       + (", per kvart" if r.period_min == 15 else ", per timme")),
        }
