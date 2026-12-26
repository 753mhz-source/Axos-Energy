"""Belastningsskydd för huvudsäkringen: följer husets verkliga last och sänker batteriets nätladdning i tid.

Ren logik utan Home Assistant. Planen håller sig redan inom huvudsäkringen, men den vet inte när någon slår på
bastun, ugnen och tvättmaskinen mitt i natten. Skyddet räknar varje minut ut hur mycket laddeffekt som ryms:

- Med strömsensorer per fas (A, från elmätaren): den mest belastade fasen avgör. Batteriets egen laddning dras
  bort (en trefas-växelriktare lägger lika mycket på varje fas), så att skyddet ser vad huset tar.
- Utan fassensorer: husets totala effekt jämförs med säkringens totala effekt. Det skyddar mot det mesta, men
  en enfaslast som överbelastar en fas syns inte. Därför är fassensorer bättre om de finns.

Sänkningen sker direkt. Höjningen sker försiktigt (högst 1 kW per minut, och först efter två minuter med marginal),
så att laddningen inte studsar upp och ner när till exempel en bastu slår av och på. Ryms ingen laddning alls,
eller tar huset redan mer än säkringen klarar, säger skyddet till att batteriet ska hjälpa huset i stället.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class FuseGuard:
    main_fuse_a: float = 20.0
    phases: int = 3
    voltage: float = 230.0
    margin: float = 0.95          # använd högst 95 % av säkringen
    step_up_kw: float = 1.0       # så mycket får taket höjas per minut
    calm_min: int = 2             # så många minuter med marginal innan taket höjs
    stale_min: int = 10           # utan mätvärden så här länge räknas huset inte längre som överbelastat
    lost_min: int = 60            # utan mätvärden så här länge räknas givarna som borta (taket ligger kvar, notis)
    cap_kw: float | None = None   # senaste tak för batteriets nätladdning (kW), None = inget tak
    house_over: bool = False      # huset tar mer än säkringen klarar även utan laddning
    partial: bool = False                 # bara en del av faserna syns och totalen saknas
    worst_phase_a: float | None = None   # mest belastade fasen utan batteriets laddning (A), om fassensorer finns
    _calm_since: datetime | None = None
    _seen: datetime | None = None
    _stepped: datetime | None = None      # senaste höjningen: högst en per minut, hur ofta skyddet än anropas
    room_kw: float | None = None          # marginal just nu (kan vara negativ), för laddströmmen
    charge_room_kw: float | None = None   # marginalen för batteriets laddning, före bilens reservation

    def lost(self, now: datetime) -> bool:
        """Givarna har synts men varit borta minst lost_min minuter."""
        return self._seen is not None and now - self._seen > timedelta(minutes=self.lost_min)

    @property
    def limit_kw(self) -> float:
        return self.phases * self.voltage * self.main_fuse_a * self.margin / 1000

    def headroom_kw(self, *, house_kw: float | None, phase_amps: list[float] | None,
                    battery_ac_kw: float) -> float | None:
        """Hur mycket laddeffekt som ryms just nu (kan vara negativt), eller None utan mätvärden."""
        charge = max(0.0, battery_ac_kw)
        self.partial = False
        amps = [a for a in (phase_amps or []) if a is not None]
        if amps and len(amps) < self.phases:
            if house_kw is None:
                # Bara en del av faserna och ingen total: de faser som inte syns kan vara fullt lastade.
                # Ingen nätladdning förrän mätningen är hel (huset påstås inte vara överbelastat).
                self.partial = True
                return 0.0
            amps = []          # bara en del av faserna syns: husets totala effekt är säkrare än en ofullständig bild
        if amps:
            per_phase_a = charge * 1000 / (self.phases * self.voltage)
            base = max(abs(a) for a in amps) - per_phase_a          # huset på den värsta fasen, utan batteriet
            self.worst_phase_a = base
            return (self.main_fuse_a * self.margin - base) * self.phases * self.voltage / 1000
        if house_kw is not None:
            self.worst_phase_a = None
            return self.limit_kw - max(0.0, house_kw)
        return None

    def update(self, now: datetime, *, house_kw: float | None, phase_amps: list[float] | None = None,
               battery_ac_kw: float = 0.0) -> float | None:
        """Mata in en minut. Returnerar taket för nätladdningen i kW (None = inget tak behövs)."""
        room = self.headroom_kw(house_kw=house_kw, phase_amps=phase_amps, battery_ac_kw=battery_ac_kw)
        self.room_kw = None if room is None else room - max(0.0, battery_ac_kw)   # marginal just nu, utan avrundning
        self.charge_room_kw = room                # det batteriet får ladda med just nu (för den gemensamma budgeten)
        if room is None:
            # Mätvärdena saknas: behåll det senaste taket (försiktigt) så länge de saknas, men påstå inte att huset
            # är överbelastat. Är de borta en timme säger AXOS till (lost), så att givaren kan lagas.
            if self._seen is None or now - self._seen > timedelta(minutes=self.stale_min):
                self.house_over, self._calm_since = False, None
            if self._seen is None:
                self.cap_kw = 0.0          # inga mätvärden alls ännu (t.ex. vid uppstart): ingen nätladdning förrän huset syns
            return self.cap_kw
        self._seen = now
        self.house_over = room < 0
        wanted = max(0.0, room)
        if self.cap_kw is None or wanted < self.cap_kw:
            if wanted < self.limit_kw:                             # bara ett tak när det faktiskt begränsar
                self.cap_kw = round(wanted, 2)
            self._calm_since = None
            return self.cap_kw
        # Det finns mer marginal än taket: höj försiktigt.
        if self._calm_since is None:
            self._calm_since = now
            return self.cap_kw
        if now - self._calm_since < timedelta(minutes=self.calm_min):
            return self.cap_kw
        if self._stepped is not None and now - self._stepped < timedelta(minutes=1):
            return self.cap_kw                                     # högst en höjning per minut
        self._stepped = now
        new = self.cap_kw + self.step_up_kw
        self.cap_kw = None if new >= wanted and wanted >= self.limit_kw else round(min(new, wanted), 2)
        return self.cap_kw
