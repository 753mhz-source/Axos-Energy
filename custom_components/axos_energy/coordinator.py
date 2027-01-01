"""Räknar planen: hämtar data från HA, kör planeraren, håller senaste planen."""
from __future__ import annotations

import math
import asyncio
import logging
from datetime import datetime, time as dtime, timedelta
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import migrate
from .const import (CONF_PRICE_ENTITY, CONF_CAPACITY, CONF_CAPACITY_DETECTED, CONF_MAX_POWER, CONF_MAX_POWER_DETECTED, CONF_EV_ENTITY, CONF_LOAD_ENTITY, CONF_QUIET_END, CONF_QUIET_HOURS,
                    CONF_QUIET_START, CONF_SOLAR_ENTITY, DEFAULT_SCAN_MINUTES, DOMAIN)
from .controller import AxosController, plan_age_s, Report
from .alerts import async_alert
from .prices import CorePriceSource, core_nordpool_entry
from .core import ev_cars, ev_settings
from .ev_charge import (DEADLINE_MARGIN_MIN, best_block_start, target_hold, required_hours, NEED_BUFFER, POWER_FACTOR, EvChargerControl, decide, next_ready_by,
                        slack_needed)
from .model_runtime import ModelRuntime, find_battery_power, power_kw
from .core import planner
from .core.ev_protect import EvConfig, EvProtector
from .core.comparison import ComparisonEngine
from .core import comparison
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .drivers.foxess_cloud import CloudClient, FoxessCloudDriver
from .drivers.generic_entities import GenericConfig, GenericEntitiesDriver
from .drivers.foxess_modbus import FoxessModbusDriver, FoxessModbusEntities
from .const import (CONF_GEN_CHARGE, CONF_GEN_FEEDIN, CONF_GEN_HOLD, CONF_GEN_MINSOC, CONF_GEN_MODE, CONF_GEN_NORMAL,
                    CONF_GEN_POWER, INVERTER_GENERIC)
from .const import CONF_EV_ONE_BLOCK, CONF_API_KEY, CONF_SERIAL, INVERTER_FOXESS_CLOUD, INVERTER_FOXESS_MODBUS, CONF_INVERTER, CONF_EV_PROTECT, CONF_EV_THRESHOLD_KW, CONF_SOC_ENTITY
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.storage import Store
from .core.power_learn import resolve_start_kw
from .core.charge_watch import NOT_CHARGING, OK, ChargeWatch
from .core.fuse_guard import FuseGuard
from .core.install_check import InstallCheck
from .core.energy_day import BatterySign, EnergyDay

CO2_G_PER_KWH = 59     # IVL, nordisk elmix (g CO2e per kWh): visas i månadssammanfattningen
from .ev_current import EvCurrentControl, target_amps
from .drivers.brands import BRANDS, make_brand_driver
from .core.peak import PeakGuard, PeakRules, PeakTracker, plan_input
from .const import CONF_PEAK_GRID_ENTITY


def _zoneinfo(name: str | None):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(name) if name else None
    except Exception:   # noqa: BLE001
        return None
from .const import CONF_PHASE_CURRENTS, CONF_PHASE_POWERS, CONF_SOLAR_ENTITY
from .const import (CONF_EV_BATTERY_KWH, CONF_EV_SOC_ENTITY, EV_CHARGE_EFFICIENCY, CONF_EV_MAX_KW, CONF_EV_SWITCH_ENTITY, EV_DEFAULT_MAX_KW, CONF_BATTERY_TYPE, CONF_BATTERY_POWER_ENTITY, CONF_CHARGED_ENTITY, CONF_DISCHARGED_ENTITY, CONF_POWER_CALIBRATE,
                    CONF_TEMP_ENTITY)
from .validate import battery_type_note, MAX_C_RATE, MAX_POWER_KW, sanitize_cfg
from .data import _kw, _num, build_live_input
from homeassistant.components import persistent_notification
from .history import async_load_history
from .solar import OpenMeteoSource, async_solar_watts, observation

_LOGGER = logging.getLogger(__name__)

SHADOW_RECOMMENDED_DAYS = 7


class AxosCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, name=DOMAIN, config_entry=entry,
            update_interval=timedelta(minutes=DEFAULT_SCAN_MINUTES),
        )
        self.entry = entry
        self._core_prices = CorePriceSource(hass)
        self.ev_soc_suspect = False
        self._no_solar_told = False
        self._open_meteo = OpenMeteoSource(hass)
        self._probe: dict[str, Any] | None = None
        self._probe_last: datetime | None = None
        self.last_mode: str | None = None
        self.history_source = "saknas"
        self._solar_state = Path(hass.config.path(".storage", "axos_solar_state.json"))
        conf = self.conf
        configured = float(conf.get(CONF_CAPACITY) or 0)
        nominal = configured or float(conf.get(CONF_CAPACITY_DETECTED) or 0)
        self.model = ModelRuntime(
            hass, entry.entry_id, nominal_kwh=nominal, auto=configured <= 0,
            charge_eff=float(conf.get("charge_efficiency", 0.95)),
            discharge_eff=float(conf.get("discharge_efficiency", 0.95)))
        self.ev_need_kwh = 0.0                              # kundens behov: så mycket ska bilen ladda
        self.ev_ready = dtime(7, 0)                         # kundens standard klar-tid
        self.ev_target_pct = 80.0                           # standardmål, procent
        self.ev_floor_pct = 30.0                            # under denna nivå laddas bilen direkt (0 = av)
        self.ev_charge_now_since: datetime | None = None    # "Ladda direkt": ingen paus förrän målet nåtts
        self.ev_once_pct = 0.0                              # engångsmål (0 = inget)
        self.ev_once_ready: datetime | None = None          # engångsmålets klar-tid
        self.ev_source = "av"
        self.ev_car_index = 0                               # vald bil när flera bilar delar laddboxen
        self.ev_charger: EvChargerControl | None = None     # finns bara medan billaddningsstyrningen är på
        self._last_ev_tick: datetime | None = None
        self._ev_on_since: datetime | None = None
        self.ev_not_charging = False
        self.ev_control_reason = ""
        self._ev_release_retry = None                       # laddboxen kunde inte slås på igen när styrningen stängdes av
        self._release_retry: AxosController | None = None   # gav upp men växelriktaren är inte släppt än
        self._gave_up_alerted = False
        self.charge_watch = ChargeWatch()   # laddar batteriet verkligen när AXOS sagt till?
        self.control_refused: str | None = None   # varför Styr batteriet senast nekades (None = inte nekad)
        self._conflict_alerted = False      # något annat ändrar växelriktaren
        self.fuse_guard = FuseGuard()       # belastningsskydd för huvudsäkringen
        self._fuse_lost_told = False
        self.install_check = InstallCheck()
        self.ev_current: EvCurrentControl | None = None
        self._ev_current_req = None
        self._ev_fuse_pause = None
        self._ev_fuse_calm = None
        self._install_store = Store(hass, 1, f"axos_energy_install_check_{entry.entry_id}")
        self.energy = EnergyDay()
        self.battery_sign = BatterySign()
        self._energy_store = Store(hass, 1, f"axos_energy_energy_day_{entry.entry_id}")
        self._energy_saved: datetime | None = None
        self._grid_signed = False
        self._flow_pairs: dict[str, tuple[str, str] | None] | None = None
        self._fuse_partial_told = False
        self._tick_lock = asyncio.Lock()    # en styrrunda i taget, även när belastningsskyddet väcker en extra
        self._fuse_fast_at: datetime | None = None
        # Effektavgift: månadens toppar (sparas), och realtidsvakten som håller den pågående timmen under gränsen.
        self.peak = PeakTracker(PeakRules.from_conf(conf))
        self.peak_guard = PeakGuard()
        self.peak_source = "saknas"
        self._peak_store = Store(hass, 1, f"axos_energy_peaks_{entry.entry_id}")
        self._peak_saved: datetime | None = None
        self._peak_no_meter_told = False
        self._soc_live = False                              # bilens nivå har ändrats under en laddning AXOS sett
        self._target_hold = False                           # AXOS har pausat laddningen för att bilen nått målet
        self._block_started = False                         # ett sammanhängande block har börjat: pausa aldrig mer
        self._block_start: datetime | None = None
        self._ev_alert_date = None
        self.controller: AxosController | None = None      # finns bara medan styrningen är på
        self.control_listeners: list = []
        self.comparison = ComparisonEngine()                # jämförelsen mellan olika batteristyrningar (simulerad)
        self._comparison_store = Store(hass, 1, f"axos_energy_comparison_{entry.entry_id}")
        self._comparison_saved: datetime | None = None

    async def async_load_comparison(self) -> None:
        try:
            self.comparison = ComparisonEngine(await self._comparison_store.async_load())
            self.comparison.set_currency(getattr(self.hass.config, "currency", None))
        except Exception as err:   # noqa: BLE001 - trasig sparfil: börja om, jämförelsen är inte kritisk
            _LOGGER.warning("Jämförelsens sparade data gick inte att läsa, börjar om: %s", err)
            self.comparison = ComparisonEngine()

    async def async_load_peaks(self) -> None:
        try:
            self.peak.load(await self._peak_store.async_load())
        except Exception as err:   # noqa: BLE001 - trasig sparfil: börja om
            _LOGGER.warning("Effekttopparnas sparade data gick inte att läsa, börjar om: %s", err)
        try:
            self.install_check = InstallCheck.from_dict(await self._install_store.async_load())
        except Exception:   # noqa: BLE001
            self.install_check = InstallCheck()
        try:
            saved = await self._energy_store.async_load() or {}
            self.energy = EnergyDay.from_dict(saved.get("energy"))
            self.energy.set_currency(str(getattr(self.hass.config, "currency", "") or "").upper() or None)
            self.battery_sign = BatterySign.from_dict(saved.get("sign"))
            self._grid_signed = bool(saved.get("grid_signed", False))
            self._tax_reminded = saved.get("tax_reminded")
        except Exception:   # noqa: BLE001 - trasig sparfil: börja om
            self.energy, self.battery_sign = EnergyDay(), BatterySign()

    async def async_save_energy(self, force: bool = False) -> None:
        now = dt_util.utcnow()
        if not force and self._energy_saved and (now - self._energy_saved).total_seconds() < 600:
            return
        self._energy_saved = now
        await self._energy_store.async_save({"energy": self.energy.to_dict(), "sign": self.battery_sign.to_dict(),
                                             "grid_signed": self._grid_signed, "tax_reminded": getattr(self, "_tax_reminded", None)})

    def _find_flow_pairs(self) -> dict[str, tuple[str, str] | None]:
        """Växelriktare som har separata sensorer för laddning/urladdning och köp/sälj (till exempel FoxESS:
        battery_charge och battery_discharge, grid_consumption och feed_in). Båda i paret ska ha samma början och
        visa effekt (W eller kW). Då behövs ingen gissning om tecken."""
        from homeassistant.helpers import entity_registry as er
        wanted = (self.conf or {}).get("brand_device") or None     # växelriktaren som kunden valde
        try:
            reg = er.async_get(self.hass)
        except Exception:   # noqa: BLE001 - utan register: ingen enhet att jämföra med
            reg = None

        def device(eid: str) -> str | None:
            entry = reg.async_get(eid) if reg is not None else None
            return getattr(entry, "device_id", None)

        def pair(first: str, second: str) -> tuple[str, str] | None:
            found = []
            for st in self.hass.states.async_all("sensor"):
                eid = st.entity_id
                unit = str(st.attributes.get("unit_of_measurement") or "").lower()
                if eid.endswith("_" + first) and unit in ("w", "kw"):
                    other = eid[: -len(first)] + second
                    o = self.hass.states.get(other)
                    if o is not None and str(o.attributes.get("unit_of_measurement") or "").lower() in ("w", "kw"):
                        found.append((eid, other))
            if wanted:
                # Bara den valda växelriktarens sensorer (aldrig en annans).
                mine = [p for p in found if device(p[0]) == wanted and device(p[1]) == wanted]
                return mine[0] if mine else None
            if len(found) == 1 and device(found[0][0]) != device(found[0][1]):
                return None                                    # paret hör till två olika enheter: inget par
            return found[0] if len(found) == 1 else None      # flera växelriktare och ingen vald: gissa inte
        return {"battery": pair("battery_charge", "battery_discharge"), "grid": pair("grid_consumption", "feed_in")}

    def month_summary(self) -> dict[str, Any]:
        """Månadssammanfattning för dashboarden: det som verkligen hände (AXOS egen energiräkning) och vad AXOS
        sparade mot Self Use (jämförelsen, samma hus och priser)."""
        days = (getattr(self, "comparison", None) and self.comparison.state.get("days")) or {}
        out = {}
        for month, m in self.energy.all_months().items():
            imp, buy, sell = m.get("import_kwh", 0.0), m.get("buy_sek", 0.0), m.get("sell_sek", 0.0)
            priced = m.get("import_priced_kwh", imp)     # bara köp med känt pris räknas i snittpriset
            saving = None
            month_days = [d for k, d in days.items() if k.startswith(month)]
            if month_days:
                def net(name: str) -> float:
                    tot = 0.0
                    for d in month_days:
                        r = d.get("t", {}).get(name, {})
                        tot += r.get("buy_sek", 0.0) - r.get("sell_sek", 0.0) + r.get("deg_sek", 0.0)
                    return tot
                saving = round(net("self_use") - net("axos"), 2)
            out[month] = {
                "measured_hours": m.get("hours", 0.0), "avg_paid_sek_kwh": round(buy / priced, 3) if priced > 0.05 else None,
                # Hur stor del av köpt el som hade ett känt pris (1 = allt). Under 1 är kostnaden en underskattning.
                "price_coverage": round(min(1.0, priced / imp), 3) if imp > 0.001 else None,
                "net_cost_sek": round(buy - sell, 2), "saving_vs_self_use_sek": saving,
                "import_kwh": round(imp, 2), "export_kwh": round(m.get("export_kwh", 0.0), 2),
                "sell_revenue_sek": round(sell, 2), "solar_kwh": round(m.get("solar_kwh", 0.0), 2),
                "solar_self_used_kwh": round(m.get("self_solar_kwh", 0.0), 2),
                "battery_charged_kwh": round(m.get("charge_kwh", 0.0), 2),
                "battery_discharged_kwh": round(m.get("discharge_kwh", 0.0), 2),
                "co2_avoided_kg": round(m.get("solar_kwh", 0.0) * CO2_G_PER_KWH / 1000, 1),
            }
        return out

    def note_prices(self) -> None:
        """Kom ihåg dygnets fulla köppris per kvart (från planerna), så att dashboarden kan visa hela dygnet."""
        plan = ((self.data or {}).get("optimizer") or {}).get("plan") or []
        hist = getattr(self, "price_history", None)
        if hist is None:
            hist = self.price_history = {}
        # Prishistoriken gäller en valuta (före 4.0 kronor). Byts valutan glöms den gamla.
        cur = str(getattr(getattr(getattr(self, "hass", None), "config", None), "currency", "") or "").upper() or None
        if cur and (getattr(self, "_price_history_cur", None) or "SEK") != cur:
            hist.clear()
        if cur:
            self._price_history_cur = cur
        plan_cur = (self.data or {}).get("currency")
        if cur and plan_cur and plan_cur != cur:
            plan = []                   # en plan räknad i den gamla valutan ger inga priser i den nya
        for slot in plan:
            try:
                ms = int(datetime.fromisoformat(str(slot["start"])).timestamp() * 1000)
                hist[ms] = round(float(slot["buy_price_sek_kwh"]), 4)
            except (KeyError, TypeError, ValueError):
                continue
        # Kvartar som planen inte har (det som redan passerat i dag, till exempel efter en omstart): samma köppris
        # räknat ur spotpriset med samma avgifter som planen använder.
        spot = getattr(self, "_spot_quarters", None) or {}
        # Spotpriserna gäller den valuta de hämtades i (märks när de hämtas; omärkta är från före 4.0, i kronor).
        spot_cur = getattr(self, "_spot_quarters_cur", None) or "SEK"
        if cur and (spot_cur != cur or (plan_cur and plan_cur != cur)):
            spot = {}
        if spot:
            try:
                cfg = {**planner.DEFAULTS, **self._planner_cfg()}
                for row in [*(spot.get("today") or []), *(spot.get("tomorrow") or [])]:
                    ms = int(datetime.fromisoformat(str(row["start"])).timestamp() * 1000)
                    if ms not in hist:
                        hist[ms] = round(planner.buy_price(float(row["value"]), cfg), 4)
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        start = dt_util.start_of_local_day() - timedelta(days=1)
        cut = int(start.timestamp() * 1000)
        for ms in [k for k in hist if k < cut]:
            del hist[ms]

    async def _energy_tick(self, now: datetime) -> None:
        """Husets energiflöden varje minut: batteriets och nätets effekt med rätt tecken, och dygnets och månadens
        energi och kostnad (för dashboarden). Körs även i skuggläge."""
        conf, hass = self.conf, self.hass
        # Hemmets valuta kan ändras medan AXOS kör: då nollas sparade belopp i stället för att blandas.
        self.energy.set_currency(str(getattr(getattr(hass, "config", None), "currency", "") or "").upper() or None)
        self.note_prices()
        if self._flow_pairs is None:
            self._flow_pairs = self._find_flow_pairs()
        solar = _kw(hass, conf.get(CONF_SOLAR_ENTITY)) if conf.get(CONF_SOLAR_ENTITY) else None
        load = _kw(hass, conf.get(CONF_LOAD_ENTITY))
        soc = _num(hass, conf.get(CONF_SOC_ENTITY))
        battery = None
        bp = self._flow_pairs.get("battery")
        if bp:
            c, d = _kw(hass, bp[0]), _kw(hass, bp[1])
            if c is not None and d is not None:
                battery = abs(d) - abs(c)
        if battery is None:
            raw = _kw(hass, self.model.battery_power_entity())
            self.battery_sign.feed(now.timestamp(), raw, soc)
            battery = self.battery_sign.signed_discharge(raw)
        grid = None
        gp = self._flow_pairs.get("grid")
        if gp:
            i, e = _kw(hass, gp[0]), _kw(hass, gp[1])
            if i is not None and e is not None:
                grid = abs(i) - abs(e)
        if grid is None and conf.get(CONF_PEAK_GRID_ENTITY):
            g = _kw(hass, conf.get(CONF_PEAK_GRID_ENTITY))
            if g is not None and g < -0.05:
                self._grid_signed = True
            # En mätare som visar köp är alltid rätt när den visar köp. Visar den noll kan det vara en mätare som bara
            # räknar köp medan huset säljer: då används balansen, tills mätaren en gång visat försäljning (minus).
            if g is not None and (self._grid_signed or battery is None or g > 0.05):
                grid = g
        # Saknar den inställda solsensorn värde går nätet inte att räkna ut ur balansen (solen kan vara vad som helst).
        # Ett orimligt värde (över 150 kW för ett hus) räknas som saknat.
        solar_missing = bool(conf.get(CONF_SOLAR_ENTITY)) and (solar is None or not abs(solar) <= 150.0)
        ev = _kw(hass, conf.get(CONF_EV_ENTITY)) if conf.get(CONF_EV_ENTITY) else None
        self.energy.ev_kw = max(0.0, ev) if ev is not None else None
        from .controller import current_decision
        decision = current_decision(self.data, now) or {}               # kvarten som pågår just nu
        # Priserna gäller valutan planen räknades i (före 4.0 kronor). Efter ett valutabyte bokförs ingen kostnad
        # förrän en plan i den nya valutan finns; energin (kWh) räknas ändå.
        home_cur = str(getattr(getattr(hass, "config", None), "currency", "") or "").upper() or None
        plan_cur = (self.data or {}).get("currency")      # varje plan märks med sin valuta (se _async_update_data)
        same_cur = not home_cur or plan_cur is None or plan_cur == home_cur
        hist_ok = not home_cur or (getattr(self, "_price_history_cur", None) or "SEK") == home_cur
        buy, sell = (decision.get("buy_price_sek_kwh"), decision.get("sell_price_sek_kwh")) if same_cur else (None, None)
        if buy is None and hist_ok:
            # Ingen plan just nu (till exempel ett fel i planeraren): priset för kvarten är ändå känt sedan förut.
            try:
                q = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
                buy = (getattr(self, "price_history", None) or {}).get(int(q.timestamp() * 1000))
            except (TypeError, ValueError, AttributeError):
                buy = None
        self.energy.feed(dt_util.as_local(now), solar_kw=solar, load_kw=load, battery_kw=battery, grid_kw=grid,
                         buy_price=float(buy) if buy is not None else None,
                         sell_price=float(sell) if sell is not None else None, infer_grid=not solar_missing)
        await self.async_save_energy()
        self.async_update_listeners()

    @property
    def english(self) -> bool:
        """Notiserna följer Home Assistants språk: svenska på svenska, annars engelska."""
        return not str(getattr(self.hass.config, "language", "sv") or "sv").lower().startswith("sv")

    def _tr(self, sv: str, en: str) -> str:
        return en if self.english else sv

    async def _install_tick(self, now: datetime) -> None:
        """Kontroll efter installationen: samla ett dygn, säg sedan till om något ser fel ut (en gång)."""
        chk, conf = self.install_check, self.conf
        if chk.done:
            return
        price = self.hass.states.get(conf.get(CONF_PRICE_ENTITY) or "")
        try:
            value = float(price.state) if price is not None else None
            price_ok = value is not None and value == value and abs(value) < 1e6     # bara en riktig, ändlig siffra
        except (TypeError, ValueError):
            price_ok = False
        now = dt_util.as_local(now)
        # Solprognosen för just nu (W per tidpunkt från Forecast.Solar / Open-Meteo), så att "ingen sol fast prognosen
        # väntade sol" kan upptäckas.
        data = self.data or {}
        forecast_kw = data.get("solar_forecast_now_kw")
        watts = getattr(self, "_solar_watts", None) or (data.get("solar_forecast") or {}).get("watts") or {}
        if forecast_kw is None and watts:
            best = None
            for key, value in watts.items():
                when = dt_util.parse_datetime(str(key))
                if when is None:
                    continue
                age = (now - when).total_seconds()
                if 0 <= age <= 3600 and (best is None or age < best[0]):
                    best = (age, value)
            if best is not None:
                try:
                    forecast_kw = float(best[1]) / 1000
                except (TypeError, ValueError):
                    forecast_kw = None
        chk.feed(now, soc=_num(self.hass, conf.get(CONF_SOC_ENTITY)), load_kw=_kw(self.hass, conf.get(CONF_LOAD_ENTITY)),
                 solar_kw=_kw(self.hass, conf.get(CONF_SOLAR_ENTITY)) if conf.get(CONF_SOLAR_ENTITY) else None,
                 price_ok=price_ok, forecast_kw=forecast_kw)
        if chk.due(now):
            chk.done = True
            en = self.english
            persistent_notification.async_create(self.hass, chk.message(en), title="AXOS: " + (
                                                 "check after installation" if en else "kontroll efter installationen"),
                                                 notification_id="axos_energy_install_check")
            await self._install_store.async_save(chk.to_dict())
        elif chk.samples % 10 == 1:
            await self._install_store.async_save(chk.to_dict())

    async def async_save_peaks(self, force: bool = False) -> None:
        now = datetime.now().astimezone()
        if not force and self._peak_saved and (now - self._peak_saved).total_seconds() < 300:
            return
        self._peak_saved = now
        await self._peak_store.async_save(self.peak.to_dict())

    def _grid_import_kw(self) -> float | None:
        """Nätets effekt just nu (köp, kW). Vald sensor går först, annars summan av effekten per fas."""
        conf = self.conf
        chosen = conf.get(CONF_PEAK_GRID_ENTITY)
        if chosen:
            self.peak_source = "vald sensor"
            value = _kw(self.hass, chosen)
            return None if value is None else max(0.0, value)
        phases = [e for e in (conf.get(CONF_PHASE_POWERS) or []) if e]
        if phases:
            values = [_kw(self.hass, e) for e in phases]
            if all(v is not None for v in values):
                self.peak_source = "effekt per fas"
                return max(0.0, sum(values))
            return None
        self.peak_source = "saknas"
        return None

    async def _peak_tick(self, now: datetime) -> None:
        """Effektavgiften: mät nätets effekt, håll koll på månadens toppar och ge styrningen ett tak."""
        rules = PeakRules.from_conf(self.conf)
        self.peak.rules = rules
        now = dt_util.as_local(now)      # Home Assistants tidszon: datorns egen klocka kan gå i UTC
        ctrl = self.controller
        if not rules.enabled:
            if ctrl:
                ctrl.peak_cap_kw, ctrl.house_over_peak, ctrl.peak_limit_kw = None, False, None
            return
        grid = self._grid_import_kw()
        if grid is None and not self._peak_no_meter_told:
            self._peak_no_meter_told = True
            persistent_notification.async_create(
                self.hass,
                self._tr("Effektavgiften är på, men AXOS hittar ingen mätning av nätets effekt. Utan den kan AXOS inte "
                         "hålla koll på månadens toppar, bara planera efter prognosen. Välj sensorn för nätets effekt (köp) "
                         "under AXOS → Konfigurera, eller effekten per fas från elmätaren.",
                         "The peak fee is on, but AXOS finds no measurement of grid power. Without it AXOS can't track the "
                         "month's peaks, only plan from the forecast. Choose the grid power (import) sensor under AXOS → "
                         "Configure, or the meter's power per phase."),
                title=self._tr("AXOS: effektavgift", "AXOS: peak fee"), notification_id="axos_energy_peak_no_meter")
        self.peak.record(now, grid)
        await self.async_save_peaks()
        if not ctrl:
            return
        battery_ac = 0.0
        seen = getattr(self, "_battery_ac_seen", None)     # säkringsskyddets mätning i samma runda: färsk, med riktning
        if seen is not None:
            # + = laddning som AXOS beställt (den ersätts av den nya), − = urladdning (försvinner när batteriet laddar,
            # så husets köp blir större än nätet visar nu).
            battery_ac = seen
        elif ctrl.report.action == "grid_charge":
            dc = power_kw(self.hass, self.model.battery_power_entity())
            eff = self.model.power.efficiency if self.model.power else 0.95
            battery_ac = (dc / eff) if dc is not None else (ctrl.fuse_cap_kw or ctrl.driver.max_power_kw)
        house = None if grid is None else max(0.0, grid - battery_ac)
        peak_plan = ((self.data or {}).get("optimizer") or {}).get("peak") or {}
        key = rules.period_start(now)
        periods = peak_plan.get("periods") or {}
        planned = periods.get(key.isoformat())
        if planned is None:
            for k, v in periods.items():                    # samma ögonblick skrivet i en annan tidszon
                try:
                    if type(key).fromisoformat(str(k)) == key:
                        planned = v
                        break
                except (TypeError, ValueError):
                    continue
        self.peak_guard.update(now, rules, self.peak, house_import_kw=house, planned_kw=planned)
        ctrl.peak_cap_kw = self.peak_guard.cap_kw
        ctrl.house_over_peak = self.peak_guard.over
        ctrl.peak_limit_kw = self.peak_guard.limit_kw

    async def async_save_comparison(self, force: bool = False) -> None:
        now = datetime.now().astimezone()
        if not force and (not self.comparison.dirty or (self._comparison_saved and (now - self._comparison_saved).total_seconds() < 300)):
            return
        self._comparison_saved = now
        self.comparison.dirty = False
        await self._comparison_store.async_save(self.comparison.state)

    # Kända sensorer där EMHASS publicerar batteriplanen (positivt = urladdning, i W). Hittas någon finns EMHASS i huset.
    EMHASS_SENSORS = ("sensor.p_batt_forecast", "sensor.p_batt_forecast_battery0")
    OTHER_FRESH_S = 90 * 60

    async def async_reset_comparison(self) -> None:
        """Knappen "Nollställ jämförelse": rensar bara jämförelsen, inget av det AXOS har lärt sig."""
        self.comparison.reset()
        await self.async_save_comparison(force=True)
        _LOGGER.info("AXOS: jämförelsen nollställdes")
        self.async_update_listeners()

    def comparison_other(self) -> tuple[str | None, str]:
        """Vilken sensor jämförelsen använder för ett annat system: (entitet, hur vi fick den). Inställd går före upptäckt."""
        chosen = self.conf.get("compare_other_entity")
        if chosen:
            return str(chosen), "vald av dig"
        cmp_state = getattr(getattr(self, "comparison", None), "state", None)
        for entity_id in self.EMHASS_SENSORS:
            st = self.hass.states.get(entity_id)
            if st is not None and str(st.attributes.get("unit_of_measurement", "")).strip().lower() in ("w", "kw"):
                if isinstance(cmp_state, dict) and cmp_state.get("other_seen") != entity_id:
                    cmp_state["other_seen"] = entity_id          # kom ihåg: syns även när sensorn tillfälligt saknas
                    self.comparison.dirty = True
                return entity_id, "hittad automatiskt"
        # EMHASS sensorer finns inte förrän EMHASS har publicerat sin plan, till exempel strax efter en omstart av
        # Home Assistant. Har EMHASS hittats tidigare ligger raden kvar (minuterna utan värde räknas inte för EMHASS)
        # i stället för att försvinna ur jämförelsen.
        seen = cmp_state.get("other_seen") if isinstance(cmp_state, dict) else None
        if seen in self.EMHASS_SENSORS:
            return seen, "hittad automatiskt"
        return None, ""

    @property
    def comparison_other_on(self) -> bool:
        return self.comparison_other()[0] is not None

    def comparison_other_name(self) -> str:
        name = str(self.conf.get("compare_other_name") or "").strip()
        if name:
            return name
        entity_id, how = self.comparison_other()
        return "EMHASS" if how == "hittad automatiskt" else "Annat system"

    def _other_power_kw(self, now: datetime) -> float | None:
        """Det andra systemets önskade batterieffekt i kW (+ = urladdning), eller None om det inte har något färskt värde.

        Först sensorns eget värde (det en automation skulle läsa), om det är färskt. Annars systemets schema för just nu.
        Aldrig en gissning: saknas båda räknas minuten inte alls för det systemet.
        """
        entity_id, _ = self.comparison_other()
        st = self.hass.states.get(entity_id) if entity_id else None
        if st is None:
            return None
        unit = str(st.attributes.get("unit_of_measurement", "")).strip().lower()
        scale = 0.001 if unit == "w" else 1.0
        value = None
        touched = max(st.last_updated, getattr(st, "last_reported", st.last_updated))
        if (now - touched).total_seconds() <= self.OTHER_FRESH_S:
            value = _kw(self.hass, entity_id)
        if value is None:
            raw = comparison.scheduled_value(st.attributes.get("battery_scheduled_power"), now)
            value = raw * scale if raw is not None else None
        if value is not None and not self.conf.get("compare_other_positive_discharge", True):
            value = -value
        return value

    def comparison_params(self) -> dict[str, float]:
        cfg = {**planner.DEFAULTS, **self._planner_cfg()}
        return {"capacity_kwh": cfg["battery_capacity_kwh"], "soc_min_pct": cfg["soc_min_pct"],
                "soc_max_pct": cfg["soc_max_pct"], "max_power_kw": cfg["max_battery_power_kw"],
                "charge_eff": cfg["charge_efficiency"], "discharge_eff": cfg["discharge_efficiency"],
                "degradation_sek_kwh": cfg["degradation_sek_per_kwh"]}

    def _current_prices(self, now: datetime) -> tuple[float | None, float | None]:
        """Köp- och säljpris för kvarten vi är i, ur planen (samma avgifter som planeringen)."""
        for slot in ((self.data or {}).get("optimizer") or {}).get("plan", []):
            try:
                start = datetime.fromisoformat(str(slot["start"]))
                if start.tzinfo is None:
                    start = start.replace(tzinfo=now.tzinfo)
                if start <= now < start + timedelta(minutes=15):
                    return float(slot["buy_price_sek_kwh"]), float(slot["sell_price_sek_kwh"])
            except (KeyError, TypeError, ValueError):
                continue
        return None, None

    def _comparison_tick(self, now: datetime) -> None:
        conf = self.conf
        # Byter Home Assistant valuta medan AXOS kör börjar jämförelsen om direkt (ingen omstart behövs).
        if hasattr(self.comparison, "set_currency"):
            self.comparison.set_currency(getattr(getattr(self.hass, "config", None), "currency", None))
        # Samma kvart som styrningen faktiskt använder just nu (inte planens första kvart, som kan ha passerat).
        opt = (self.data or {}).get("optimizer") or {}
        decision = opt.get("current_decision") or {}
        for slot in opt.get("plan") or []:
            try:
                start = type(now).fromisoformat(str(slot["start"])).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            if start <= now.timestamp() < start + 900:
                decision = slot
                break
        solar_now = _kw(self.hass, conf.get(CONF_SOLAR_ENTITY)) if conf.get(CONF_SOLAR_ENTITY) else None
        if conf.get(CONF_SOLAR_ENTITY) and (solar_now is None or not abs(solar_now) <= 150.0):
            return              # solsensorn saknar värde: minuten går inte att jämföra (solen kan vara vad som helst)
        buy, sell = self._current_prices(now)
        home_cur = str(getattr(getattr(self.hass, "config", None), "currency", "") or "").upper() or None
        plan_cur = (self.data or {}).get("currency")
        if home_cur and plan_cur and plan_cur != home_cur:
            buy = sell = None           # planen räknades i en annan valuta: minuten jämförs inte
        other_on = self.comparison_other_on
        other_kw = self._other_power_kw(now) if other_on else None
        # Verkligt utfall: nätets och batteriets effekt från energiräkningen, bara om den mätts den senaste tiden.
        energy = getattr(self, "energy", None)
        seen = getattr(energy, "last_t", None)
        fresh = seen is not None and abs(now.timestamp() - seen) <= 180
        actual_grid = getattr(energy, "grid_kw", None) if fresh else None
        actual_battery = getattr(energy, "battery_kw", None) if fresh else None
        counted = self.comparison.tick(
            now, load_kw=_kw(self.hass, conf.get(CONF_LOAD_ENTITY)), solar_kw=solar_now,
            buy=buy, sell=sell, mode=str(decision.get("axos_mode") or ""), power_kw=decision.get("axos_power_kw") or 0.0,
            plan_age_s=plan_age_s((self.data or {}).get("generated_at"), now), real_soc=_num(self.hass, conf.get(CONF_SOC_ENTITY)),
            p=self.comparison_params(), other_kw=other_kw, other_on=other_on,
            actual_grid_kw=actual_grid, actual_battery_kw=actual_battery)
        if counted:
            self.async_update_listeners()

    @property
    def control_on(self) -> bool:
        return self.controller is not None

    @property
    def control_report(self) -> Report | None:
        return self.controller.report if self.controller else None

    def _refusal(self) -> str | None:
        """Varför styrningen inte får slås på just nu (på svenska, så att användaren förstår), annars None."""
        conf = self.conf
        heos = migrate.heos_is_controlling(self.hass)
        if heos:
            return (f"HEOS styr fortfarande batteriet ({heos}). Stäng av Styr batteriet i HEOS först, så att två "
                    "system aldrig styr samma växelriktare samtidigt.")
        if conf.get(CONF_INVERTER) == INVERTER_FOXESS_CLOUD:
            if not conf.get(CONF_API_KEY) or not conf.get(CONF_SERIAL):
                return "API-nyckel eller serienummer för FoxESS Cloud saknas. Ändra under Konfigurera."
            return self._plan_refusal()
        if conf.get(CONF_INVERTER) in BRANDS:
            probe = make_brand_driver(conf[CONF_INVERTER], self.hass, self.entry.entry_id, min_soc_pct=10,
                                      max_soc_pct=90, max_power_kw=1.0, device_id=conf.get("brand_device"))
            missing = probe.missing()
            if missing:
                return (f"{probe.brand}: växelriktarens styrentiteter saknas eller är otillgängliga: "
                        + ", ".join(missing) + f". Kontrollera att integrationen {probe.integration} är installerad.")
            return self._plan_refusal()
        if conf.get(CONF_INVERTER) == INVERTER_GENERIC:
            names = [x for x in (conf.get(CONF_GEN_MODE), conf.get(CONF_GEN_POWER), conf.get(CONF_GEN_MINSOC)) if x]
            missing = [n for n in names if (st := self.hass.states.get(n)) is None or st.state in ("unknown", "unavailable")]
            if missing:
                return "Växelriktarens styrentiteter saknas eller är otillgängliga: " + ", ".join(missing)
            return self._plan_refusal()
        e = FoxessModbusEntities()
        names = (e.work_mode, e.force_charge_power, e.min_soc_on_grid, e.max_discharge_current)
        missing = []
        for entity_id in names:
            st = self.hass.states.get(entity_id)
            if st is None or st.state in ("unknown", "unavailable"):
                missing.append(entity_id)
        if missing:
            return "Växelriktarens styrentiteter saknas eller är otillgängliga: " + ", ".join(missing)
        return self._plan_refusal()

    def _plan_refusal(self) -> str | None:
        if not self.data:
            return "Det finns ingen plan än."
        age = plan_age_s(self.data.get("generated_at"), datetime.now().astimezone())
        if age is None or age > 20 * 60:
            return "Planen är för gammal. Vänta tills nästa plan har räknats."
        return None

    def ev_request(self, now: datetime) -> dict[str, Any]:
        """Vad bilen ska ha och när. Engångsmål (t.ex. 100 % till 16:00) går före standardmålet (t.ex. 80 % till 07:00).

        Behovet i kWh räknas från bilens batterinivå om kunden har gett AXOS den (sensor och batteristorlek). Annars
        gäller kundens egen kWh-siffra. Vet AXOS inget om bilens nivå och finns ingen kWh-siffra planerar den ingenting.
        """
        # Ett passerat engångsmål är förbrukat
        if self.ev_once_ready is not None and self.ev_once_ready <= now:
            self.ev_once_pct, self.ev_once_ready = 0.0, None
        once = self.ev_once_pct > 0 and self.ev_once_ready is not None
        target = self.ev_once_pct if once else self.ev_target_pct
        ready = self.ev_once_ready if once else ev_settings.ready_by(now, self.ev_ready, ev_settings.weekend_time(self.conf))
        need, self.ev_source, self.ev_car_soc = 0.0, "av", None
        car = self.active_car()
        cap = car["battery_kwh"]
        soc = _num(self.hass, car["soc_entity"])
        st_car = self.hass.states.get(car["soc_entity"] or "")
        unit = str(st_car.attributes.get("unit_of_measurement", "")).strip() if st_car else ""
        if unit not in ("%", ""):
            soc = None            # t.ex. kWh eller km: inte en nivå i procent, och får aldrig läsas som det
        elif unit == "" and soc is not None and 0 < soc < 1:
            soc = None            # utan enhet och mellan 0 och 1: troligen en andel (0,55 = 55 %), alltså inte att gissa
        if self.ev_soc_suspect:
            soc = None            # sensorn ändras inte medan bilen laddar: fel sensor, lita inte på den
        if soc is not None and 0 <= soc <= 100 and cap > 0:
            self.ev_car_soc = soc
            need = max(0.0, (target - soc) / 100 * cap / EV_CHARGE_EFFICIENCY)
            self.ev_source = ("engångsmål" if once else "standardmål") + " från bilens nivå"
        elif self.ev_need_kwh > 0:
            need = self.ev_need_kwh
            self.ev_source = "kWh angivet för hand"
        elif self.ev_soc_suspect:
            self.ev_source = "bilens nivå ändras inte medan bilen laddar (fel sensor?)"
        elif car["soc_entity"] and cap > 0:
            self.ev_source = "bilens nivå är okänd just nu"
        self.ev_effective_need = need
        self.ev_ready_by = ready
        self.ev_target_used = target
        # Planeraren får säkerhetsmarginaler: lite mer energi, lägre effekt och tidigare klar-tid än kunden angett.
        return {"need_kwh": need * NEED_BUFFER, "max_kw": self.ev_max_kw() * POWER_FACTOR,
                "ready_by": (ready - timedelta(minutes=ev_settings.margin_minutes(self.conf))).isoformat(),
                "rules": ev_settings.rules(self.conf, self.hass.config.time_zone)}

    def _ev_commitment(self) -> bool:
        """Har kunden bett AXOS ta ansvar för bilen? Då ska brister i bilplaneringen sägas högt."""
        return bool(self.ev_charger or any(c["soc_entity"] or c["battery_kwh"] > 0 for c in self.ev_cars())
                    or self.ev_need_kwh > 0)

    def ev_summary(self, now: datetime) -> dict[str, Any]:
        """Klartext om bilen: planeras den att bli laddad, och hinner den? (state, skäl, problem)"""
        plan = (self.data or {}).get("optimizer") or {}
        status = plan.get("ev_status")
        ev = plan.get("ev") or {}
        commit = self._ev_commitment()
        need, ready = self.ev_effective_need, self.ev_ready_by
        out = {"state": "", "reason": "", "problem": False, "commitment": commit}
        if self.ev_charger is not None and self.ev_charger.vanished_while_paused:
            out.update(state="LADDBOXEN FÖRSVANN UNDER PAUS", problem=True, reason=(
                "Laddboxens brytare är inte tillgänglig medan AXOS hade pausat laddningen. Bilen laddar troligen inte nu. "
                "Kontrollera laddboxen, eller starta laddningen i laddboxens egen app."))
        elif self.ev_not_charging:
            out.update(state="BILEN LADDAR INTE", problem=True, reason=(
                "Laddningen ska vara igång men bilen drar ingen effekt. Är bilen inkopplad och är laddboxen påslagen?"))
        elif need <= 0.05 and self.ev_source.startswith(("standardmål", "engångsmål")):
            held = " AXOS har pausat laddningen tills nivån sjunker eller elen blir billig nog för extra laddning." if self._target_hold else ""
            out.update(state="Bilen är redan på målet", reason=f"Bilens nivå {self.ev_car_soc:g} % räcker för målet {self.ev_target_used:g} %." + held)
        elif need <= 0.05:
            reason = ("AXOS kan inte läsa bilens batterinivå just nu." if "okänd" in self.ev_source else
                      "AXOS vet inte hur mycket bilen behöver. Ange bilens batterinivå (sensor och batteristorlek) "
                      "eller fyll i kWh för hand.")
            out.update(state="INGEN LADDNING PLANERAD AV AXOS", reason=reason + " Laddboxen laddar som vanligt, men AXOS planerar och pausar ingenting.",
                       problem=commit)
        elif status == "planerad" and ev.get("unmet_kwh", 0) > 0.5:
            out.update(state="VARNING: BILEN HINNER INTE BLI FULL", problem=True, reason=(
                f"Det saknas ca {ev['unmet_kwh']:.0f} kWh till klar-tiden {ready:%H:%M}. Starta laddningen nu eller flytta klar-tiden. "
                "AXOS laddar så mycket det går."))
        elif status == "planerad":
            slots = [x for x in plan.get("plan", []) if x.get("ev_kw", 0) > 0.01]
            first = slots[0]["start"][11:16] if slots else "?"
            avoided = any(x.get("ev_avoid") for x in slots)
            out.update(state=f"Planerad: klar {ready:%H:%M}", reason=(
                f"Laddar från ca {first}, målet {self.ev_target_used:g} % (källa: {self.ev_source}). "
                + ("Delar av laddningen ligger utanför dina önskemål om pris eller tid, eftersom bilen annars inte hinner bli klar. "
                   if avoided else "")
                + (self.ev_control_reason if self.ev_charger else "Laddboxen styrs inte av AXOS: den laddar som vanligt.")))
        else:
            out.update(state="AXOS styr inte laddningen just nu", reason=(
                f"Plan för bilen saknas ({status}). Laddboxen laddar som vanligt och AXOS pausar ingenting. "
                f"Klar-tid {ready:%H:%M}." if ready else f"Plan för bilen saknas ({status})."))
        return out

    ev_car_soc: float | None = None
    ev_effective_need: float = 0.0
    ev_ready_by: datetime | None = None
    ev_target_used: float = 0.0

    def _charge_now_active(self, now: datetime) -> bool:
        since = self.ev_charge_now_since
        if since is None:
            return False
        if (now - since).total_seconds() > 12 * 3600 or self.ev_effective_need <= 0.05:
            self.ev_charge_now_since = None            # klart (målet nått) eller för länge sedan: släpp
            return False
        return True

    async def async_set_charge_now(self, on: bool) -> None:
        self.ev_charge_now_since = datetime.now().astimezone() if on else None
        self.async_update_listeners()
        if on:
            await self.async_control_tick()

    async def async_set_ev_floor(self, pct: float) -> None:
        self.ev_floor_pct = min(100.0, max(0.0, pct)) if pct == pct else 0.0
        await self.async_request_refresh()

    async def async_set_ev_target(self, pct: float) -> None:
        self.ev_target_pct = min(100.0, max(0.0, pct)) if pct == pct else 80.0
        await self.async_request_refresh()

    async def async_set_ev_once(self, pct: float | None = None, ready: datetime | None = None) -> None:
        if pct is not None:
            self.ev_once_pct = min(100.0, max(0.0, pct)) if pct == pct else 0.0
        if ready is not None:
            self.ev_once_ready = ready
        await self.async_request_refresh()

    def ev_cars(self) -> list[dict[str, Any]]:
        return ev_cars.cars(self.conf)

    def active_car(self) -> dict[str, Any]:
        return ev_cars.pick(self.ev_cars(), self.ev_car_index)

    async def async_set_ev_car(self, name: str) -> None:
        """Byt bil (t.ex. din eller partnerns). Allt som hör till bilens nivå börjar om, laddboxen rörs inte."""
        car = ev_cars.by_name(self.ev_cars(), name)
        if car is None:
            raise ServiceValidationError(f"Okänd bil: {name}")
        if car["index"] != self.ev_car_index:
            self.ev_car_index = car["index"]
            self._probe, self._probe_last, self.ev_soc_suspect = None, None, False
            self._soc_live, self._target_hold = False, False
            self._block_started, self._block_start = False, None
            self.async_update_listeners()
            await self.async_request_refresh()

    def ev_max_kw(self) -> float:
        """Laddeffekt: kundens värde, annars det AXOS lärt sig av bilens laddningar, annars 3,7 kW."""
        configured = self.active_car()["max_kw"]
        if configured > 0:
            return configured
        learned = self.model.ev.profiles
        return max(learned) if learned else EV_DEFAULT_MAX_KW

    async def async_set_ev_need(self, kwh: float) -> None:
        self.ev_need_kwh = min(300.0, max(0.0, kwh)) if kwh == kwh else 0.0
        await self.async_request_refresh()

    async def async_set_ev_ready(self, ready: dtime) -> None:
        self.ev_ready = ready
        await self.async_request_refresh()

    def _ev_refusal(self) -> str | None:
        if not self.conf.get(CONF_EV_SWITCH_ENTITY):
            return ("Välj laddboxens på/av-brytare under Inställningar, Enheter och tjänster, AXOS Energy, Konfigurera. "
                    "Utan den kan AXOS visa planen för bilen men inte styra laddningen.")
        st = self.hass.states.get(self.conf[CONF_EV_SWITCH_ENTITY])
        if st is None or st.state in ("unknown", "unavailable"):
            return "Laddboxens brytare finns inte eller är otillgänglig just nu."
        return None

    async def async_set_ev_control(self, on: bool) -> None:
        if not on:
            current = getattr(self, "ev_current", None)
            self._ev_fuse_pause = None
            if current is not None:
                try:
                    await current.release()
                    if current.paused_switch:
                        await current.resume_switch()
                except Exception:   # noqa: BLE001 - laddströmmen får inte stoppa att laddboxen släpps
                    pass
                # Lyckades det inte försöker nästa minut igen (_ev_current_tick släpper när den är avstängd).
            if self.ev_charger:
                charger, self.ev_charger = self.ev_charger, None
                try:
                    await charger.release()
                except Exception:   # noqa: BLE001 - laddboxens integration kastade fel: försök igen senare
                    pass
                if charger.we_turned_off:
                    # Laddboxen kunde inte slås på igen (t.ex. otillgänglig): försök igen tills den syns på.
                    self._ev_release_retry = charger
                self.async_update_listeners()
            return
        if self.ev_charger:
            return
        reason = self._ev_refusal()
        if reason:
            raise ServiceValidationError(reason)        # nekat: ett väntande släpp av laddboxen ligger kvar
        self._ev_release_retry = None
        charger = EvChargerControl(self.hass, self.conf[CONF_EV_SWITCH_ENTITY],
                                   Store(self.hass, 1, f"axos_energy_ev_charger_{self.entry.entry_id}"))
        await charger.async_load()
        self.ev_charger = charger
        await self.async_control_tick()
        self.async_update_listeners()

    async def _probe_ev_soc(self, now: datetime, ev_kw: float | None) -> None:
        """Ändras bilens nivå aldrig fast bilen laddar? Då är det troligen fel sensor (t.ex. 12 V-batteriet)."""
        entity = self.active_car()["soc_entity"]
        if not entity or ev_kw is None:
            return
        soc = _num(self.hass, entity)
        last, self._probe_last = self._probe_last, now
        if soc is None or ev_kw < 0.5 or last is None:
            if ev_kw is not None and ev_kw < 0.1 and self._probe is not None and (
                    now - self._probe["last_charge"]).total_seconds() > 600:
                self._probe = None                                   # ny laddning börjar om från början
                if not self._target_hold:
                    self._soc_live = False
            return
        hours = min(120.0, (now - last).total_seconds()) / 3600
        if self._probe is None:
            self._probe = {"soc0": soc, "kwh": 0.0, "last_charge": now}
        self._probe["kwh"] += ev_kw * hours
        self._probe["last_charge"] = now
        if abs(soc - self._probe["soc0"]) >= 1.0:
            self._soc_live = True
            if self.ev_soc_suspect:
                self.ev_soc_suspect = False
                self.async_update_listeners()
            self._probe = {"soc0": soc, "kwh": 0.0, "last_charge": now}
        elif not self.ev_soc_suspect and self._probe["kwh"] >= 3.0:
            self.ev_soc_suspect = True
            self.async_update_listeners()
            await async_alert(
                self.hass, self.conf, "AXOS: bilens nivå ändras inte",
                "Bilen har laddat flera kWh men sensorn du valt för bilens batterinivå har inte ändrats. Det är troligen fel "
                "sensor, t.ex. 12 V-batteriet (hos Kia och Hyundai ska du välja EV Battery Level). AXOS litar inte på den "
                "just nu och bilen laddas som vanligt. Byt sensor under Konfigurera.", "axos_energy_ev_soc_suspect")

    async def _ev_tick(self, now: datetime, ev_kw: float | None) -> None:
        """Räkna ner behovet med det som faktiskt laddats, och styr laddboxen efter planen."""
        last = self._last_ev_tick
        # Klockan kan ställas bakåt (inte sommartid, som är samma ögonblick): tid som redan räknats räknas aldrig igen,
        # och ett bakåthopp ökar aldrig behovet. Den senaste tiden behålls tills klockan passerat den igen.
        if last is None or now > last:
            self._last_ev_tick = now
        if ev_kw is not None and ev_kw > 0.1 and last is not None and now > last and self.ev_need_kwh > 0:
            hours = min(120.0, (now - last).total_seconds()) / 3600
            self.ev_need_kwh = max(0.0, self.ev_need_kwh - ev_kw * hours)
            if self.ev_need_kwh < 0.1:
                self.ev_need_kwh = 0.0
            self.async_update_listeners()
        await self._probe_ev_soc(now, ev_kw)
        charger = self.ev_charger
        self._ev_current_req = ("free", ev_kw)
        if not charger:
            return

        async def low_first(reason: str) -> bool:
            """Säkerhetslagret för påslag. Innan AXOS slår på en laddbox som AXOS själv slagit av (vilken väg i koden
            det än sker): ingen säkringspaus får pågå, och minsta ström ska vara inskriven och synas i laddboxen.
            Returnerar False om det inte är så än (då väntar påslaget, och minsta ström skrivs igen)."""
            sw = self.hass.states.get(charger.entity_id)
            if not charger.we_turned_off or (sw is not None and sw.state == "on"):
                return True
            ctl = self._ev_current_ctl() if hasattr(self, "ev_current") else None
            if ctl is None or ctl.mode() is None:
                return True
            if getattr(self, "_ev_fuse_pause", None) is not None:
                return False
            low = min(ctl.min_a, ctl.max_a)
            await ctl.update(int(low), "minsta ström innan laddboxen slås på")
            actual = ctl.actual()
            ok = (actual is not None and actual <= low + 0.5) if ctl.mode() == "entity" else ctl.sent == int(low)
            if not ok:
                self.ev_control_reason = "väntar på att laddboxen visar minsta ström innan den slås på (" + reason + ")"
                self._ev_current_req = ("on", ev_kw)
            return ok
        charger.before_on = low_first            # alla vägar som slår på laddboxen går genom samma kontroll
        self.ev_request(now)
        if self._ev_fuse_pause_check(now, ev_kw):
            # Säkringspausen går före planen: laddboxen hålls av (stoppet upprepas om laddboxen inte lydde), även om
            # planen blivit gammal eller vill ladda. Laddströmmen (som körs efter säkringsskyddet) släpper pausen.
            reason = "pausad: huvudsäkringen räcker inte för bilens minsta laddström just nu"
            self.ev_control_reason = reason
            await charger.apply(now, False, reason, force=True)
            self._ev_current_req = ("on", ev_kw)
            return                             # färskt behov (bilens nivå ändras hela tiden)
        plan = (self.data or {}).get("optimizer") or {}
        age = plan_age_s((self.data or {}).get("generated_at"), now)
        # Samma kontroll som batteriets styrning innan planen får pausa laddboxen: inte från framtiden, i Home
        # Assistants valuta, och beslutet för den kvart som pågår just nu (inte planens första kvart).
        # (Skrivet utan hjälpfunktioner från andra moduler: metoden ska gå att köra fristående i testerna.)
        home_cur = str(getattr(getattr(self.hass, "config", None), "currency", "") or "").upper() or None
        plan_cur = (self.data or {}).get("currency")
        try:
            made = type(now).fromisoformat(str((self.data or {}).get("generated_at")))
            if made.tzinfo is None:
                made = made.replace(tzinfo=now.tzinfo)
            future = (made - now).total_seconds() > 120
        except (TypeError, ValueError):
            future = True
        if age is not None and (future or (home_cur and plan_cur and str(plan_cur).upper() != home_cur)):
            age = None                                   # räknas som en opålitlig plan: laddboxen släpps
        decision = {}
        slots = [x for x in (plan.get("plan") or []) if isinstance(x, dict) and x.get("start") is not None] \
            if isinstance(plan.get("plan"), list) else []
        if not slots:
            decision = plan.get("current_decision") or {}    # gammalt format utan tider: planens beslut gäller
        for slot in slots:
            try:
                begin = type(now).fromisoformat(str(slot["start"]))
                if begin.tzinfo is None:
                    begin = begin.replace(tzinfo=now.tzinfo)
            except (TypeError, ValueError):
                continue
            if begin <= now < begin + timedelta(minutes=15):
                decision = slot
                break
        if await self._stop_at_target(now, plan, age):
            return
        if (self.ev_effective_need <= 0.05 or age is None or age > 20 * 60 or plan.get("ev_status") != "planerad"):
            if self.ev_effective_need <= 0.05:
                self._block_started, self._block_start = False, None
                self.ev_control_reason = "inget laddbehov: laddboxen styrs inte"
            elif plan.get("ev_status") == "planerad":
                self.ev_control_reason = "planen är för gammal eller opålitlig just nu: laddboxen släpps"
            if await low_first("släpper laddboxen"):
                await charger.release()                  # inget att styra, eller planen är opålitlig: släpp
                self._ev_current_req = ("free", ev_kw)   # bilen laddar på egen hand: säkringen gäller ändå
            return
        plan_ok = age is not None and age <= 20 * 60 and plan.get("ev_status") == "planerad"
        wants = float(decision.get("ev_kw") or 0.0) > 0.05
        block_note = ""
        if self.conf.get(CONF_EV_ONE_BLOCK) and self.ev_ready_by is not None:
            # Ett enda sammanhängande block: AXOS pausar högst före starten och aldrig efter den (bilar som ogillar
            # att laddningen slås av och på flera gånger per natt).
            if self._block_started or (ev_kw is not None and ev_kw > 0.3 and not charger.we_turned_off and wants):
                self._block_started, wants = True, True
            else:
                hours = required_hours(self.ev_effective_need, self.ev_max_kw())
                self._block_start = best_block_start(plan.get("plan", []), now, self.ev_ready_by - timedelta(minutes=ev_settings.margin_minutes(self.conf)), hours)
                if self._block_start is not None:
                    wants = now >= self._block_start
                    self._block_started = wants
                    block_note = f" (ett sammanhängande block, start {self._block_start:%H:%M})"
        action, why = decide(
            now, need_kwh=self.ev_effective_need, max_kw=self.ev_max_kw(), ready_by=self.ev_ready_by, plan_ok=plan_ok,
            plan_wants_charge=wants, paused_since=charger.paused_since,
            car_soc_pct=self.ev_car_soc, floor_pct=self.ev_floor_pct, charge_now=self._charge_now_active(now),
            min_slack_h=slack_needed(charger.last_unavailable, now), margin_min=ev_settings.margin_minutes(self.conf))
        self.ev_control_reason = why + block_note
        if action in ("on", "release") and not await low_first("planen vill ladda"):
            return
        if action == "release":
            await charger.release()
            self._ev_current_req = ("free", ev_kw)
        else:
            await charger.apply(now, action == "on", why)
            self._ev_current_req = ("on" if action == "on" else "off", ev_kw)
        # Bilen ska ladda men drar ingen effekt: troligen inte inkopplad. Säg det högt.
        self.ev_not_charging = False
        if action == "on" and ev_kw is not None:
            self._ev_on_since = self._ev_on_since or now
            if (now - self._ev_on_since).total_seconds() > 15 * 60 and ev_kw < 0.3:
                self.ev_not_charging = True
        else:
            self._ev_on_since = None

    def _ev_current_ctl(self) -> EvCurrentControl | None:
        conf = self.conf
        if not conf.get("ev_current_on"):
            return None
        want = (conf.get(CONF_EV_SWITCH_ENTITY), conf.get("ev_current_entity") or None,
                float(conf.get("ev_max_amps", 16)), float(conf.get("ev_min_amps", 6)), int(conf.get("ev_phases", 3)))
        ctl = self.ev_current
        if ctl is None or (ctl.switch_entity, ctl.current_entity, ctl.max_a, ctl.min_a, ctl.phases) != want:
            ctl = self.ev_current = EvCurrentControl(self.hass, switch_entity=want[0], current_entity=want[1],
                                                     max_a=want[2], min_a=want[3], phases=want[4])
        return ctl

    async def _ev_current_tick(self, charging: bool, ev_kw: float | None, allow_pause: bool = True) -> None:
        """Laddström: följ säkringen, effektgränsen och (om valt) solöverskottet medan bilen laddar.

        Ryms inte ens bilens minsta ström pausas laddningen (aldrig uppåt till minsta ström). Saknas mätvärden för
        säkringen laddar bilen med minsta ström tills de syns. allow_pause=False när AXOS inte styr laddboxens
        brytare just nu (bilen laddar på egen hand): då går AXOS bara ner till minsta ström."""
        ctl = self._ev_current_ctl()
        if ctl is None:
            old = self.ev_current
            if old is not None:
                await old.release()
                if old.paused_switch:
                    await old.resume_switch()
                if old.sent is None and not old.paused_switch:
                    self.ev_current = None
            return
        now = dt_util.now()
        if not charging or ctl.mode() is None:
            await ctl.release()
            if not charging and ctl.paused_switch and not getattr(self, "_ev_fuse_pause", None):
                await ctl.resume_switch()
            return
        ctrl, conf = self.controller, self.conf
        ev = max(0.0, ev_kw or 0.0)
        per_a = ctl.phases * 0.23                    # kW per ampere
        # Marginalen just nu (kan vara negativ): huvudsäkringen med batteriets nätladdning inräknad, och det som
        # ryms i timmens effektgräns. Batteriet får sin del först; bilen tar det som blir över.
        fuse_room = getattr(self.fuse_guard, "room_kw", None)
        peak_room = getattr(self.peak_guard, "room_kw", None) if ctrl and ctrl.peak_cap_kw is not None else None
        if peak_room is not None and ctrl.report.action == "grid_charge":
            peak_room -= max(0.0, ctrl.peak_cap_kw or 0.0)
        surplus = None
        if conf.get("ev_solar_only") and conf.get(CONF_SOLAR_ENTITY) and not self._charge_now_active(now):
            pv = _kw(self.hass, conf.get(CONF_SOLAR_ENTITY))
            load = _kw(self.hass, conf.get(CONF_LOAD_ENTITY))
            if pv is not None and load is not None:
                s_kw = pv - max(0.0, load - ev)
                if s_kw >= min(ctl.min_a, ctl.max_a) * per_a:
                    surplus = s_kw           # räcker inte solen laddar bilen på planens villkor (t.ex. för att bli klar)
        amps = target_amps(max_a=ctl.max_a, min_a=ctl.min_a, phases=ctl.phases, ev_kw=ev, fuse_room_kw=fuse_room,
                           fuse_phases=self.fuse_guard.phases, peak_room_kw=peak_room, solar_surplus_kw=surplus)
        low = min(ctl.min_a, ctl.max_a)
        why = []
        if fuse_room is None:
            # Utan mätvärden för säkringen: minsta ström, eller det solen täcker (solel går inte genom huvudsäkringen).
            amps = max(int(low), amps) if (amps and surplus is not None) else (int(low) if amps else 0)
            why = ["att säkringens mätvärden saknas"]
        elif amps < ctl.max_a:
            if fuse_room < ctl.max_a * per_a - ev:
                why.append("huvudsäkringen")
            if peak_room is not None and peak_room < ctl.max_a * per_a - ev:
                why.append("effektavgiften")
            if surplus is not None:
                why.append("solöverskottet")
        actual = ctl.actual()
        if amps and allow_pause and ctl.unconfirmed >= 2 and actual is not None and actual > amps + 1:
            # Laddboxen har ignorerat sänkningen flera gånger och visar mer än det som ryms: pausa i stället.
            amps, why = 0, ["att laddboxen inte sänker strömmen"]
        pause_since = getattr(self, "_ev_fuse_pause", None)
        if pause_since is not None and allow_pause:
            # Pausen pågår: minsta ström hela tiden (aldrig full ström medan laddboxen kan lyda sent), stoppet
            # upprepas om laddboxen fortfarande är på. Pausen släpps i _ev_fuse_pause_check när minsta ström har rymts
            # med marginal i tre minuter; då är minsta ström redan inskriven innan laddboxen slås på igen.
            await ctl.update(int(low), "pausad för huvudsäkringen")
            charger = getattr(self, "ev_charger", None)
            if charger is not None:
                await charger.apply(now, False, "pausad för huvudsäkringen", force=True)
            else:
                await ctl.pause_switch()
            if charger is None and ctl.paused_switch and not self._ev_fuse_pause_check(now, ev_kw):
                await ctl.resume_switch()            # ingen styrning av brytaren annars: slå på igen själv
            return
        if amps == 0 and allow_pause:
            reason = "pausad: " + (" och ".join(why) or "huvudsäkringen") + " räcker inte ens för minsta laddström"
            ctl.reason = reason
            self._ev_fuse_pause, self._ev_fuse_calm = pause_since or now, None
            charger = getattr(self, "ev_charger", None)
            if charger is not None:
                await charger.apply(now, False, reason, force=True)
            else:
                await ctl.pause_switch()
            await ctl.update(int(low), reason)       # när den slås på igen börjar den på minsta ström
            return
        if amps == 0:
            amps = int(low)                          # AXOS styr inte brytaren just nu: lägsta möjliga
        await ctl.update(amps, ("begränsad av " + " och ".join(why)) if why else "full ström")

    def _ev_fuse_pause_check(self, now: datetime, ev_kw: float | None) -> bool:
        """Är laddningen pausad för att säkringen inte räcker? Räknas i ampere på den mest belastade fasen (en bil på en
        fas får inte räkna med marginalen på de andra två).

        Startar också en paus när AXOS äger en avslagen laddbox (till exempel efter en omstart) och minsta ström inte
        ryms just nu, så att den aldrig slås på först och av igen. Pausen släpps när minsta ström har rymts med 1 A
        marginal i tre minuter och laddboxen bevisat står på minsta ström."""
        since = getattr(self, "_ev_fuse_pause", None)
        if not self.conf.get("ev_current_on"):
            self._ev_fuse_pause = None
            return False
        ctl = self._ev_current_ctl()
        if ctl is None or ctl.mode() is None:
            self._ev_fuse_pause = None
            return False
        low = min(ctl.min_a, ctl.max_a)
        room = getattr(self.fuse_guard, "room_kw", None)
        grid_phases = max(1, int(getattr(self.fuse_guard, "phases", 3) or 3))
        ev_a = max(0.0, ev_kw or 0.0) / (ctl.phases * 0.23)
        free_a = None if room is None else room / (grid_phases * 0.23) + ev_a      # ampere kvar på värsta fasen
        if since is None:
            charger = getattr(self, "ev_charger", None)
            sw = self.hass.states.get(charger.entity_id) if charger is not None else None
            if charger is not None and charger.we_turned_off and (sw is None or sw.state != "on") \
                    and free_a is not None and free_a < low:
                self._ev_fuse_pause, self._ev_fuse_calm = now, None
                return True
            return False
        if free_a is not None and free_a >= low + 1.0:
            calm = getattr(self, "_ev_fuse_calm", None) or now
            self._ev_fuse_calm = calm
            actual = ctl.actual()
            # Med ett tal för strömmen måste laddboxen visa minsta ström (saknas värdet räknas det inte som bekräftat).
            # Easee går inte att läsa tillbaka: där räcker att minsta ström skickats (gränsen förnyas ändå).
            if ctl.mode() == "entity":
                at_min = actual is not None and actual <= low + 0.5
            else:
                at_min = ctl.sent == int(low)
            if (now - calm).total_seconds() >= 180 and at_min:
                self._ev_fuse_pause, self._ev_fuse_calm = None, None
                return False
        else:
            self._ev_fuse_calm = None
        return True

    async def _stop_at_target(self, now: datetime, plan: dict[str, Any], age: float | None) -> bool:
        """Valfritt: pausa laddningen när bilen nått målet (annars laddar bilen tills den själv är full).

        Fail-safe: bara när bilens nivå är känd, färsk och bevisat levande. Går något fel släpps laddboxen och bilen
        laddar som vanligt. Returnerar True om AXOS skötte laddboxen i det här läget (pausade eller släppte).
        """
        charger = self.ev_charger
        if not self.conf.get("ev_stop_at_target") or charger is None:
            self._target_hold = False
            return False
        from_car = self.ev_source.endswith("från bilens nivå") and self.ev_car_soc is not None and not self.ev_soc_suspect
        if not from_car or self._charge_now_active(now) or self.ev_target_used <= 0:
            if self._target_hold:
                self._target_hold = False
                await charger.release()
            return False
        if self.ev_floor_pct > 0 and self.ev_car_soc < self.ev_floor_pct:
            self._target_hold = False
            return False
        st = self.hass.states.get(self.active_car()["soc_entity"] or "")
        sensor_age = (now - st.last_updated).total_seconds() if st is not None else None
        price_now = None
        rows = plan.get("plan") or []
        if age is not None and age <= 20 * 60 and rows:
            try:
                price_now = float(rows[0]["buy_price_sek_kwh"])
            except (KeyError, TypeError, ValueError):
                price_now = None
        try:
            bonus_price = float(self.conf.get("ev_bonus_price") or 0.0)
            bonus_target = float(self.conf.get("ev_bonus_target_pct") or 100.0)
        except (TypeError, ValueError):
            bonus_price, bonus_target = 0.0, 100.0
        pause, why = target_hold(
            holding=self._target_hold, soc=self.ev_car_soc, target_pct=self.ev_target_used, sensor_live=self._soc_live,
            sensor_age_s=sensor_age, bonus_on=bool(self.conf.get("ev_bonus_on")), bonus_price=bonus_price,
            price_now=price_now, bonus_target_pct=bonus_target)
        if pause:
            self._target_hold = True
            self.ev_control_reason = why
            await charger.apply(now, False, why)
            return True
        was_holding = self._target_hold
        if was_holding and why.startswith("billig el"):
            self.ev_control_reason = why                  # extra laddning: bilen laddar, pausen kvarstår som läge
            await charger.release()
            return True
        self._target_hold = False           # den vanliga planeringen tar över (och släpper om behovet är slut)
        return False

    async def _ev_alert(self, now: datetime) -> None:
        """Säg högt när bilen INTE planeras att bli full. Högst en gång per dygn och sort, och bara efter kl 15 (kvällen
        före) eller direkt vid varning om att bilen inte hinner."""
        summary = self.ev_summary(now)
        if not (summary["problem"] and summary["commitment"]):
            return
        urgent = summary["state"].startswith(("VARNING", "BILEN LADDAR INTE", "LADDBOXEN FÖRSVANN"))
        if not urgent and now.hour < 15:
            return
        key = (now.date(), summary["state"][:12])
        if key == self._ev_alert_date:
            return
        self._ev_alert_date = key
        when = f"Bilen ska vara klar {self.ev_ready_by:%a %H:%M}. " if self.ev_ready_by else ""
        await async_alert(self.hass, self.conf, f"⚠️ AXOS: {summary['state']}",
                          f"**{summary['state']}**\n\n{when}{summary['reason']}", "axos_energy_ev_problem", urgent=urgent)

    async def async_set_control(self, on: bool) -> None:
        self._gave_up_alerted = False
        if not on:
            if self.controller:
                controller, self.controller = self.controller, None
                await controller.release()
                if controller.release_pending or controller.verifying_release:
                    # Släppet gick inte igenom (t.ex. Modbus nere): försök igen var femte minut tills det går.
                    self._release_retry = controller
                self.async_update_listeners()
            return
        if self.controller:
            return
        reason = self._refusal()
        if reason:
            raise ServiceValidationError(reason)        # nekat: ett väntande släpp ligger kvar och försöker
        self._release_retry = None                      # en ny styrning tar över växelriktaren: inget gammalt släpp
        cfg = self._planner_cfg()
        if self.conf.get(CONF_INVERTER) == INVERTER_FOXESS_CLOUD:
            driver = FoxessCloudDriver(
                CloudClient(async_get_clientsession(self.hass), self.conf[CONF_API_KEY], self.conf[CONF_SERIAL]),
                min_soc_pct=cfg["soc_min_pct"], max_soc_pct=cfg["soc_max_pct"], max_power_kw=cfg["max_battery_power_kw"])
        elif self.conf.get(CONF_INVERTER) == INVERTER_GENERIC:
            driver = GenericEntitiesDriver(
                self.hass, self.entry.entry_id,
                GenericConfig(
                    mode_entity=self.conf[CONF_GEN_MODE], normal_option=self.conf[CONF_GEN_NORMAL],
                    charge_option=self.conf[CONF_GEN_CHARGE], hold_option=self.conf.get(CONF_GEN_HOLD),
                    feed_in_option=self.conf.get(CONF_GEN_FEEDIN), power_entity=self.conf.get(CONF_GEN_POWER),
                    min_soc_entity=self.conf.get(CONF_GEN_MINSOC)),
                min_soc_pct=cfg["soc_min_pct"], max_soc_pct=cfg["soc_max_pct"], max_power_kw=cfg["max_battery_power_kw"])
        elif self.conf.get(CONF_INVERTER) in BRANDS:
            driver = make_brand_driver(
                self.conf[CONF_INVERTER], self.hass, self.entry.entry_id, min_soc_pct=cfg["soc_min_pct"],
                max_soc_pct=cfg["soc_max_pct"], max_power_kw=cfg["max_battery_power_kw"],
                device_id=self.conf.get("brand_device"))
        else:
            driver = FoxessModbusDriver(
                self.hass, self.entry.entry_id, min_soc_pct=cfg["soc_min_pct"], max_soc_pct=cfg["soc_max_pct"],
                max_power_kw=cfg["max_battery_power_kw"])
        ev = EvProtector(EvConfig(
            threshold_kw=float(self.conf.get(CONF_EV_THRESHOLD_KW, 1.0)), min_soc_pct=cfg["soc_min_pct"],
            mode="freeze"))
        if not self.conf.get(CONF_EV_PROTECT, True):
            ev.cfg.mode = "allow"
        old = "automation.heos_live_batteristyrning"
        if self.hass.states.is_state(old, "on"):
            # Bara en varning, ingen spärr: den gamla automationen finns bara hos de första användarna.
            persistent_notification.async_create(
                self.hass, self._tr(f"Den gamla styrningen ({old}) är fortfarande på. Två system som styr samma "
                                    "växelriktare motarbetar varandra. Slå av en av dem.",
                                    f"The old control ({old}) is still on. Two systems controlling the same inverter "
                                    "work against each other. Turn one of them off."),
                title=self._tr("AXOS: två styrningar", "AXOS: two controllers"), notification_id="axos_energy_two")
        if self.model.power is not None and self.conf.get(CONF_POWER_CALIBRATE, True):
            driver.max_power_kw = self.model.power.limit_kw        # växelriktaren får be om provvärdet
        self.controller = AxosController(driver, ev, soc_min_pct=cfg["soc_min_pct"], soc_max_pct=cfg["soc_max_pct"],
                                         min_grid_charge_kw=cfg.get("min_grid_charge_kw", 1.0))
        if self.model.power is not None and self.conf.get(CONF_POWER_CALIBRATE, True):
            self.controller.power_for_command = lambda kw: self.model.power.command_kw(kw) if self.model.power else kw
        days = self.model.days_installed(datetime.now().astimezone())
        if days < SHADOW_RECOMMENDED_DAYS:
            persistent_notification.async_create(
                self.hass,
                self._tr(f"AXOS har bara varit installerat i {days} dygn. Vi rekommenderar att du låter AXOS planera utan "
                         "att styra i ungefär en vecka först: då hinner den lära sig ditt hus, din sol och dina priser, och "
                         "du kan jämföra planen med vad som faktiskt händer. Styrningen är påslagen nu. Vill du vänta slår "
                         "du av Styr batteriet och väntar några dygn.",
                         f"AXOS has only been installed for {days} days. We recommend letting AXOS plan without controlling "
                         "for about a week first: it then has time to learn your house, your solar and your prices, and you "
                         "can compare the plan with what actually happens. Control is on now. If you want to wait, turn off "
                         "Control the battery and wait a few days."),
                title=self._tr("AXOS: rekommendation", "AXOS: recommendation"),
                notification_id="axos_energy_shadow_week")
        await self.async_control_tick()
        self.async_update_listeners()

    def _phase_amps(self) -> list[float]:
        """Ström per fas från elmätaren (A). Finns bara effekt per fas (t.ex. FoxESS grid_consumption_r/s/t) räknas
        den om till ström vid 230 V."""
        from homeassistant.util import dt as dt_util
        conf, hass = self.conf, self.hass
        now = dt_util.utcnow()

        def fresh(entity_id):
            # Ett värde som inte rapporterats på en halvtimme är fruset (givaren eller integrationen har hängt sig).
            # En tid i framtiden (fel klocka) bevisar inte heller att värdet är färskt.
            st = hass.states.get(entity_id)
            seen = getattr(st, "last_reported", None) or getattr(st, "last_updated", None) if st is not None else None
            try:
                return seen is None or -60 <= (now - seen).total_seconds() <= 1800
            except TypeError:
                return True

        def amps_of(entity_id):
            v = _num(hass, entity_id)
            if v is None:
                return None
            st = hass.states.get(entity_id)
            unit = str(st.attributes.get("unit_of_measurement") or "").strip().lower() if st is not None else ""
            if unit == "ma":
                v = v / 1000.0
            elif unit not in ("", "a"):
                return None                     # inte en ström (t.ex. W eller V): används inte som ampere
            return abs(v) if abs(v) <= 400 else None

        currents = list(conf.get(CONF_PHASE_CURRENTS) or [])
        powers = list(conf.get(CONF_PHASE_POWERS) or [])
        amps = []
        # Fas för fas: strömmen i första hand, effekten på samma fas om strömmen saknas (alla kända faser räknas).
        for i in range(max(len(currents), len(powers))):
            value = None
            if i < len(currents) and fresh(currents[i]):
                value = amps_of(currents[i])
            if value is None and i < len(powers) and fresh(powers[i]):
                kw = _kw(hass, powers[i])
                if kw is not None and abs(kw) <= 100:
                    value = abs(kw) * 1000 / 230.0
            if value is not None:
                amps.append(value)
        return amps

    def _update_fuse_guard(self, now, load_kw=None) -> None:
        """Belastningsskyddet: hur mycket nätladdning ryms under huvudsäkringen just nu?"""
        conf, guard, ctrl = self.conf, self.fuse_guard, self.controller
        if load_kw is None:
            load_kw = _kw(self.hass, conf.get(CONF_LOAD_ENTITY))
        try:
            guard.main_fuse_a = float(conf.get("main_fuse_a", 20.0))
            guard.phases = 1 if float(conf.get("grid_phases", 3)) < 2 else 3
        except (TypeError, ValueError):
            pass
        amps = self._phase_amps()
        load_st = self.hass.states.get(conf.get(CONF_LOAD_ENTITY) or "")
        seen = (getattr(load_st, "last_reported", None) or getattr(load_st, "last_updated", None)) if load_st else None
        try:
            from homeassistant.util import dt as dt_util
            age = (dt_util.utcnow() - seen).total_seconds() if seen is not None else None
        except Exception:   # noqa: BLE001
            age = None
        if age is not None and not -60 <= age <= 1800:
            load_kw = None                  # husets effekt har inte rapporterats på en halvtimme: fryst, används inte
        pv = _kw(self.hass, conf.get(CONF_SOLAR_ENTITY)) if conf.get(CONF_SOLAR_ENTITY) else None
        # En negativ förbrukning är ett mätfel: då finns ingen husmätning (inte noll last).
        house = None if load_kw is None or load_kw < -0.5 else max(0.0, load_kw - max(0.0, pv or 0.0))
        # Batteriets effekt för skyddet, med tecken: + = laddar, − = laddar ur, på växelströmssidan. Bara en färsk
        # mätning med känd riktning räknas. En laddning som pågår räknas tillbaka (den ersätts av den nya) bara när
        # styrningen själv laddar från nätet. En urladdning räknas alltid in, eftersom den försvinner när batteriet
        # börjar ladda. Gammal mätning (över tre minuter), okänd riktning eller orimligt värde: 0, ingen påhittad marginal.
        import math as _m
        from homeassistant.util import dt as _dtu

        def _fresh(entity_id):
            st = self.hass.states.get(entity_id or "")
            seen = (getattr(st, "last_reported", None) or getattr(st, "last_updated", None)) if st is not None else None
            try:
                a = (_dtu.utcnow() - seen).total_seconds() if seen is not None else None
            except Exception:   # noqa: BLE001
                a = None
            return a is not None and -60 <= a <= 180

        signed_dc = None
        pairs = getattr(self, "_flow_pairs", None)
        bp = pairs.get("battery") if isinstance(pairs, dict) else None
        if bp and _fresh(bp[0]) and _fresh(bp[1]):
            c_kw, d_kw = _kw(self.hass, bp[0]), _kw(self.hass, bp[1])
            if c_kw is not None and d_kw is not None:
                signed_dc = abs(c_kw) - abs(d_kw)
        if signed_dc is None:
            b_ent = self.model.battery_power_entity()
            sign = getattr(self, "battery_sign", None)
            raw = _kw(self.hass, b_ent) if _fresh(b_ent) else None
            dis = sign.signed_discharge(raw) if raw is not None and sign is not None else None
            signed_dc = None if dis is None else -dis
        battery_ac = None
        if signed_dc is not None and _m.isfinite(signed_dc):
            top = max(1.0, float(getattr(getattr(ctrl, "driver", None), "max_power_kw", 0.0) or 0.0)) * 1.5 + 1.0
            eff = self.model.power.efficiency if self.model.power else 0.95
            if abs(signed_dc) > top:
                battery_ac = None                            # orimligt stort: ett mätfel
            elif signed_dc > 0:
                battery_ac = signed_dc / eff if ctrl is not None and ctrl.report.action == "grid_charge" else 0.0
            else:
                battery_ac = signed_dc * eff
        self._battery_ac_seen = battery_ac                   # snabbspåret använder samma värde
        # Det batteriet högst kan dra från nätet just nu: det som beställts när AXOS laddar från nätet (eller det
        # uppmätta om det är mer). Används bara för den fas som inte syns, där det är värsta fallet att räkna bort mycket.
        upper = 0.0
        if ctrl is not None and ctrl.report.action == "grid_charge":
            drv = getattr(ctrl, "driver", None)
            sent = getattr(drv, "last_charge_kw", None)
            top = sent if isinstance(sent, (int, float)) and sent > 0 else getattr(drv, "max_power_kw", 0.0)
            try:
                upper = float(top or 0.0) / (self.model.power.efficiency if self.model.power else 0.95)
            except (TypeError, ValueError):
                upper = 0.0
        battery_ac = battery_ac or 0.0
        gross = None if load_kw is None or load_kw < -0.5 else max(0.0, load_kw)
        cap = guard.update(now, house_kw=house, phase_amps=amps or None, battery_ac_kw=battery_ac, gross_load_kw=gross,
                           battery_max_ac_kw=max(upper, battery_ac))
        if ctrl is not None:
            ctrl.fuse_cap_kw = cap
            ctrl.house_over_fuse = guard.house_over
        if guard.partial and not self._fuse_partial_told:
            self._fuse_partial_told = True
            persistent_notification.async_create(
                self.hass,
                self._tr("Säkringsskyddet ser bara en del av fasströmmarna och husets totala effekt saknas. Utan en hel "
                         "bild laddar AXOS inte batteriet från nätet. Kontrollera fassensorerna under AXOS → Konfigurera.",
                         "The fuse protection only sees some of the phase currents and the house's total power is missing. "
                         "Without the full picture AXOS doesn't charge the battery from the grid. Check the phase sensors "
                         "under AXOS → Configure."),
                title=self._tr("AXOS: säkringsskyddet ser inte alla faser", "AXOS: the fuse protection can't see all phases"), notification_id="axos_energy_fuse_partial")
        elif not guard.partial and self._fuse_partial_told:
            self._fuse_partial_told = False
            persistent_notification.async_dismiss(self.hass, "axos_energy_fuse_partial")
        if guard.lost(now) and not self._fuse_lost_told:
            self._fuse_lost_told = True
            persistent_notification.async_create(
                self.hass,
                self._tr("Säkringsskyddet har inte fått några mätvärden för husets last eller fasströmmarna på en timme. "
                         "AXOS behåller den senaste gränsen för nätladdningen tills givarna syns igen. Kontrollera givarna "
                         "under AXOS → Konfigurera.",
                         "The fuse protection has had no readings for the house load or the phase currents for an hour. "
                         "AXOS keeps the last limit for grid charging until the sensors are back. Check the sensors under "
                         "AXOS → Configure."),
                title=self._tr("AXOS: säkringsskyddet saknar mätvärden", "AXOS: the fuse protection has no readings"),
                notification_id="axos_energy_fuse_lost")
        elif not guard.lost(now) and self._fuse_lost_told:
            self._fuse_lost_told = False
            persistent_notification.async_dismiss(self.hass, "axos_energy_fuse_lost")

    def _probe_power(self, now, soc, decision) -> None:
        """Startar, fortsätter eller avbryter en provladdning (se PowerLimitLearner.probe_window). Budgeten är den
        nätladdning planen har kvar: resten av den kvart som pågår nu och de följande kvartarna i samma block."""
        learner = self.model.power
        if learner is None:
            return
        try:
            now = dt_util.as_local(now)        # en provladdning per dygn i Home Assistants tidszon, inte datorns
        except (NameError, AttributeError, TypeError, ValueError):
            pass
        allowed = (self.conf.get(CONF_POWER_CALIBRATE, True)
                   and self.conf.get(CONF_INVERTER) != INVERTER_FOXESS_CLOUD
                   and getattr(getattr(self.controller, "driver", None), "power_control", True)
                   and not (self.conf.get(CONF_INVERTER) == INVERTER_GENERIC and not self.conf.get(CONF_GEN_POWER)))
        plan = (self.data or {}).get("optimizer", {}).get("plan") or []
        from datetime import datetime as _dt, timedelta as _td

        def start_of(slot):
            try:
                t = _dt.fromisoformat(str(slot.get("start")).replace("Z", "+00:00"))
                return t if t.tzinfo else None
            except (TypeError, ValueError):
                return None
        idx = None
        for i, slot in enumerate(plan):                    # den kvart som pågår nu, inte bara planens första rad
            t = start_of(slot)
            if t is not None and t <= now < t + _td(minutes=15):
                idx = i
                break

        def charging(slot):
            return (slot.get("axos_mode") or slot.get("axos_mode_raw")) == "grid_charge"
        planned, ahead, block_end = 0.0, 0.0, None
        if idx is not None and charging(plan[idx]):
            planned = float(plan[idx].get("axos_power_kw") or 0.0)
            left = (start_of(plan[idx]) + _td(minutes=15) - now).total_seconds() / 3600
            ahead = planned * max(0.0, left)
            prev = start_of(plan[idx])
            for slot in plan[idx + 1:]:
                t = start_of(slot)
                if not charging(slot) or t is None or prev is None or t - prev != _td(minutes=15):
                    break
                ahead += float(slot.get("axos_power_kw") or 0.0) * 0.25
                prev = t
            block_end = prev + _td(minutes=15) if prev is not None else None
        # En plan som styrningen inte skulle följa (för gammal, från framtiden eller i en annan valuta) får inte starta
        # eller fortsätta en provladdning: då skulle dygnets enda försök gå åt utan att något laddades.
        trusted = True
        try:
            gen = (self.data or {}).get("generated_at")
            if gen is None:
                raise LookupError        # ingen tidsstämpel alls (bara i testverktyg): åldern kan inte prövas
            made = _dt.fromisoformat(str(gen))
            if made.tzinfo is None:
                made = made.replace(tzinfo=now.tzinfo)
            age_s = (now - made).total_seconds()
            limit_s = float(getattr(self.controller, "max_plan_age_s", 20 * 60) or 20 * 60)
            trusted = -120 <= age_s <= limit_s
        except LookupError:
            pass
        except (TypeError, ValueError):
            trusted = False
        home_cur = str(getattr(getattr(getattr(self, "hass", None), "config", None), "currency", "") or "").upper() or None
        plan_cur = (self.data or {}).get("currency")
        if home_cur and plan_cur and str(plan_cur).upper() != home_cur:
            trusted = False
        if not allowed or planned <= 0 or not trusted:
            learner.probe_window(now, soc, 0.0, 0.0)          # avslutar en pågående provladdning
            return
        started = learner._probe_until is None
        if learner.probe_window(now, soc, planned, ahead, block_end) and started:
            model = self.model
            try:
                model._dirty = True                            # dagens provladdning sparas (en per dygn, även efter omstart)
            except AttributeError:
                pass
            _LOGGER.info("AXOS provladdar med %.1f kW för att lära sig batteriets maxeffekt", learner.limit_kw)

    def _learn_power(self, now, soc, decision) -> None:
        """Under en nätladdning: gav batteriet den effekt vi begärde? Hittar och följer det verkliga taket."""
        learner, controller = self.model.power, self.controller
        try:
            # Gäller beslutet en kvart som redan passerat (planens första kvart): använd den kvart som pågår just nu,
            # samma som styrningen.
            from datetime import timedelta as _td2
            begin = decision.get("start") if isinstance(decision, dict) else None
            if begin is not None:
                b = type(now).fromisoformat(str(begin))
                b = b if b.tzinfo else b.replace(tzinfo=now.tzinfo)
                if not b <= now < b + _td2(minutes=15):
                    from .controller import current_decision as _now_slot
                    decision = _now_slot(getattr(self, "data", None), now) or {}
        except (ImportError, KeyError, TypeError, ValueError):   # fristående körning (testverktyg) eller trasig tid
            pass
        if (not learner or not controller or controller.report.action != "grid_charge" or soc is None
                or controller.report.fuse_limited                            # sänkt av belastningsskyddet: inget att lära
                or getattr(controller.report, "peak_limited", False)        # sänkt av effektavgiften: inget om batteriet
                or getattr(controller.report, "rescue", False)             # skyddsnätet vid låg nivå: batteriet laddar långsamt där
                or not self.conf.get(CONF_POWER_CALIBRATE, True)
                or self.conf.get(CONF_INVERTER) == INVERTER_FOXESS_CLOUD     # molnet styr inte effekten
                or not getattr(controller.driver, "power_control", True)     # märken där effekten inte styrs
                or (self.conf.get(CONF_INVERTER) == INVERTER_GENERIC and not self.conf.get(CONF_GEN_POWER))):
            return
        actual = power_kw(self.hass, self.model.battery_power_entity())
        if actual is None:
            return
        # Effektsensorn ger storleken. Är batteriets tecken känt och visar det att batteriet laddar UR, är det ingen
        # laddning att lära av (annars kunde AXOS "lära sig" en högre laddeffekt av en urladdning).
        sign = getattr(self, "battery_sign", None)
        if sign is not None and sign.signed_discharge(1.0) is not None:
            st = self.hass.states.get(self.model.battery_power_entity() or "")
            try:
                raw = float(st.state) if st is not None else None
            except (TypeError, ValueError):
                raw = None
            if raw is not None and (sign.signed_discharge(raw) or 0.0) > 0.05:
                return
        commanded = min(learner.command_kw(float(decision.get("axos_power_kw") or 0.0)), controller.driver.max_power_kw)
        sent = getattr(controller.driver, "last_charge_kw", None)
        if isinstance(sent, (int, float)) and sent < commanded * 0.98:
            # Växelriktaren fick mindre än inlärningen bad om (ett tak, ett steg i registret eller en annan gräns):
            # det batteriet då levererar säger ingenting om dess tak.
            return
        try:
            self.model.zones.observe(now, commanded, actual, soc, learner.efficiency)
        except Exception as err:   # noqa: BLE001 - ett fel i laddzonerna får inte stoppa effektinlärningen
            _LOGGER.debug("Laddzonerna: %s", err)
        if learner.observe(commanded, actual, soc, now):
            controller.driver.max_power_kw = learner.limit_kw
            self.model._dirty = True
            _LOGGER.info("AXOS har lärt sig batteriets maxeffekt: %.1f kW", learner.limit_kw)

    def fuse_check(self, now: datetime) -> None:
        """Snabbspår: anropas när husets last eller fasströmmarna ändras. Riskerar en fas att bli överbelastad
        medan batteriet laddar, körs en styrrunda direkt i stället för att vänta upp till en minut."""
        ctrl = self.controller
        if not ctrl or ctrl.report.action != "grid_charge" or self._tick_lock.locked():
            return
        if self._fuse_fast_at is not None and (now - self._fuse_fast_at).total_seconds() < 10:
            return
        conf, guard = self.conf, self.fuse_guard
        amps = self._phase_amps()
        load = _kw(self.hass, conf.get(CONF_LOAD_ENTITY))
        charging = float(ctrl.driver.max_power_kw or 0.0)
        if guard.cap_kw is not None:
            charging = min(charging, guard.cap_kw)
        test = FuseGuard(main_fuse_a=guard.main_fuse_a, phases=guard.phases, margin=guard.margin)
        # Snabbspåret bestämmer bara om en styrrunda ska köras direkt (den räknar själv taket strikt). Finns en färsk
        # mätning med känd riktning används den; annars antas att batteriet laddar som beställt.
        measured = getattr(self, "_battery_ac_seen", None)
        measured = charging if measured is None else min(measured, charging)
        room = test.headroom_kw(house_kw=None if amps else load, phase_amps=amps or None, battery_ac_kw=measured)
        if room is not None and room < charging - 0.3:
            self._fuse_fast_at = now
            self.hass.async_create_task(self.async_control_tick())

    async def async_control_tick(self, _now=None) -> None:
        async with self._tick_lock:
            await self._control_tick(_now)

    async def _control_tick(self, _now=None) -> None:
        """Varje minut: lär av bilens laddning, och ge styrningen färska mätvärden och senaste planen."""
        conf = self.conf
        now = datetime.now().astimezone()
        ev = _kw(self.hass, conf.get(CONF_EV_ENTITY))
        self.model.feed_ev(now, ev)
        # Säkringsskyddet räknas först, varje minut och även när batteristyrningen är av: billaddningen (paus och
        # återstart) och batteriet ska alltid utgå från den senaste mätningen.
        try:
            self._update_fuse_guard(now)
        except Exception as err:   # noqa: BLE001
            _LOGGER.warning("Säkringsskyddet kunde inte räknas: %s", err)
        # Akut: ryms ingen nätladdning längre stoppas den direkt, innan något annat (laddbox, effektavgift) hinner
        # vänta på svar. Resten av styrrundan sker som vanligt efteråt.
        urgent = self.controller
        if urgent is not None and getattr(urgent, "_charging", False):
            cap = getattr(urgent, "fuse_cap_kw", None)
            low = float(getattr(urgent, "min_grid_charge_kw", 0.0) or 0.0)
            if getattr(urgent, "house_over_fuse", False) or (cap is not None and not cap >= max(low, 0.05)):
                try:
                    await urgent.driver.normal()
                    urgent._charging = False
                    urgent.report.action, urgent.report.reason = "normal", "säkringen: nätladdningen stoppad direkt"
                except Exception as err:   # noqa: BLE001
                    _LOGGER.warning("Akut stopp av nätladdningen misslyckades: %s", err)
        try:
            await self._ev_tick(now, ev)
        except Exception as err:   # noqa: BLE001 - laddboxen får aldrig fälla resten av styrningen
            _LOGGER.warning("Billaddningsstyrningen misslyckades: %s", err)
        if self._ev_release_retry is not None:
            try:
                await self._ev_release_retry.release()
                if not self._ev_release_retry.we_turned_off:
                    self._ev_release_retry = None
            except Exception as err:   # noqa: BLE001 - laddboxen får aldrig fälla resten av styrningen
                _LOGGER.debug("Laddboxen kunde inte släppas än: %s", err)
        if self._release_retry is not None:
            # Styrningen gav upp men växelriktaren kunde inte släppas då: försök igen tills det går (var femte minut)
            await self._release_retry.tick(now, None, soc_pct=None, load_kw=0.0, ev_kw=None)
            if not self._release_retry.release_pending and not self._release_retry.verifying_release:
                self._release_retry = None
        try:
            await self._peak_tick(now)
        except Exception as err:   # noqa: BLE001 - effektavgiften får aldrig störa styrningen
            _LOGGER.warning("Effektavgiften misslyckades: %s", err)
        req = getattr(self, "_ev_current_req", None)
        if req is not None and hasattr(self, "ev_current"):
            try:
                mode, ev_now = req
                ctl_now = getattr(self, "ev_current", None)
                sw = self.hass.states.get(ctl_now.switch_entity) if ctl_now is not None and ctl_now.switch_entity else None
                # Ett stopp är bekräftat först när brytaren visar av OCH antingen bilens effektmätare visar att den
                # inte laddar, eller brytaren har visat av i två minuter (då syns en bil som ändå laddar i husets
                # mätning). En integration som visar "av" innan laddboxen faktiskt stannat räknas alltså inte som bevis.
                if sw is not None and sw.state == "off":
                    self._ev_off_since = getattr(self, "_ev_off_since", None) or now
                else:
                    self._ev_off_since = None
                off_since = getattr(self, "_ev_off_since", None)
                stop_ok = sw is not None and sw.state == "off" and not (ev_now is not None and ev_now > 0.3) and (
                    ev_now is not None or (off_since is not None and (now - off_since).total_seconds() >= 120))
                self._ev_stop_confirmed = stop_ok
                if mode == "off" and not stop_ok:
                    # Stoppet är inte bekräftat: strömmen hålls nere som om bilen laddade, aldrig full ström.
                    mode = "on"
                req = (mode, ev_now)
                if mode == "free":
                    # Laddboxen är släppt (gammal plan eller inget att styra), men säkringen gäller alltid: bilen
                    # räknas som laddande tills stoppet är bekräftat, och ryms inte ens minsta ström pausas den.
                    # Styr AXOS inte billaddningen alls (brytaren Styr billaddningen av) släpps strömmen.
                    charging = self.ev_charger is not None and not stop_ok
                    await self._ev_current_tick(charging, ev_now, allow_pause=self.ev_charger is not None)
                else:
                    await self._ev_current_tick(mode == "on", ev_now)
            except Exception as err:   # noqa: BLE001 - laddströmmen får aldrig störa resten
                _LOGGER.warning("Laddströmmen kunde inte ställas in: %s", err)
        # En gemensam budget: den ström bilen just fått reserveras innan batteriet får sitt tak, så att samma lediga
        # marginal aldrig delas ut två gånger i samma minut. Det bilen redan drar syns i husets last och är redan med.
        ctl, ctrl = getattr(self, "ev_current", None), self.controller
        switch = self.hass.states.get(ctl.switch_entity) if ctl is not None and ctl.switch_entity else None
        stopped = bool(getattr(self, "_ev_stop_confirmed", False)) and switch is not None and switch.state == "off"
        if ctl is not None and ctrl is not None and req and not stopped:
            # Bilens tillkommande ström per fas (det som inte redan syns i mätningen) reserveras tills stoppet är
            # bekräftat, även under en säkringspaus som laddboxen inte lytt. En bil på en fas kan ligga på den mest
            # belastade fasen; batteriet (tre faser, jämnt) får då bara det som ryms på just den fasen.
            measured_a = max(0.0, req[1] or 0.0) / (ctl.phases * 0.23)
            extra_a = max(0.0, ctl.assumed_a() - measured_a)
            if extra_a > 0:
                room = getattr(self.fuse_guard, "charge_room_kw", None)
                if room is not None:
                    cap = max(0.0, room - extra_a * self.fuse_guard.phases * 0.23)
                    ctrl.fuse_cap_kw = round(cap if ctrl.fuse_cap_kw is None else min(ctrl.fuse_cap_kw, cap), 2)
                if ctrl.peak_cap_kw is not None:                   # effektgränsen räknas på total effekt
                    ctrl.peak_cap_kw = round(max(0.0, ctrl.peak_cap_kw - extra_a * ctl.phases * 0.23), 2)
        # Batteriet styrs innan något som inte är bråttom (notiser, jämförelsen, energiräkningen): en sänkning från
        # säkringsskyddet får aldrig vänta på att något annat sparas eller skickas.
        ctrl_now = self.controller
        if ctrl_now:
            soc = _num(self.hass, conf.get(CONF_SOC_ENTITY))
            soc_st = self.hass.states.get(conf.get(CONF_SOC_ENTITY) or "")
            if soc_st is not None and str(soc_st.attributes.get("unit_of_measurement") or "").strip() not in ("", "%"):
                soc = None                  # en batterinivå i t.ex. kWh är ingen procentsats: räknas som saknad
            load = _kw(self.hass, conf.get(CONF_LOAD_ENTITY))
            decision = (self.data or {}).get("optimizer", {}).get("current_decision") or {}
            try:
                # Provladdning och inlärning följer samma kvart som styrningen (den som pågår just nu).
                from .controller import current_decision as _now_slot
                decision = _now_slot(self.data, now) or {}
            except (ImportError, KeyError):     # fristående körning (testverktyg) utan paket: planens beslut gäller
                pass
            try:
                self._probe_power(now, soc, decision)
            except Exception as err:   # noqa: BLE001 - provladdningen får aldrig stoppa styrningen
                _LOGGER.debug("Provladdning: %s", err)
            if self.model.ev._sessions:
                ctrl_now.ev.cfg.threshold_kw = self.model.ev.threshold_kw    # lärd tröskel från bilens verkliga laddning
            # En plan räknad i en annan valuta än Home Assistants nu (valutan har bytts) styr inte: priserna i den
            # betyder något annat. Utan plan håller styrningen batteriet (som när planen är för gammal).
            home_cur = str(getattr(getattr(self.hass, "config", None), "currency", "") or "").upper() or None
            plan_cur = (self.data or {}).get("currency")
            control_plan = None if (home_cur and plan_cur and plan_cur != home_cur) else self.data
            await ctrl_now.tick(
                now, control_plan, soc_pct=soc, load_kw=load if load is not None else 0.0,
                ev_kw=ev, buy_price=decision.get("buy_price_sek_kwh"))
        # Det som inte är bråttom, efter styrningen.
        try:
            await self._ev_alert(now)
        except Exception as err:   # noqa: BLE001 - en notis får aldrig störa styrningen
            _LOGGER.debug("Billarmet: %s", err)
        try:
            self._comparison_tick(now)
            await self.async_save_comparison()
        except Exception as err:   # noqa: BLE001 - jämförelsen får aldrig störa styrningen
            _LOGGER.warning("Jämförelsen misslyckades: %s", err)
        try:
            if hasattr(self, "energy"):
                await self._energy_tick(now)
        except Exception as err:   # noqa: BLE001 - energiräkningen får aldrig störa styrningen
            _LOGGER.debug("Energiräkningen: %s", err)
        try:
            if hasattr(self, "install_check"):
                await self._install_tick(now)
        except Exception as err:   # noqa: BLE001 - kontrollen får aldrig störa styrningen
            _LOGGER.debug("Kontrollen efter installationen: %s", err)
        try:
            await self._watch_inputs(now)
        except Exception as err:   # noqa: BLE001 - vakten får aldrig störa styrningen
            _LOGGER.debug("Kontaktvakten: %s", err)
        if not ctrl_now or self.controller is not ctrl_now:
            return          # styrningen var av, eller stängdes av medan växelriktaren svarade
        self._learn_power(now, soc, decision)
        await self._watch_charging(now, soc, decision)
        await self._watch_conflict(now)
        report = ctrl_now.report
        if report.gave_up and not self._gave_up_alerted:
            # Styrningen behålls: den försöker själv släppa växelriktaren och tar tillbaka styrningen när den svarar igen.
            self._gave_up_alerted = True
            when = report.resume_at.astimezone().strftime("%H:%M") if report.resume_at else self._tr("snart", "soon")
            await async_alert(
                self.hass, self.conf, self._tr("⚠️ AXOS styr inte just nu", "⚠️ AXOS is not controlling right now"),
                self._tr(
                    "Växelriktaren svarade inte tre gånger i rad, så AXOS släppte den till normalläge. "
                    f"AXOS försöker ta tillbaka styrningen automatiskt kl. {when}, och väntar längre för varje försök "
                    "som misslyckas (högst en timme). Händer det ofta: kontrollera anslutningen till växelriktaren.",
                    "The inverter did not answer three times in a row, so AXOS released it to normal mode. AXOS will "
                    f"try to take control back automatically at {when}, and waits longer after each failed attempt "
                    "(at most an hour). If this happens often, check the connection to the inverter."),
                "axos_energy_gave_up", urgent=True)
            self.async_update_listeners()
        elif not report.gave_up and self._gave_up_alerted:
            self._gave_up_alerted = False
            self.async_update_listeners()

    async def _watch_conflict(self, now) -> None:
        """Säg till en gång om något annat (appen, molnet, ett annat system) ändrar det AXOS skriver."""
        guard = getattr(getattr(self.controller, "driver", None), "guard", None)
        if guard is None or not hasattr(guard, "conflict"):
            return
        conflict = guard.conflict(now)
        if conflict and not self._conflict_alerted:
            self._conflict_alerted = True
            names = {"work_mode": ("arbetsläget", "the work mode"), "force_charge_power": ("laddeffekten", "the charge power"),
                     "min_soc_on_grid": ("lägsta batterinivån", "the minimum battery level"),
                     "max_discharge_current": ("urladdningsströmmen", "the discharge current"),
                     "feed_in": ("inmatningen", "the feed-in"), "min_soc": ("lägsta batterinivån", "the minimum battery level")}
            keys = sorted(getattr(guard, "_noticed", ()) or ())
            what = ", ".join(self._tr(*names[k]) if k in names else k for k in keys) or self._tr("inställningarna",
                                                                                                "the settings")
            await async_alert(
                self.hass, self.conf, self._tr("⚠️ AXOS: någon annan styr växelriktaren",
                                               "⚠️ AXOS: something else is controlling the inverter"),
                self._tr(
                    f"Något annat än AXOS har ändrat {what} flera gånger den senaste timmen. Det kan vara "
                    "tillverkarens app eller moln (till exempel FoxESS Reserv, Lägesplanerare eller AI-läge), en "
                    "automation eller ett annat styrsystem. AXOS skriver nu högst var femtonde minut i stället för att "
                    "motarbeta det andra. Bestäm vilket system som ska styra och stäng av det andra.",
                    f"Something other than AXOS has changed {what} several times in the last hour. It may be the "
                    "manufacturer's app or cloud (for example FoxESS Back-up, Mode Scheduler or AI mode), an "
                    "automation or another control system. AXOS now writes at most every fifteen minutes instead of "
                    "fighting it. Decide which system should control and switch the other one off."),
                "axos_energy_conflict", urgent=True)
        elif not conflict and self._conflict_alerted:
            self._conflict_alerted = False

    async def _watch_inputs(self, now) -> None:
        """Säg till när kontakten med växelriktaren (eller elpriset) är borta, och vilken integration det gäller."""
        try:
            from .core.connection_watch import BACK, LOST, ConnectionWatch, Source
            from homeassistant.helpers import entity_registry as _er
        except (ImportError, KeyError):
            return
        watch = getattr(self, "_conn_watch", None)
        if watch is None:
            watch = self._conn_watch = ConnectionWatch()
        if self.english:
            watch.text_unavailable, watch.text_stale = "{label} is unavailable", "{label} has not updated since {time}"
        conf = self.conf
        wanted = [(conf.get(CONF_SOC_ENTITY), self._tr("batterinivån", "the battery level"), timedelta(minutes=30)),
                  (conf.get(CONF_LOAD_ENTITY), self._tr("husets effekt", "the house power"), timedelta(minutes=15)),
                  (self.model.battery_power_entity() if hasattr(self, "model") else None,
                   self._tr("batteriets effekt", "the battery power"), timedelta(minutes=15)),
                  (conf.get(CONF_PRICE_ENTITY), self._tr("elpriset", "the electricity price"), timedelta(days=2))]
        registry = _er.async_get(self.hass)
        sources, done = [], set()
        for entity_id, label, stale in wanted:
            if not entity_id or entity_id in done:
                continue
            done.add(entity_id)
            st = self.hass.states.get(entity_id)
            integration = ""
            reg = registry.async_get(entity_id)
            if reg is not None:
                entry = self.hass.config_entries.async_get_entry(reg.config_entry_id) if reg.config_entry_id else None
                integration = (entry.title if entry and entry.title else reg.platform) or ""
            if st is None or st.state in ("unavailable", "unknown"):
                sources.append(Source(entity_id, label, integration, False,
                                      getattr(st, "last_changed", None), stale))
                continue
            last = getattr(st, "last_reported", None) or st.last_updated
            sources.append(Source(entity_id, label, integration, True, last, stale))
        # Hela integrationen bakom batterinivån: har inget av dess värden (spänning, frekvens, temperatur …) rapporterats
        # på tio minuter har kontakten med växelriktaren försvunnit, även om sensorerna fortfarande står som
        # tillgängliga med sina gamla värden (31 dec 2026: AXOS visade REALTID medan allt stod still i timmar).
        soc_reg = registry.async_get(conf.get(CONF_SOC_ENTITY) or "")
        if soc_reg is not None and soc_reg.config_entry_id:
            newest, any_ok, title = None, False, soc_reg.platform or ""
            entry = self.hass.config_entries.async_get_entry(soc_reg.config_entry_id)
            if entry is not None and entry.title:
                title = entry.title
            for ent in _er.async_entries_for_config_entry(registry, soc_reg.config_entry_id):
                st = self.hass.states.get(ent.entity_id)
                if st is None or st.state in ("unavailable", "unknown"):
                    continue
                any_ok = True
                last = getattr(st, "last_reported", None) or st.last_updated
                if newest is None or last > newest:
                    newest = last
            if any_ok:
                sources.append(Source(f"{soc_reg.config_entry_id}:alla", self._tr(f"värdena från {title}", f"the values from {title}"), title, True,
                                      newest, timedelta(minutes=10), counts_alone=True))
        event = watch.observe(now, sources)
        where = self._tr(" och ", " and ").join(watch.integrations) or self._tr("en sensor", "a sensor")
        if event == LOST:
            controlling = self.controller is not None
            lines = "\n".join(f"- {p[0].upper()}{p[1:]}" for p in watch.problems)
            todo = self._tr(
                ("Utan de här värdena kan AXOS inte planera eller styra rätt. Blir de för gamla slutar AXOS planera, "
                 "och växelriktaren fortsätter då i det läge den har." if controlling else
                 "Utan de här värdena kan AXOS inte planera rätt."),
                ("Without these values AXOS cannot plan or control correctly. If they get too old AXOS stops "
                 "planning, and the inverter then stays in its current mode." if controlling else
                 "Without these values AXOS cannot plan correctly."))
            await async_alert(
                self.hass, self.conf, self._tr(f"⚠️ AXOS: ingen kontakt med {where}", f"⚠️ AXOS: no connection with {where}"),
                self._tr(f"{lines}\n\n{todo} Kontrollera integrationen {where} (Inställningar → Enheter och tjänster, "
                         "ladda om den) och kopplingen till växelriktaren, till exempel Modbus-adaptern.",
                         f"{lines}\n\n{todo} Check the {where} integration (Settings → Devices & services, reload "
                         "it) and the connection to the inverter, for example the Modbus adapter."),
                "axos_energy_no_contact", urgent=controlling)
            self.async_update_listeners()
        elif event == BACK:
            persistent_notification.async_dismiss(self.hass, "axos_energy_no_contact")
            await async_alert(self.hass, self.conf, self._tr("✅ AXOS: kontakten är tillbaka", "✅ AXOS: connection is back"),
                              self._tr("Alla värden från växelriktaren och elpriset kommer in igen.",
                                       "All values from the inverter and the electricity price are coming in again."),
                              "axos_energy_contact_back")
            self.async_update_listeners()

    async def _watch_charging(self, now, soc, decision) -> None:
        """Säg till om batteriet inte laddar trots att AXOS har beordrat nätladdning (en gång per episod)."""
        ctrl = self.controller
        charging = bool(ctrl and ctrl.report.action == "grid_charge")
        commanded = float((decision or {}).get("axos_power_kw") or 0.0) if charging else 0.0
        if charging and commanded <= 0:
            # Skyddsnätet laddar utan att planen har bett om det: vakta effekten AXOS faktiskt skrev.
            commanded = float(getattr(getattr(ctrl, "driver", None), "last_charge_kw", None) or 0.0)
        if charging and getattr(ctrl, "fuse_cap_kw", None) is not None:
            commanded = min(commanded, ctrl.fuse_cap_kw)
        actual = power_kw(self.hass, self.model.battery_power_entity()) if charging else None
        new = self.charge_watch.observe(now, charging, commanded, actual, soc)
        if new == NOT_CHARGING:
            level = self.charge_watch.level_pct
            await async_alert(
                self.hass, self.conf, self._tr("⚠️ AXOS: batteriet laddar inte", "⚠️ AXOS: the battery is not charging"),
                self._tr(
                    f"AXOS har beordrat nätladdning, men batteriet tar inte emot någon laddning (nivån står på "
                    f"{level:.0f} %). Växelriktaren har tagit emot kommandot men följer det inte. Vanliga orsaker: ett "
                    "läge eller schema i tillverkarens app eller moln ligger över (till exempel FoxESS Reserv, "
                    "Lägesplanerare eller AI-läge), ett larm i växelriktaren, eller att batteriet är för kallt för att "
                    "ta emot laddning. AXOS fortsätter enligt planen och säger till igen om det händer på nytt efter "
                    "att det har fungerat.",
                    f"AXOS ordered grid charging, but the battery is not taking any charge (level stays at "
                    f"{level:.0f} %). The inverter accepted the command but does not follow it. Common causes: a mode "
                    "or schedule in the manufacturer's app or cloud takes priority (for example FoxESS Back-up, Mode "
                    "Scheduler or AI mode), an alarm in the inverter, or a battery too cold to accept charge. AXOS "
                    "carries on with the plan and tells you again if it happens after it has worked."),
                "axos_energy_not_charging", urgent=True)
            self.async_update_listeners()
        elif new == OK:
            persistent_notification.async_dismiss(self.hass, "axos_energy_not_charging")
            self.async_update_listeners()

    @property
    def conf(self) -> dict[str, Any]:
        return {**self.entry.data, **self.entry.options}

    def _planner_cfg(self) -> dict[str, float]:
        conf = self.conf
        cfg = {k: float(conf[k]) for k in planner.DEFAULTS if k in conf}
        # Kapacitet: AXOS egen mätning går före inskrivet värde så snart den är tillförlitlig, och Auto (0) är
        # alltid mätt eller hämtat värde. Inskrivet värde används bara medan AXOS fortfarande lär sig.
        cfg["battery_capacity_kwh"] = self.model.capacity.effective_kwh
        # Buffert över lägsta nivån: via molnet kommer kommandon fram sent och ibland inte alls, så där håller planen
        # 2 procentenheter extra. Lokalt (Modbus) räcker lägsta nivån, skyddsnätet vid 1 under den finns för båda.
        cfg["soc_reserve_pct"] = 2.0 if conf.get(CONF_INVERTER) == INVERTER_FOXESS_CLOUD else 0.0
        # Verkningsgrad: AXOS egen mätning (tur och retur ur energiräknarna) går före det inskrivna när den är tillförlitlig.
        learned_eff = self.model.efficiency.per_direction()
        if learned_eff is not None:
            cfg["charge_efficiency"] = cfg["discharge_efficiency"] = learned_eff
        start = resolve_start_kw(conf.get(CONF_MAX_POWER), conf.get(CONF_MAX_POWER_DETECTED))
        calibrate = bool(conf.get(CONF_POWER_CALIBRATE, True))
        if calibrate and self.model.power is None:
            self.model.init_power(start, hard_max_kw=min(MAX_POWER_KW, self.model.capacity.effective_kwh * MAX_C_RATE))
        # Planen räknar bara med effekt som batteriet bevisligen klarat, aldrig med ett pågående provvärde.
        cfg["max_battery_power_kw"] = self.model.power.planning_kw if (calibrate and self.model.power) else start
        if self.model.standby.kw is not None:                       # uppmätt egen förbrukning ersätter startvärdet
            cfg["battery_standby_kw"] = self.model.standby.kw
        # Fart-zoner: uppmätt effekt nära fullt (78–90 % och 90–100 %), så att planen inte räknar med full fart dit upp.
        for at, kw in self.model.zones.points(cfg["max_battery_power_kw"])[1:]:
            cfg[f"taper_{int(at)}_kw"] = kw
        cfg["price_all_in"] = 1.0 if getattr(self, "_price_all_in", False) else 0.0
        if "degradation_sek_per_kwh" not in conf:
            from .core.money import default_wear
            cfg["degradation_sek_per_kwh"] = default_wear(getattr(getattr(self.hass, "config", None), "currency", None))
        # Avgifterna gäller valutan de sparades i (före 4.0 alltid kronor). Har Home Assistant bytt valuta sedan dess
        # används de inte (de skulle betyda något helt annat) och AXOS planerar inte förrän de sparats om.
        from .core.money import valid_currency
        fee_cur = valid_currency(conf.get("fee_currency")) or "SEK"
        home_cur = valid_currency(getattr(getattr(self.hass, "config", None), "currency", None))
        self._fee_currency_mismatch = (fee_cur, home_cur) if home_cur and home_cur != fee_cur else None
        if self._fee_currency_mismatch:
            # Planen räknas ändå inte (se _async_update_data); avgifterna nollas så att inget annat använder dem.
            for key in ("buy_trade_fee_sek_kwh", "grid_transfer_ex_vat_sek_kwh", "energy_tax_inc_vat_sek_kwh",
                        "sell_deduction_sek_kwh", "sell_grid_benefit_sek_kwh"):
                cfg[key] = 0.0
        if conf.get(CONF_QUIET_HOURS):
            cfg["night_lock"] = 1.0
            cfg["night_lock_start_h"] = float(conf.get(CONF_QUIET_START, 22))
            cfg["night_lock_end_h"] = float(conf.get(CONF_QUIET_END, 6))
        return sanitize_cfg(cfg)

    def _check_currency(self, got: Any) -> None:
        """Priskällans valuta måste vara Home Assistants (avgifterna i AXOS anges i den). Annars planerar AXOS inte:
        en plan med priser i euro och avgifter i kronor vore fel."""
        mine = str(getattr(self.hass.config, "currency", "") or "").strip().upper()
        theirs = str(got.currency or "").strip().upper()
        if mine and theirs and mine != theirs:
            raise ValueError(f"priskällan ({got.source}) anger priser i {theirs}, men Home Assistant använder {mine}. "
                             "Byt valuta i källan eller i Home Assistant (Inställningar → System → Allmänt)")

    def _tax_reminder(self, now) -> None:
        """Den första veckan i januari: en påminnelse om att kontrollera energiskatt och avgifter, en gång per år
        (de ändras oftast vid årsskiftet och AXOS kan inte läsa dem någonstans)."""
        local = now.astimezone()
        if local.month != 1 or local.day > 7 or getattr(self, "_tax_reminded", None) == local.year:
            return
        self._tax_reminded = local.year
        sv = str(getattr(self.hass.config, "language", "") or "").lower().startswith("sv")
        persistent_notification.async_create(
            self.hass,
            (f"Nytt år: energiskatt och elnätsavgifter ändras ofta vid årsskiftet. Kontrollera värdena mot din "
             f"första faktura för {local.year} under Inställningar → AXOS → Konfigurera → Avgifter. AXOS kan inte "
             f"själv se om de ändrats.") if sv else
            (f"New year: energy tax and grid fees often change at the turn of the year. Check the values against "
             f"your first {local.year} bill under Settings → AXOS → Configure → Fees. AXOS cannot detect such "
             f"changes itself."),
            title="AXOS: " + ("kontrollera avgifterna" if sv else "check your fees"),
            notification_id="axos_energy_yearly_fees")

    async def _async_update_data(self) -> dict[str, Any]:
        # Valutan läses innan något räknas: planen märks med den valuta priserna och avgifterna hämtades i, även om
        # Home Assistants valuta skulle bytas medan planen räknas (då gäller planen inte, se styrningens kontroll).
        plan_currency = str(getattr(getattr(self.hass, "config", None), "currency", "") or "").upper() or None
        try:
            conf = self.conf
            now = datetime.now().astimezone()
            try:
                self._tax_reminder(now)
            except Exception:   # noqa: BLE001 - en påminnelse får aldrig stoppa planen
                pass
            prices = None
            self._price_all_in = False
            if core_nordpool_entry(self.hass, conf[CONF_PRICE_ENTITY]):
                prices = await self._core_prices.get(conf[CONF_PRICE_ENTITY], float(conf.get("vat_multiplier", 1.25)), now)
            else:
                from . import price_sources
                got = await price_sources.async_read(self.hass, conf[CONF_PRICE_ENTITY],
                                                     float(conf.get("vat_multiplier", 1.25)), now)
                if got is not None:
                    self._check_currency(got)
                    self._price_all_in = got.kind == price_sources.ALL_IN
                    self.price_source = got.source
                    prices = got.as_live()
            live = build_live_input(self.hass, conf, prices)
            self._spot_quarters = live.get("prices") or {}      # hela dygnets priser (även det som redan passerat)
            self._spot_quarters_cur = plan_currency
            live["ev"] = self.ev_request(now)
            peak_rules = PeakRules.from_conf(conf)
            if peak_rules.enabled:
                self.peak.rules = peak_rules
                zone = _zoneinfo(self.hass.config.time_zone)
                local_now = now.astimezone(zone) if zone else now
                live["peak_input"] = lambda starts: plan_input(peak_rules, self.peak, starts, local_now, zone)
            for text in self.model.feed_battery(now, live["measurements"]["soc_pct"]):
                persistent_notification.async_create(
                    self.hass, text, title="AXOS: batteriet", notification_id=f"axos_energy_capacity_{now.date()}")
            self.model.seen(now)
            self.model.overrides = {
                "power": conf.get(CONF_BATTERY_POWER_ENTITY), "charged": conf.get(CONF_CHARGED_ENTITY),
                "discharged": conf.get(CONF_DISCHARGED_ENTITY), "temp": conf.get(CONF_TEMP_ENTITY)}
            if not self.model.type_noted:
                self.model.type_noted = self.model._dirty = True
                note = battery_type_note(conf.get(CONF_BATTERY_TYPE), conf.get("soc_max_pct"))
                if note:
                    persistent_notification.async_create(self.hass, note, title="AXOS: batterityp",
                                                         notification_id="axos_energy_battery_type")
            for title, text, nid in self.model.review_detection(now):
                persistent_notification.async_create(self.hass, text, title=title, notification_id=nid)
            await self.model.async_save(now)
            load_history, legacy_solar, self.history_source = await async_load_history(
                self.hass, conf[CONF_LOAD_ENTITY], conf.get(CONF_EV_ENTITY))
            watts = await async_solar_watts(self.hass, conf, self._open_meteo)
            if not watts and not self._no_solar_told and not self.hass.config_entries.async_entries("forecast_solar"):
                self._no_solar_told = True
                persistent_notification.async_create(
                    self.hass,
                    self._tr("AXOS får sin solprognos från Forecast.Solar, men den integrationen är inte installerad. Utan "
                             "en solprognos planerar AXOS som om solen aldrig sken, och planen blir sämre. Två sätt att fixa "
                             "det: lägg till Forecast.Solar under Inställningar → Enheter och tjänster → Lägg till "
                             "integration (https://www.home-assistant.io/integrations/forecast_solar/) och ange panelernas "
                             "lutning, riktning och effekt, eller välj Open-Meteo (https://open-meteo.com/) som solkälla "
                             "under AXOS → Konfigurera och ange panelerna där. AXOS lär sig sedan hur din anläggning "
                             "faktiskt producerar jämfört med prognosen.",
                             "AXOS gets its solar forecast from Forecast.Solar, but that integration isn't installed. Without "
                             "a solar forecast AXOS plans as if the sun never shone, and the plan gets worse. Two ways to fix "
                             "it: add Forecast.Solar under Settings → Devices & services → Add integration "
                             "(https://www.home-assistant.io/integrations/forecast_solar/) and enter the panels' tilt, "
                             "direction and power, or choose Open-Meteo (https://open-meteo.com/) as solar source under "
                             "AXOS → Configure and enter the panels there. AXOS then learns how your system actually "
                             "produces compared with the forecast."),
                    title=self._tr("AXOS: solprognos saknas", "AXOS: solar forecast missing"), notification_id="axos_energy_no_solar_forecast")
            live["solar_forecast"] = {"watts": watts}
            self._solar_watts = watts
            # Första gången (ingen sparad solhistorik) tar vi med äldre AXOS observationer.
            observations = [] if self._solar_state.exists() else list(legacy_solar)
            new = observation(now, watts, _kw(self.hass, conf.get(CONF_SOLAR_ENTITY)))
            if new:
                observations.append(new)
            plan_cfg = self._planner_cfg()
            if getattr(self, "_fee_currency_mismatch", None):
                old_cur, new_cur = self._fee_currency_mismatch
                raise ValueError(f"avgifterna är sparade i {old_cur} men Home Assistant använder nu {new_cur}. Öppna "
                                 "AXOS → Konfigurera → Avgifter och Såld el, kontrollera beloppen i den nya valutan "
                                 "och spara")
            result = await self.hass.async_add_executor_job(
                planner.build_simulation, live, load_history, observations,
                self._solar_state, now, plan_cfg, self.last_mode,
            )
        except (ValueError, RuntimeError, KeyError) as err:
            raise UpdateFailed(f"planen kunde inte räknas: {err}") from err
        self.last_mode = result["optimizer"]["current_decision"]["axos_mode"]
        result["currency"] = plan_currency
        return result
