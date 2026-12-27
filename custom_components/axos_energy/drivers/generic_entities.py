"""Drivrutin för valfri växelriktare som visar sin styrning som entiteter i Home Assistant.

Kunden väljer själv vilken väljare (select) som är arbetsläget och vilket alternativ som betyder vad:
normalläge, ladda från nätet, (valfritt) håll nivån och (valfritt) sälj till nätet. Dessutom kan en laddeffekt (W eller kW)
och en lägsta batterinivå (%) anges. Det som saknas ersätts försiktigt:
  - saknas ett håll-läge används normalläge med lägsta nivån satt till nuvarande nivå (om en sådan entitet finns),
    annars normalläge (batteriet kan då urladdas när AXOS ville hålla, men aldrig laddas ur mer än vanligt);
  - saknas ett sälj-läge används håll.
AXOS har inte provat detta mot någon specifik växelriktare. Det är därför det börjar i skuggläge.
"""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.core import HomeAssistant

from .base import Driver
from .foxess_modbus import DriverError, FoxessModbusDriver
from .guard import WriteGuard


@dataclass
class GenericConfig:
    mode_entity: str
    normal_option: str
    charge_option: str
    hold_option: str | None = None
    feed_in_option: str | None = None
    power_entity: str | None = None
    min_soc_entity: str | None = None


class GenericEntitiesDriver(FoxessModbusDriver):
    capabilities = frozenset()

    @property
    def can_hold(self) -> bool:
        """Kan växelriktaren hålla batteriet? Kräver ett håll-läge eller en entitet för lägsta nivå."""
        return bool(self.cfg.hold_option or self.cfg.min_soc_entity)

    def __init__(self, hass: HomeAssistant, entry_id: str, cfg: GenericConfig, *,
                 min_soc_pct: float, max_soc_pct: float, max_power_kw: float,
                 guard: WriteGuard | None = None) -> None:
        super().__init__(hass, entry_id, min_soc_pct=min_soc_pct, max_soc_pct=max_soc_pct,
                         max_power_kw=max_power_kw, guard=guard)
        self.cfg = cfg

    def _unit_factor(self, entity_id: str) -> float:
        unit = str(self._state(entity_id).attributes.get("unit_of_measurement", "")).strip().lower()
        if unit == "w":
            return 1000.0
        if unit == "kw":
            return 1.0
        raise DriverError(f"{entity_id} har enheten '{unit}', förväntade W eller kW")

    async def _set_min_soc(self, level: float, tolerance: float, force: bool = False) -> None:
        if self.cfg.min_soc_entity:
            await self._set_number("min_soc", self.cfg.min_soc_entity, level, tolerance=tolerance, force=force)

    @property
    def power_control(self) -> bool:
        """Utan en entitet för laddeffekten laddar växelriktaren med full effekt: den kan inte sänkas."""
        return bool(self.cfg.power_entity)

    @property
    def min_power_kw(self) -> float:
        if not self.cfg.power_entity:
            return 0.0
        try:
            return self._register_min_kw(self.cfg.power_entity, self._unit_factor(self.cfg.power_entity))
        except DriverError:
            return 0.0

    async def grid_charge(self, power_kw: float) -> None:
        power = min(max(power_kw, 0.0), self.max_power_kw)
        if self.cfg.power_entity:
            factor = self._unit_factor(self.cfg.power_entity)
            if power < self._register_min_kw(self.cfg.power_entity, factor) - 1e-6:
                await self.normal()
                raise DriverError(f"laddeffekten {power:.2f} kW är lägre än vad växelriktaren tar emot: laddar inte")
            try:
                lower = power * factor < self._number(self.cfg.power_entity) - 0.1 * factor
            except DriverError:
                lower = False
            await self._set_number("charge_power", self.cfg.power_entity, power * factor,
                                   tolerance=0.1 * factor, force=lower)
        await self._set_mode_entity(self.cfg.charge_option)

    async def hold(self, soc_pct: int) -> None:
        level = min(max(float(soc_pct), self.min_soc_pct), 100.0)   # aldrig under nuvarande nivå, även över maxnivån
        self.hold_shortfall = None if self.cfg.hold_option or not self.cfg.min_soc_entity else \
            self._floor_shortfall(self.cfg.min_soc_entity, level)
        if self.cfg.hold_option:
            await self._set_mode_entity(self.cfg.hold_option)
            return
        await self._set_mode_entity(self.cfg.normal_option)
        await self._set_min_soc(level, tolerance=1.0)

    async def feed_in(self, soc_pct: int) -> None:
        if not self.cfg.feed_in_option:
            await self.hold(soc_pct)
            return
        level = min(max(float(soc_pct), self.min_soc_pct), 100.0)   # aldrig under nuvarande nivå, även över maxnivån
        await self._set_min_soc(level, tolerance=1.0)
        await self._set_mode_entity(self.cfg.feed_in_option)

    async def normal(self) -> None:
        await self._set_mode_entity(self.cfg.normal_option)
        await self._set_min_soc(self.min_soc_pct, tolerance=0.5)

    async def release(self) -> None:
        await self._set_mode_entity(self.cfg.normal_option, force=True)
        await self._set_min_soc(self.min_soc_pct, tolerance=0.5, force=True)

    async def limit_discharge(self, amps: float | None) -> None:
        if amps is None:
            return
        raise NotImplementedError("växelriktaren stöder inte begränsad urladdning")

    async def _set_mode_entity(self, option: str, force: bool = False) -> None:
        st = self._state(self.cfg.mode_entity)
        options = st.attributes.get("options") or []
        if options and option not in options:
            raise DriverError(f"Arbetsläget '{option}' finns inte (har: {options})")
        leaving_charge = st.state == self.cfg.charge_option and option != self.cfg.charge_option
        await self._write("work_mode", "select", "select_option",
                          {"entity_id": self.cfg.mode_entity, "option": option}, st.state, option,
                          force=force or leaving_charge)
