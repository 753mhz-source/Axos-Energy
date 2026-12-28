"""Kopplar anläggningsmodellen (core/installation_model.py) till Home Assistant: mätvärden in, sparat tillstånd ut."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .core.installation_model import CapacityEstimator, EfficiencyEstimator, EvProfile, WarningPolicy
from .core.charge_zones import ChargeZones
from .core.standby import StandbyLearner
from .core.power_learn import PowerLimitLearner

_LOGGER = logging.getLogger(__name__)

# Påminnelser om saknade sensorer: tätt i början, sedan glesare tills det blir tyst. Dag efter installation.
MISSING_SCHEDULE_DAYS = (0, 1, 2, 4, 7, 14, 30)

_PERIOD_WORDS = ("today", "daily", "day", "week", "month", "year", "yesterday", "idag", "dag")


def _number(state: Any) -> float | None:
    try:
        value = float(state.state)
    except (TypeError, ValueError, AttributeError):
        return None
    return value if value == value and abs(value) != float("inf") else None


def _text(state: Any) -> str:
    return f"{state.entity_id} {state.attributes.get('friendly_name', '')}".lower()


def _device(hass: HomeAssistant, entity_id: str) -> str | None:
    """Enheten (växelriktaren) en sensor hör till, om registret vet det."""
    try:
        from homeassistant.helpers import entity_registry as er
        entry = er.async_get(hass).entities.get(entity_id)
    except Exception:   # noqa: BLE001 - utan register gissar AXOS som förut
        return None
    return getattr(entry, "device_id", None) if entry is not None else None


def find_energy_counters(hass: HomeAssistant) -> tuple[str | None, str | None]:
    """Batteriets totala energiräknare (laddat, urladdat) i kWh. Räknare per dygn eller månad duger inte.

    Båda räknarna måste höra till samma enhet: laddat från en växelriktare och urladdat från en annan ger ingen
    kapacitet. Finns inget par på samma enhet används inga räknare (kunden kan peka ut dem själv)."""
    found: dict[Any, dict[str, tuple]] = {}
    for st in hass.states.async_all("sensor"):
        if st.attributes.get("unit_of_measurement", "").lower() not in ("kwh", "wh") or _number(st) is None:
            continue
        if st.attributes.get("state_class") not in ("total", "total_increasing"):
            continue
        text = _text(st)
        if "battery" not in text and "batter" not in text or any(w in text for w in _PERIOD_WORDS):
            continue
        if any(w in text for w in ("grid", "ev_", "charger", "emhass")):
            continue
        key = (0 if "foxess" in text else 1, len(st.entity_id), st.entity_id)
        kind = "d" if "discharge" in text else "c" if "charge" in text else None
        if kind is None:
            continue
        group = found.setdefault(_device(hass, st.entity_id), {})
        if kind not in group or key < group[kind][0]:
            group[kind] = (key, st.entity_id)
    def same_battery(dev, c: str, d: str) -> bool:
        # Samma registrerade enhet, eller (utan register) samma namn där bara charge/discharge skiljer.
        return dev is not None or c.replace("charge", "discharge") == d
    pairs = [(min(g["c"][0], g["d"][0]), g["c"][1], g["d"][1]) for dev, g in found.items()
             if "c" in g and "d" in g and same_battery(dev, g["c"][1], g["d"][1])]
    if len(pairs) == 1:
        return pairs[0][1], pairs[0][2]
    # Två kompletta par (två batterier) eller inget par från samma batteri: AXOS gissar inte (kunden pekar ut dem).
    return None, None


def counter_kwh(hass: HomeAssistant, entity_id: str | None) -> float | None:
    st = hass.states.get(entity_id) if entity_id else None
    value = _number(st) if st else None
    if value is None:
        return None
    unit = str(st.attributes.get("unit_of_measurement", "") or "").strip().lower()
    if unit == "wh":
        return value / 1000
    if unit == "mwh":
        return value * 1000
    return value if unit in ("kwh", "") else None     # en effekt (W) eller annat är ingen energiräknare


def find_battery_power(hass: HomeAssistant) -> str | None:
    """Batteriets effektsensor, oavsett hur märket anger den (laddeffekt för sig, eller en sensor med tecken).

    Vi vill ha hur hårt batteriet LADDAS. Därför: en sensor som bara gäller laddning föredras, annars en sensor med
    tecken (där absolutvärdet används medan vi laddar). Sensorer som bara gäller urladdning, per dygn eller i
    energi används aldrig.
    """
    best = None
    devices: set = set()
    for st in hass.states.async_all("sensor"):
        unit = str(st.attributes.get("unit_of_measurement", "")).lower()
        if unit not in ("w", "kw") or _number(st) is None:
            continue
        text = _text(st)
        if "batter" not in text or any(w in text for w in _PERIOD_WORDS + ("discharge", "grid", "ev_", "emhass", "limit", "max")):
            continue
        key = (0 if "charge" in text else 1, 0 if "foxess" in text else 1, len(st.entity_id), st.entity_id)
        dev = _device(hass, st.entity_id)
        devices.add(dev)
        if best is None or key < best[0]:
            best = (key, st.entity_id)
    # Batterisensorer från flera enheter (två växelriktare), eller registrerade sensorer blandat med okända: AXOS kan
    # inte veta vilken som styrs. Kunden pekar ut den.
    if len(devices - {None}) > 1 or (None in devices and len(devices) > 1):
        return None
    return best[1] if best else None


def power_kw(hass: HomeAssistant, entity_id: str | None) -> float | None:
    st = hass.states.get(entity_id) if entity_id else None
    value = _number(st) if st else None
    if value is None:
        return None
    unit = str(st.attributes.get("unit_of_measurement") or "").strip().lower()
    if unit == "w":
        return abs(value) / 1000
    if unit == "kw":
        return abs(value)
    if unit == "mw":
        return abs(value) * 1000
    if unit:
        return None                 # en annan uttalad enhet (kWh, %, V …) är ingen effekt
    # Ingen enhet: ett hushållsbatteri ligger på högst några tiotal kW, så ett större tal är watt.
    return abs(value) / 1000 if abs(value) > 100 else abs(value)


def find_temperature(hass: HomeAssistant) -> float | None:
    """Batteriets temperatur om det finns en sensor, annars utomhustemperatur från väder. Annars None (då gäller årstid)."""
    for st in hass.states.async_all("sensor"):
        if st.attributes.get("device_class") == "temperature" and _number(st) is not None:
            text = _text(st)
            if "battery" in text or "bms" in text:
                value = _number(st)
                return (value - 32) * 5 / 9 if "f" in str(st.attributes.get("unit_of_measurement", "")).lower() else value
    for st in hass.states.async_all("weather"):
        try:
            value = float(st.attributes.get("temperature"))
        except (TypeError, ValueError):
            continue
        if "f" in str(st.attributes.get("temperature_unit", "")).lower():
            value = (value - 32) * 5 / 9
        return value
    return None


class ModelRuntime:
    def __init__(self, hass: HomeAssistant, entry_id: str, *, nominal_kwh: float, auto: bool,
                 charge_eff: float, discharge_eff: float) -> None:
        self.hass = hass
        self.auto = auto
        self.capacity = CapacityEstimator(
            nominal_kwh=nominal_kwh if nominal_kwh > 0 else 10.0, auto=auto,
            charge_efficiency=charge_eff, discharge_efficiency=discharge_eff,
            northern=hass.config.latitude >= 0)
        self.efficiency = EfficiencyEstimator(nominal=(charge_eff * discharge_eff) ** 0.5)
        self.ev = EvProfile()
        self.warnings = WarningPolicy()
        self._store = Store(hass, 1, f"axos_energy_model_{entry_id}")
        self._dirty = False
        self._last_save: datetime | None = None
        self.counters: tuple[str | None, str | None] = (None, None)
        self.power: PowerLimitLearner | None = None
        self.zones = ChargeZones()            # fart-zoner: hur mycket batteriet tar nära fullt
        self.standby = StandbyLearner()       # batteriets egen förbrukning när det står still
        self.overrides: dict[str, str | None] = {}      # sensorer som kunden själv pekat ut
        self.missing_idx = -1                 # senast skickade påminnelse i MISSING_SCHEDULE_DAYS
        self.thanked = False
        self.type_noted = False
        self._saved_power: float | None = None
        self.first_seen: datetime | None = None

    async def async_load(self) -> None:
        try:
            saved = await self._store.async_load() or {}
        except Exception as err:   # noqa: BLE001 - en trasig sparfil får aldrig stoppa AXOS: den lär om i stället
            _LOGGER.warning("Den sparade inlärningen gick inte att läsa, AXOS lär om: %s", err)
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        def part(key: str) -> dict | None:
            value = saved.get(key)
            return value if isinstance(value, dict) else None      # fel form (till exempel en lista): lär om
        for obj, key in ((self.capacity, "capacity"), (self.efficiency, "efficiency"), (self.ev, "ev"),
                         (self.zones, "charge_zones"), (self.standby, "standby")):
            try:
                obj.restore(part(key))
            except Exception as err:   # noqa: BLE001 - en trasig del får aldrig stoppa resten
                _LOGGER.warning("Sparad inlärning (%s) gick inte att läsa, AXOS lär om den: %s", key, err)
                try:
                    obj.restore(None)
                except Exception:   # noqa: BLE001
                    pass
        self._sync_efficiency()
        try:
            self.warnings = WarningPolicy.from_state(part("warnings") or {})
        except Exception:   # noqa: BLE001
            self.warnings = WarningPolicy.from_state({})
        try:
            self.missing_idx = int(saved.get("missing_idx", -1))
        except (TypeError, ValueError, OverflowError):
            self.missing_idx = -1
        self.thanked = bool(saved.get("thanked"))
        self.type_noted = bool(saved.get("type_noted"))
        try:
            # Före 2.3.5 räknade inlärningen inte med växelriktarens omvandlingsförlust, och före 2.3.10 kunde batteriets
            # inbromsning mot fullt tas för ett tak. Båda kunde spara en för låg gräns. De gamla nycklarna
            # ("power_limit_kw", "power_limit_v2_kw") läses därför inte: AXOS börjar om från startvärdet.
            self._saved_power = float(saved["power_limit_v3_kw"]) if saved.get("power_limit_v3_kw") else None
            self._saved_probe_day = str(saved["power_probe_day"]) if saved.get("power_probe_day") else None
            self._written_probe_day = self._saved_probe_day
            self.first_seen = datetime.fromisoformat(saved["first_seen"]) if saved.get("first_seen") else None
        except (TypeError, ValueError):
            self._saved_power, self.first_seen = None, None

    async def async_save(self, now: datetime, force: bool = False) -> None:
        probe_day = (getattr(self.power, "_probe_day", None) if self.power
                     else getattr(self, "_saved_probe_day", None))
        if probe_day != getattr(self, "_written_probe_day", None):
            force = True        # en provladdning har startat: sparas direkt, så att en omstart inte ger en till samma dygn
        if not (self._dirty or force):
            return
        if not force and self._last_save and (now - self._last_save).total_seconds() < 600:
            return                                    # skriv sparat tillstånd högst var tionde minut
        self._written_probe_day = probe_day
        await self._store.async_save({"capacity": self.capacity.to_state(), "efficiency": self.efficiency.to_state(),
                                      "ev": self.ev.to_state(), "charge_zones": self.zones.to_state(),
                                      "standby": self.standby.to_state(),
                                      "warnings": self.warnings.state(),
                                      "power_limit_v3_kw": self.power.planning_kw if self.power else self._saved_power,
                                      "power_probe_day": (getattr(self.power, "_probe_day", None) if self.power
                                                          else getattr(self, "_saved_probe_day", None)),
                                      "missing_idx": self.missing_idx, "thanked": self.thanked, "type_noted": self.type_noted,
                                      "first_seen": self.first_seen.isoformat() if self.first_seen else None})
        self._dirty, self._last_save = False, now

    def temperature(self) -> float | None:
        st = self.hass.states.get(self.overrides.get("temp") or "")
        value = _number(st) if st else None
        if value is not None:
            return (value - 32) * 5 / 9 if "f" in str(st.attributes.get("unit_of_measurement", "")).lower() else value
        return find_temperature(self.hass)

    def _idle_power_kw(self, battery_kw: float | None) -> float | None:
        """Batteriets effekt för vilomätningen. En sensor som bara visar laddning visar noll även när batteriet laddar
        ur, så då behövs urladdningssensorn (eller en sensor med tecken) också; annars mäts ingen vila."""
        entity = self.battery_power_entity() or ""
        name = entity.lower()
        if battery_kw is None or "charge" not in name or "discharge" in name:
            return battery_kw
        names = {entity.replace("_charge", "_discharge"), entity.replace("_charge_power", "_power")} - {entity}
        others = [power_kw(self.hass, n) for n in names]
        others = [o for o in others if o is not None]
        if not others:
            return None
        return max([battery_kw, *others])

    def battery_power_entity(self) -> str | None:
        return self.overrides.get("power") or find_battery_power(self.hass)

    def detection(self) -> dict[str, Any]:
        """Vad AXOS hittade själv och vad kunden pekat ut. Visas i diagnostiken, utan värden."""
        auto_c, auto_d = find_energy_counters(self.hass)
        return {
            "battery_power": {"auto": find_battery_power(self.hass), "manual": self.overrides.get("power")},
            "charged_total": {"auto": auto_c, "manual": self.overrides.get("charged")},
            "discharged_total": {"auto": auto_d, "manual": self.overrides.get("discharged")},
            "temperature": {"auto": find_temperature(self.hass) is not None, "manual": self.overrides.get("temp")},
        }

    def review_detection(self, now: datetime | None = None) -> list[tuple[str, str, str]]:
        """Notiser (titel, text, id) om sådant AXOS inte hittat, och ett tack när kunden pekat ut det. Högst en gång vardera."""
        det, out = self.detection(), []
        missing = []
        if not (det["battery_power"]["auto"] or det["battery_power"]["manual"]):
            missing.append("batteriets effektsensor (utan den kan AXOS inte lära sig batteriets maxeffekt)")
        if not ((det["charged_total"]["auto"] or det["charged_total"]["manual"])
                and (det["discharged_total"]["auto"] or det["discharged_total"]["manual"])):
            missing.append("batteriets energiräknare för totalt laddat och urladdat (utan dem kan AXOS inte mäta kapaciteten)")
        days = self.days_installed(now or datetime.now().astimezone())
        due = max((i for i, d in enumerate(MISSING_SCHEDULE_DAYS) if d <= days), default=-1)
        if missing and due > self.missing_idx:
            self.missing_idx, self._dirty = due, True
            out.append(("AXOS saknar några sensorer",
                        "AXOS hittade inte: " + "; ".join(missing) + ". Planeringen fungerar ändå. Vet du vilka sensorer det är? "
                        "Välj dem under Inställningar, Enheter och tjänster, AXOS Energy, Konfigurera. "
                        "Hjälp gärna andra med samma växelriktare: ladda ner diagnostiken (⋮ på AXOS-enheten) och bifoga den i ett "
                        "ärende: https://github.com/753mhz-source/Axos-Energy/issues/new. Filen innehåller sensorernas namn, aldrig värden eller nycklar.",
                        "axos_energy_missing_sensors"))
        picked = [k for k in ("battery_power", "charged_total", "discharged_total") if det[k]["manual"] and not det[k]["auto"]]
        if picked and not self.thanked:
            self.thanked = self._dirty = True
            out.append(("Tack, det hjälper fler",
                        "Du pekade ut en sensor som AXOS inte hittade själv. Om du delar din diagnostikfil (⋮ på AXOS-enheten, "
                        "Ladda ner diagnostik) i ett ärende på https://github.com/753mhz-source/Axos-Energy/issues/new lär sig AXOS känna "
                        "igen den hos alla med samma växelriktare. Det delas bara om du själv skickar in den.",
                        "axos_energy_thanks"))
        return out

    def power_efficiency_assumption(self) -> float:
        """Hur mycket av begärd laddeffekt batteriet väntas få: AXOS laddverkningsgrad (uppmätt eller inskriven)."""
        eta = self.efficiency.per_direction()
        return float(eta) if eta else float(self.efficiency.nominal)

    def init_power(self, start_kw: float, hard_max_kw: float) -> None:
        """Starta maxeffekt-lärandet. Ett sparat värde från tidigare lärande går före startvärdet."""
        limit = self._saved_power if self._saved_power and 0 < self._saved_power <= hard_max_kw else start_kw
        self.power = PowerLimitLearner(limit_kw=min(limit, hard_max_kw), hard_max_kw=hard_max_kw,
                                       efficiency=self.power_efficiency_assumption())
        self.power._probe_day = getattr(self, "_saved_probe_day", None)      # dagens provladdning redan gjord

    def seen(self, now: datetime) -> None:
        if self.first_seen is None:
            self.first_seen = now
            self._dirty = True

    def days_installed(self, now: datetime) -> int:
        if not self.first_seen:
            return 0
        from datetime import timezone
        first = self.first_seen if self.first_seen.tzinfo else self.first_seen.replace(tzinfo=timezone.utc)
        when = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        return max(0, (when - first).days)        # en tid i framtiden (fel klocka) ger 0, aldrig negativt

    def feed_battery(self, now: datetime, soc_pct: float | None) -> list[str]:
        """Mata in batteridata. Returnerar varningstexter som ska visas nu (högst en per sort och säsong)."""
        auto = find_energy_counters(self.hass)
        self.counters = (self.overrides.get("charged") or auto[0], self.overrides.get("discharged") or auto[1])
        charged, discharged = (counter_kwh(self.hass, e) for e in self.counters)
        battery_kw = power_kw(self.hass, self.battery_power_entity())
        # Egen förbrukning i vila behöver bara nivån och effekten (vila = ingen effekt), inte energiräknarna.
        self.standby.observe(now, soc_pct, self._idle_power_kw(battery_kw), self.capacity.effective_kwh)
        if soc_pct is None or charged is None or discharged is None:
            return []
        got = self.capacity.update(soc_pct, charged, discharged, now, self.temperature(), battery_kw)
        if got is not None:
            self._dirty = True
        before = (self.efficiency.measurements, self.efficiency._anchor)
        self.efficiency.update(now, soc_pct, charged, discharged, self.capacity.effective_kwh)
        if (self.efficiency.measurements, self.efficiency._anchor) != before:
            self._dirty = True
        self._sync_efficiency()
        warning = self.capacity.warning
        if warning and self.warnings.should_notify(self.capacity.status, now):
            self._dirty = True
            return [warning]
        return []

    def _sync_efficiency(self) -> None:
        """Kapacitetsmätningen räknar med samma verkningsgrad som planeraren, så att de två stämmer med varandra."""
        eta = self.efficiency.per_direction()
        if eta is not None:
            self.capacity.charge_efficiency = self.capacity.discharge_efficiency = eta

    def feed_ev(self, now: datetime, ev_kw: float | None) -> None:
        if ev_kw is None or ev_kw != ev_kw:
            return
        before = len(self.ev._sessions)
        self.ev.observe(max(0.0, ev_kw), now)
        if len(self.ev._sessions) != before:
            self._dirty = True

    # Öppenhetskontraktet: varje nyckel som AXOS sparar om din anläggning, och var den syns. Ett test misslyckas om en
    # ny sparad nyckel läggs till utan att stå här, så inget inlärt kan sparas i det dolda.
    PERSISTED_EXPOSURE = {
        "capacity": "batteri",
        "efficiency": "verkningsgrad",
        "ev": "bil",
        "warnings": "aviseringar",
        "power_limit_v3_kw": "effekt",
        "power_probe_day": "effekt",
        "charge_zones": "laddfart",
        "standby": "egenforbrukning",
        "missing_idx": "aviseringar",
        "thanked": "aviseringar",
        "type_noted": "aviseringar",
        "first_seen": "installation",
    }

    def learned_report(self, now: datetime) -> dict[str, Any]:
        """ALLT AXOS har lärt sig om anläggningen, med varje enskild mätning. Inget är dolt."""
        cap, eff = self.capacity, self.efficiency
        stamp = lambda t: t.isoformat(timespec="minutes")
        eta = eff.per_direction()
        return {
            "installation": {
                "forst_sedd": self.first_seen.isoformat(timespec="minutes") if self.first_seen else None,
                "dagar": self.days_installed(now),
            },
            "batteri": {
                "inskriven_kwh": cap.nominal_kwh,
                "anvands_kwh": cap.effective_kwh,
                "auto": self.auto,
                "halsa_pct": cap.health_pct,
                "status": cap.status,
                "forlust_per_ar_pct": cap.loss_per_year_pct(),
                "kravs_matningar": cap.min_estimates,
                "antal_matningar": len(cap._estimates),
                "kastade_avvikande": cap.rejected,
                "matningar": [{"tid": stamp(t), "kwh": round(v, 2), "varmt": bool(w)} for t, v, w in cap._estimates[-20:]],
                "energiraknare": [c for c in self.counters if c],
            },
            "verkningsgrad": {
                "status": eff.status,
                "kravs_matningar": eff.min_estimates,
                "antal_matningar": eff.measurements,
                "tur_och_retur_pct": round(eff.round_trip * 100, 1) if eff.round_trip is not None else None,
                "anvands_per_hall_pct": round(eta * 100, 1) if eta is not None else None,
                "inskriven_per_hall_pct": round(eff.nominal * 100, 1),
                "matningar": [{"tid": stamp(t), "tur_och_retur_pct": round(v * 100, 1)} for t, v in eff._estimates[-20:]],
                "pagaende_fonster_fran": stamp(eff._anchor[0]) if eff._anchor else None,
            },
            "effekt": {
                "grans_kw": self.power.limit_kw if self.power else None,
                "rimlighetsgrans_kw": round(self.power.hard_max_kw, 1) if self.power else None,
                "hittad": self.power.settled if self.power else None,
                "senast_klarade_kw": self.power._last_ok_kw if self.power else None,
                "planen_raknar_med_kw": self.power.planning_kw if self.power else None,
                "omvandling_pct": round(self.power.efficiency * 100, 1) if self.power else None,
                "kastade_matningar": self.power.ignored_windows if self.power else None,
                "hittad_tid": stamp(self.power._settled_at) if self.power and self.power._settled_at else None,
                "nasta_omprov_efter_dygn": self.power.next_reprobe_days if self.power else None,
                "startvarde_sparat_kw": self._saved_power,
                "senaste_provladdning": getattr(self.power, "_probe_day", None) if self.power else None,
                "forklaring": ("Startvärde. AXOS provar uppåt vid nästa nätladdning den styr (provladdning, högst "
                               "en halvtimme per dygn och bara under 65 %)."
                               if self.power and not self.power.settled else
                               "Uppmätt: AXOS har hittat taket och lyssnar vidare."),
            },
            "egenforbrukning": {
                "forklaring": ("Det batteriet drar själv när det står still (styrning, värme). Syns som att nivån sjunker "
                               "utan att batteriet laddar ur. Planen fyller på i tid så att nivån aldrig glider under "
                               "lägsta nivån. Innan något är uppmätt räknar planen med 0,1 kW."),
                "uppmatt_kw": self.standby.kw,
                "matningar": len(self.standby._values),
            },
            "laddfart": {
                "forklaring": ("Hur mycket effekt batteriet tar när det börjar bli fullt. Mäts när batteriet tar mindre "
                               "än AXOS ber om. Planen räknar med det när en zon har minst tio mätningar."),
                "upp_till_78_pct_kw": self.power.planning_kw if self.power else None,
                "78_90_pct_kw": self.zones.zone_kw(0),
                "90_100_pct_kw": self.zones.zone_kw(1),
                "matningar": [len(self.zones._samples.get(i, [])) for i in range(2)],
            },
            "bil": {
                "profiler_kw": self.ev.profiles,
                "troskel_kw": self.ev.threshold_kw,
                "laddningar_kw": [round(v, 2) for v in self.ev._sessions],
            },
            "aviseringar": {
                "skickade": self.warnings.state(),
                "saknade_sensorer_steg": self.missing_idx,
                "tack_skickat": self.thanked,
                "batterityp_noterad": self.type_noted,
            },
        }

    def attributes(self) -> dict[str, Any]:
        cap = self.capacity
        return {
            "capacity_kwh_used": cap.effective_kwh,
            "capacity_status": cap.status,
            "capacity_health_pct": cap.health_pct,
            "capacity_note": cap.note or cap.warning,
            "capacity_auto": self.auto,
            "capacity_measurements": len(cap._estimates),
            "efficiency_status": self.efficiency.status,
            "efficiency_measurements": self.efficiency.measurements,
            "efficiency_round_trip_pct": (round(self.efficiency.round_trip * 100, 1)
                                          if self.efficiency.round_trip is not None else None),
            "energy_counters": [c for c in self.counters if c],
            "ev_profiles_kw": self.ev.profiles,
            "ev_threshold_kw": self.ev.threshold_kw,
            "max_power_kw_learned": self.power.limit_kw if self.power else None,
            "max_power_kw_planning": self.power.planning_kw if self.power else None,
            "days_installed": self.days_installed(datetime.now().astimezone()),
            "max_power_settled": self.power.settled if self.power else None,
        }
