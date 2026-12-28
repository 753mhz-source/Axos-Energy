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

import math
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

    def fuse_a(self) -> float:
        """Huvudsäkringen i A. Ett trasigt värde (NaN, noll, negativt) ger aldrig ett obegränsat tak: då finns
        inget utrymme för nätladdning alls förrän säkringen är rätt inställd."""
        try:
            value = float(self.main_fuse_a)
        except (TypeError, ValueError):
            return 0.0
        return value if math.isfinite(value) and 1.0 <= value <= 1000.0 else 0.0

    @property
    def limit_kw(self) -> float:
        return self.phases * self.voltage * self.fuse_a() * self.margin / 1000

    def headroom_kw(self, *, house_kw: float | None, phase_amps: list[float] | None,
                    battery_ac_kw: float, gross_load_kw: float | None = None,
                    battery_max_ac_kw: float | None = None) -> float | None:
        """Hur mycket laddeffekt som ryms just nu (kan vara negativt), eller None utan mätvärden.

        battery_ac_kw: batteriets uppmätta effekt på växelströmssidan med tecken, + = laddar, − = laddar ur. En
        laddning som redan pågår finns i fasströmmarna och ersätts av den nya, så den räknas tillbaka. En urladdning
        försvinner när batteriet börjar ladda, så den läggs till (strömmen ökar med den). Okänd riktning ska anges som 0.
        gross_load_kw: husets förbrukning före solcellerna. Används när bara en del av faserna syns: solen kan ligga på
        en annan fas än lasten (till exempel en enfasväxelriktare), så nettot säger ingenting om den fas som inte syns.
        battery_max_ac_kw: det batteriet högst kan ta från nätet just nu (det som beställts), också när mätningen saknas.
        För den fas som inte syns räknas så mycket bort från de synliga faserna (värsta fallet för den dolda fasen)."""
        signed = battery_ac_kw if math.isfinite(battery_ac_kw) else 0.0
        charge = max(0.0, signed)
        self.partial = False
        if house_kw is not None and (not math.isfinite(house_kw) or house_kw < -0.5):
            house_kw = None            # en negativ förbrukning är ett mätfel, inte ett tomt hus
        amps = [a for a in (phase_amps or []) if a is not None and math.isfinite(a)]
        rooms = []
        if amps:
            # Varje fas som syns räknas, också när några saknas: en känd överlast får aldrig ignoreras.
            per_phase_a = signed * 1000 / (self.phases * self.voltage)
            base = max(abs(a) for a in amps) - per_phase_a          # huset på den värsta kända fasen, utan batteriet
            self.worst_phase_a = base
            rooms.append((self.fuse_a() * self.margin - base) * self.phases * self.voltage / 1000)
        else:
            self.worst_phase_a = None
        if amps and len(amps) < self.phases:
            if house_kw is None:
                # Bara en del av faserna och ingen total: de faser som inte syns kan vara fullt lastade.
                # Ingen nätladdning förrän mätningen är hel (huset påstås inte vara överbelastat av det som saknas).
                self.partial = True
                return min(0.0, rooms[0])
        if house_kw is not None:
            rooms.append(self.limit_kw - max(0.0, house_kw))
            if amps and len(amps) < self.phases:
                # Faser som inte syns: i värsta fall ligger hela resten av husets ström på en av dem. Lasten räknas
                # före solcellerna (solen kan ligga på en annan fas), och bara faser som drar ström från nätet
                # (positiva) räknas bort; en fas som säljer ut säger inget om den som inte syns.
                upper = battery_max_ac_kw if battery_max_ac_kw is not None and math.isfinite(battery_max_ac_kw) else 0.0
                per_phase_a = max(charge, upper, 0.0) * 1000 / (self.phases * self.voltage)
                load = max(max(0.0, house_kw), max(0.0, gross_load_kw) if gross_load_kw is not None
                           and math.isfinite(gross_load_kw) else 0.0)
                known = sum(max(0.0, a - per_phase_a) for a in amps)
                rest = max(0.0, load * 1000 / self.voltage - known)
                rooms.append((self.fuse_a() * self.margin - rest) * self.phases * self.voltage / 1000)
        return min(rooms) if rooms else None

    def update(self, now: datetime, *, house_kw: float | None, phase_amps: list[float] | None = None,
               battery_ac_kw: float = 0.0, gross_load_kw: float | None = None,
               battery_max_ac_kw: float | None = None) -> float | None:
        """Mata in en minut. Returnerar taket för nätladdningen i kW (None = inget tak behövs)."""
        if self.fuse_a() <= 0:
            # Säkringen är inte rimligt inställd (trasigt värde): ingen nätladdning, och inget påstående om huset.
            self.cap_kw, self.room_kw, self.charge_room_kw, self.house_over = 0.0, None, 0.0, False
            return self.cap_kw
        room = self.headroom_kw(house_kw=house_kw, phase_amps=phase_amps, battery_ac_kw=battery_ac_kw,
                                gross_load_kw=gross_load_kw, battery_max_ac_kw=battery_max_ac_kw)
        self.room_kw = None if room is None else room - max(0.0, battery_ac_kw)   # marginal just nu, utan avrundning
        self.charge_room_kw = room                # det batteriet får ladda med just nu (för den gemensamma budgeten)
        if room is None:
            # Mätvärdena saknas: behåll det senaste taket (försiktigt) så länge de saknas, men påstå inte att huset
            # är överbelastat. Är de borta en timme säger AXOS till (lost), så att givaren kan lagas.
            if self._seen is None or now - self._seen > timedelta(minutes=self.stale_min):
                self.house_over, self._calm_since = False, None
                # Inga mätvärden alls ännu (uppstart) eller borta längre än stale_min: ingen nätladdning förrän
                # huset syns igen. Det gamla taket gäller inte längre (huset kan ha ändrats sedan).
                self.cap_kw = 0.0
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
