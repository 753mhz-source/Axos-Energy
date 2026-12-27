"""Kontroll efter installationen: efter första dygnet säger AXOS om sensorerna ser rimliga ut.

Ren logik utan Home Assistant. Samlar in en minut i taget och bedömer sedan:
- Batterinivån: ändras den aldrig, eller ligger den utanför 0-100 %, är det troligen fel sensor.
- Husets effekt: är den nästan alltid 0, eller orimligt stor, är det troligen fel sensor eller fel enhet (W/kW).
- Solproduktionen: visar den effekt mitt i natten är det troligen fel sensor (t.ex. husets last).
- Solproduktionen: är den 0 hela dygnet trots sol i prognosen kan det vara fel sensor.
- Elpriset: saknas det större delen av dygnet planerar AXOS inte.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

HOURS = 24
NIGHT = (0, 4)                      # klockan 00-04: solen ger ingenting i Sverige
MIN_SAMPLES = 12 * 60               # minst ett halvt dygn med mätvärden innan något bedöms


def _num(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


@dataclass
class InstallCheck:
    started: str = ""                                  # isoformat, när insamlingen började
    done: bool = False
    soc: list[float] = field(default_factory=list)     # var tionde minut räcker
    load_kw: list[float] = field(default_factory=list)
    night_solar_kw: float = 0.0
    day_solar_max_kw: float = 0.0
    forecast_max_kw: float = 0.0
    samples: int = 0
    no_price: int = 0
    solar_seen: bool = False
    _n: int = 0

    def feed(self, now: datetime, *, soc: Any, load_kw: Any, solar_kw: Any, price_ok: bool,
             forecast_kw: Any = None) -> None:
        if self.done:
            return
        if not self.started:
            self.started = now.isoformat()
        last = getattr(self, "_last", None)
        if last is not None and abs((now - last).total_seconds()) < 30:
            return                  # samma minut igen (upprepade anrop): inte en ny, oberoende mätning
        self._last = now
        self.samples += 1
        self._n += 1
        if not price_ok:
            self.no_price += 1
        s, l, p = _num(soc), _num(load_kw), _num(solar_kw)
        if self._n % 10 == 1:                          # en gång var tionde minut håller listorna små
            if s is not None:
                self.soc.append(round(s, 1))
            if l is not None:
                self.load_kw.append(round(l, 3))
        f_now = _num(forecast_kw)
        if p is not None:
            self.solar_seen = True
            if NIGHT[0] <= now.hour < NIGHT[1]:
                # Midnattssol (sommarhalvåret): väntar prognosen också sol just då är det ingen felaktig sensor.
                if f_now is None or f_now <= 0.2 or not 4 <= now.month <= 9:
                    self.night_solar_kw = max(self.night_solar_kw, p)
            else:
                self.day_solar_max_kw = max(self.day_solar_max_kw, p)
        f = f_now
        if f is not None:
            self.forecast_max_kw = max(self.forecast_max_kw, f)

    def due(self, now: datetime) -> bool:
        if self.done or not self.started:
            return False
        try:
            start = datetime.fromisoformat(self.started)
        except ValueError:
            return False
        from datetime import timezone
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return (now - start).total_seconds() >= HOURS * 3600 and self.samples >= MIN_SAMPLES

    def findings(self, en: bool = False) -> tuple[list[str], list[str]]:
        """(det som ser bra ut, det som bör kontrolleras)"""
        ok, warn = [], []
        if not self.soc:
            warn.append(_t(en, "Batterinivån har inte gått att läsa. Kontrollera sensorn för batterinivå (%).", "The battery level could not be read. Check the battery level (%) sensor."))
        elif min(self.soc) < 0 or max(self.soc) > 100:
            warn.append(_t(en, f"Batterinivån ligger utanför 0–100 % ({min(self.soc):g}–{max(self.soc):g}). "
                        "Det är troligen inte en sensor i procent.", f"The battery level is outside 0–100 % ({min(self.soc):g}–{max(self.soc):g}). "
                        "It is probably not a sensor in percent."))
        elif max(self.soc) - min(self.soc) < 0.5:
            warn.append(_t(en, f"Batterinivån har stått på {self.soc[0]:g} % hela dygnet. Är det rätt sensor? "
                        "Den ska ändras när batteriet laddas eller laddas ur.", f"The battery level has stayed at {self.soc[0]:g} % all day. Is it the right sensor? "
                        "It should change when the battery charges or discharges."))
        else:
            ok.append(_t(en, f"Batterinivån ändras som den ska ({min(self.soc):g}–{max(self.soc):g} %).", f"The battery level changes as it should ({min(self.soc):g}–{max(self.soc):g} %)."))
        if not self.load_kw:
            warn.append(_t(en, "Husets effekt har inte gått att läsa. Kontrollera sensorn för husets effekt.", "The house power could not be read. Check the house power sensor."))
        else:
            nonzero = [x for x in self.load_kw if x > 0.02]
            median = sorted(self.load_kw)[len(self.load_kw) // 2]
            if len(nonzero) < len(self.load_kw) * 0.2:
                warn.append(_t(en, "Husets effekt är nästan alltid 0. Är det rätt sensor? Ett hus drar nästan alltid något.", "The house power is almost always 0. Is it the right sensor? A house nearly always draws something."))
            elif median > 30:
                warn.append(_t(en, f"Husets effekt ligger kring {median:g} kW, vilket är ovanligt mycket. Visar sensorn W "
                            "fast enheten säger kW?", f"The house power is around {median:g} kW, which is unusually high. Does the sensor show W "
                            "while the unit says kW?"))
            else:
                ok.append(_t(en, f"Husets effekt ser rimlig ut (oftast kring {median:g} kW).", f"The house power looks reasonable (usually around {median:g} kW)."))
        if not self.solar_seen:
            pass                                    # ingen solsensor: inget att säga om solen
        elif self.night_solar_kw > 0.2:
            warn.append(_t(en, f"Solproduktionen visade {self.night_solar_kw:.1f} kW mitt i natten. Är det rätt sensor? "
                        "Det kan vara husets last eller batteriets effekt.", f"Solar production showed {self.night_solar_kw:.1f} kW in the middle of the night. Is it the right sensor? "
                        "It may be the house load or the battery power."))
        elif self.day_solar_max_kw <= 0.02 and self.forecast_max_kw > 1.0:
            warn.append(_t(en, "Solproduktionen har varit 0 hela dygnet fast prognosen väntade sol. Är det rätt sensor?", "Solar production has been 0 all day although the forecast expected sun. Is it the right sensor?"))
        else:
            ok.append(_t(en, "Solproduktionen ser rimlig ut.", "Solar production looks reasonable."))
        if self.samples and self.no_price > self.samples * 0.5:
            warn.append(_t(en, "Elpriset saknades större delen av dygnet. Utan pris planerar AXOS inte. Kontrollera prissensorn (Nord Pool, Tibber, EPEX Spot …).", "The electricity price was missing most of the day. Without a price AXOS doesn't plan. Check the price sensor (Nord Pool, Tibber, EPEX Spot …)."))
        else:
            ok.append(_t(en, "Elpriset kommer fram.", "The electricity price comes through."))
        return ok, warn

    def message(self, en: bool = False) -> str:
        ok, warn = self.findings(en)
        lines = []
        if warn:
            lines.append(_t(en, "AXOS har kört ett dygn. Det här bör du kontrollera:", "AXOS has run for a day. You should check this:"))
            lines += [f"⚠️ {w}" for w in warn]
            lines.append("")
            lines.append(_t(en, "Sensorerna ändrar du under Inställningar → Enheter och tjänster → AXOS Energy → Konfigurera, "
                         "eller genom att lägga till AXOS på nytt.", "You change the sensors under Settings → Devices & services → AXOS Energy → Configure, "
                         "or by adding AXOS again."))
        else:
            lines.append(_t(en, "AXOS har kört ett dygn och allt ser rätt ut.", "AXOS has run for a day and everything looks right."))
        if ok:
            lines.append("")
            lines += [f"✅ {o}" for o in ok]
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {"started": self.started, "done": self.done, "soc": self.soc[-200:], "load_kw": self.load_kw[-200:],
                "night_solar_kw": self.night_solar_kw, "day_solar_max_kw": self.day_solar_max_kw,
                "forecast_max_kw": self.forecast_max_kw, "samples": self.samples, "no_price": self.no_price,
                "solar_seen": self.solar_seen}

    @classmethod
    def from_dict(cls, data: Any) -> "InstallCheck":
        if not isinstance(data, dict):
            return cls()
        try:
            return cls(started=str(data.get("started", "")), done=bool(data.get("done", False)),
                       soc=[v for v in (_num(x) for x in data.get("soc", [])) if v is not None],
                       load_kw=[v for v in (_num(x) for x in data.get("load_kw", [])) if v is not None],
                       night_solar_kw=float(data.get("night_solar_kw", 0)),
                       day_solar_max_kw=float(data.get("day_solar_max_kw", 0)),
                       forecast_max_kw=float(data.get("forecast_max_kw", 0)),
                       samples=int(data.get("samples", 0)), no_price=int(data.get("no_price", 0)),
                       solar_seen=bool(data.get("solar_seen", True)))
        except (TypeError, ValueError):
            return cls()


def _t(en: bool, sv: str, eng: str) -> str:
    return eng if en else sv
