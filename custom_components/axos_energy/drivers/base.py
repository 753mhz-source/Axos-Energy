"""Gemensamt gränssnitt för växelriktare. En drivrutin per märke/anslutning."""
from __future__ import annotations

from abc import ABC, abstractmethod


class Driver(ABC):
    """Alla drivrutiner kan ladda från nät, hålla en nivå och gå till normalläge.

    capabilities anger vad mer just den här växelriktaren klarar, t.ex.
    "limit_discharge" (begränsa urladdningsströmmen).
    """

    capabilities: frozenset[str] = frozenset()

    @abstractmethod
    async def grid_charge(self, power_kw: float) -> None: ...

    @abstractmethod
    async def hold(self, soc_pct: int) -> None:
        """Batteriet urladdas inte under denna nivå (nätet täcker lasten)."""

    @abstractmethod
    async def normal(self) -> None:
        """Tillbaka till normalläge (Self Use) och släpp alla gränser."""

    async def release(self) -> None:
        """Släpp till normalläge när styrningen stängs av, Home Assistant stängs eller AXOS ger upp. Ska alltid gå
        igenom, även om AXOS nyss skrev något (skrivskyddets minsta intervall gäller inte här)."""
        await self.normal()

    async def limit_discharge(self, amps: float | None) -> None:
        """Begränsa urladdningsströmmen (None = släpp gränsen). Valfritt.

        Att släppa en gräns som aldrig satts är alltid tillåtet och gör ingenting.
        """
        if amps is None:
            return
        raise NotImplementedError("växelriktaren stöder inte begränsad urladdning")

    async def feed_in(self, soc_pct: int) -> None:
        """Sälj solöverskottet i stället för att lagra det, utan att ladda ur batteriet (nivån hålls).

        Drivrutiner som saknar ett sådant läge faller tillbaka på hold.
        """
        await self.hold(soc_pct)
