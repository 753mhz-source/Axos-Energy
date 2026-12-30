"""Vakt för nätladdningen: laddar batteriet verkligen när AXOS har sagt till det?

Ren logik utan Home Assistant. Växelriktaren kan ta emot kommandot men aldrig ladda (fjärrstyrning eller arbetsläge
inte aktiverat, ett larm, eller ett batteri som är för kallt för att ta laddning). Då står batterinivån still natt
efter natt utan att något syns.

Bedömningen görs på batterinivån, som är det säkraste beviset. AXOS laddar ofta i utspridda kvartar, så vakten
summerar minuterna med nätladdning (och hur mycket nivån steg under just de minuterna) tills den har sett minst
30 minuter, inom högst 12 timmar.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

OK, NOT_CHARGING = "ok", "laddar_inte"


@dataclass
class ChargeWatch:
    need_min: int = 30            # så många minuter nätladdning krävs innan något bedöms
    fast_min: int = 10            # efter så här många minuter räcker det att batteriet inte tar emot någon effekt alls
    fast_ratio: float = 0.1       # under 10 % av begärd effekt i snitt räknas som ingen effekt alls
    fast_still_pct: float = 0.2   # och nivån får inte ha rört sig mer än så (annars kan effektmätaren ljuga)
    span_hours: float = 12.0      # minuterna måste ligga inom så här lång tid
    soc_rise_pct: float = 1.5     # så mycket måste nivån stiga för att laddningen räknas som verklig
    still_pct: float = 0.5        # stiger den mindre än så laddar batteriet inte
    full_pct: float = 95.0        # nära fullt säger en stillastående nivå ingenting
    deliver_ratio: float = 0.3    # under 30 % av begärd effekt räknas som ingen leverans
    status: str | None = None     # senaste bedömning: ok eller laddar_inte
    level_pct: float | None = None   # nivån när "laddar inte" upptäcktes
    _start: datetime | None = None
    _prev: tuple[datetime, float] | None = None   # förra laddminuten (tid, nivå)
    _minutes: float = 0.0         # verklig tid med nätladdning (minuter), inte antal anrop
    _rise: float = 0.0
    _kwh: float = 0.0             # levererad energi under de minuterna (inte en enstaka topp)
    _cmd_kw: float = 0.0
    _kwh_seen: bool = False       # har effekten mätts alls under de här minuterna?

    def _reset(self) -> None:
        self._start, self._prev, self._minutes, self._rise = None, None, 0.0, 0.0
        self._kwh = self._cmd_kw = 0.0
        self._kwh_seen = False

    def observe(self, now: datetime, charging: bool, commanded_kw: float, actual_kw: float | None,
                soc_pct: float | None) -> str | None:
        """Mata in en minut. Returnerar en ny bedömning när den ändras, annars None."""
        if self._start is not None and now - self._start > timedelta(hours=self.span_hours):
            self._reset()                                   # för gammalt: börja om
        if not charging or soc_pct is None or commanded_kw <= 0:
            self._prev = None
            return None
        if soc_pct >= self.full_pct:                         # nära fullt: en stillastående nivå säger ingenting
            self._prev = None
            return None
        if self._start is None:
            self._start = now
        if self._prev is not None and timedelta(0) < now - self._prev[0] <= timedelta(minutes=2):
            dt_min = (now - self._prev[0]).total_seconds() / 60
            self._rise += soc_pct - self._prev[1]            # bara hur nivån ändras medan AXOS laddar
            self._minutes += dt_min                          # verklig tid, hur ofta vakten än anropas
            if actual_kw is not None:
                self._kwh += abs(actual_kw) * dt_min / 60
                self._kwh_seen = True
        self._prev = (now, soc_pct)
        self._cmd_kw = max(self._cmd_kw, commanded_kw)
        if self._minutes < self.need_min - 1e-9:
            # Snabbvarning: tar batteriet inte emot någon effekt alls efter tio minuter, och nivån står still, är det
            # inte en långsam laddning utan ett kommando som inte biter (30 dec 2026: växelriktaren stod i Force
            # Charge en hel förmiddag med 0 W). Kräver att effekten faktiskt mäts.
            if (self._minutes >= self.fast_min - 1e-9 and self._kwh_seen and abs(self._rise) < self.fast_still_pct
                    and self._kwh / (self._minutes / 60) < self._cmd_kw * self.fast_ratio):
                self.level_pct = soc_pct
                self._reset()
                if self.status == NOT_CHARGING:
                    return None
                self.status = NOT_CHARGING
                return NOT_CHARGING
            return None
        expected = self._cmd_kw * self.deliver_ratio
        avg_kw = self._kwh / (self._minutes / 60) if self._minutes > 0 else 0.0
        new = None
        if self._rise >= self.soc_rise_pct:
            new = OK
        elif self._rise <= -self.still_pct:
            # Nivån sjunker trots att AXOS laddar: batteriet laddas ur (effekten kan ha fel tecken, nivån ljuger inte).
            new = NOT_CHARGING
            self.level_pct = soc_pct
        elif self._rise < self.still_pct and avg_kw < expected:
            new = NOT_CHARGING
            self.level_pct = soc_pct
        if new is None and self._minutes < 3 * self.need_min:
            return None                                       # oklart: samla fler minuter
        self._reset()
        if new is None or new == self.status:
            return None
        self.status = new
        return new
