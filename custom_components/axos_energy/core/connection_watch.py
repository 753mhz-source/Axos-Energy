"""Vakt för kontakten med växelriktaren och de andra källorna AXOS läser.

Ren logik utan Home Assistant. Koordinatorn matar in, varje minut, hur varje källa mår: när den senast rapporterade
och om den alls finns. Vakten säger till en gång när något har varit borta eller stått still en stund, och en gång när
allt är tillbaka. Den säger vad som saknas och från vilken integration, så att det syns direkt var felet sitter
(30 dec 2026: AXOS visade 0,00 kW i en halvtimme utan att säga att kopplingen till växelriktaren var borta).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

LOST, BACK = "borta", "tillbaka"


@dataclass
class Source:
    entity_id: str
    label: str                    # på svenska, till exempel "batterinivån"
    integration: str              # integrationens namn, till exempel "FoxESS - Modbus"
    available: bool               # False när sensorn saknas, är otillgänglig eller okänd
    last_report: datetime | None  # när den senast rapporterade ett värde
    stale_after: timedelta        # så länge utan rapport räknas som att den har stannat
    counts_alone: bool = False    # True: räknas även om andra källor rör sig (hela integrationen har tystnat)


@dataclass
class ConnectionWatch:
    grace: timedelta = timedelta(minutes=5)     # så länge ett fel får pågå innan det sägs (en kort omstart är inget)
    status: str | None = None                   # LOST när vakten har sagt till, annars None
    problems: list[str] = field(default_factory=list)   # vad som saknas, på svenska
    integrations: list[str] = field(default_factory=list)
    since: datetime | None = None               # när det första felet började
    text_unavailable: str = "{label} är otillgänglig"
    text_stale: str = "{label} har inte uppdaterats sedan {time}"
    _bad_since: dict[str, datetime] = field(default_factory=dict)

    def _problem(self, src: Source, now: datetime) -> tuple[str, datetime | None] | None:
        """Vad som är fel med en källa (text, sedan när), eller None om den mår bra."""
        if not src.available:
            return self.text_unavailable.format(label=src.label), src.last_report
        if src.last_report is not None and now - src.last_report > src.stale_after:
            return self.text_stale.format(label=src.label, time=f"{src.last_report.astimezone():%H:%M}"), src.last_report
        return None

    def observe(self, now: datetime, sources: list[Source]) -> str | None:
        """Mata in en minut. Returnerar LOST eller BACK när läget ändras, annars None.

        En otillgänglig sensor räknas alltid. En sensor som bara står still räknas inte för sig: ett batteri som vilar
        visar samma nivå och 0 kW i timmar, och många integrationer skickar inte om ett oförändrat värde (4.0.7 gav
        då falskt larm). Att värdena har stannat räknas bara när alla tillgängliga källor står still samtidigt."""
        bad: list[tuple[Source, str]] = []
        seen = set()
        # Elpriset ändras bara en gång i timmen eller dygnet och säger inget om kontakten med växelriktaren.
        live = [src for src in sources
                if src.available and src.stale_after < timedelta(hours=6) and not src.counts_alone]
        all_still = bool(live) and all(
            src.last_report is not None and now - src.last_report > src.stale_after for src in live)
        for src in sources:
            seen.add(src.entity_id)
            found = self._problem(src, now)
            if found is not None and src.available and not all_still and not src.counts_alone:
                found = None
            if found is None:
                self._bad_since.pop(src.entity_id, None)
                continue
            text, since = found
            start = self._bad_since.setdefault(src.entity_id, since if since and since < now else now)
            if now - start >= self.grace:
                bad.append((src, text))
        for eid in list(self._bad_since):
            if eid not in seen:
                self._bad_since.pop(eid)
        if bad:
            problems = [text for _, text in bad]
            integrations = sorted({src.integration for src, _ in bad if src.integration})
            if self.status != LOST:
                self.status, self.problems, self.integrations = LOST, problems, integrations
                self.since = min(self._bad_since[src.entity_id] for src, _ in bad)
                return LOST
            self.problems, self.integrations = problems, integrations
            return None
        if self.status == LOST and not self._bad_since:
            self.status = None
            return BACK
        return None
