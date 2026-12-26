"""3.6.0: laddström till laddboxen."""
import pytest

from custom_components.axos_energy.ev_current import target_amps, EvCurrentControl


def amps(**kw):
    base = dict(max_a=16, min_a=6, phases=3, ev_kw=11.04, fuse_room_kw=None, fuse_phases=3, peak_room_kw=None,
                solar_surplus_kw=None)
    base.update(kw)
    return target_amps(**base)


def test_full_current_without_limits():
    assert amps() == 16


def test_fuse_room_lowers_and_raises_current():
    # Bilen tar 11 kW (≈16 A); säkringen säger 2,07 kW för mycket → 3 A per fas mindre.
    assert amps(fuse_room_kw=-2.07) == 13
    assert amps(fuse_room_kw=5.0) == 16


def test_never_below_minimum_and_never_above_maximum():
    assert amps(fuse_room_kw=-20) == 6
    assert amps(ev_kw=0, fuse_room_kw=100) == 16


def test_peak_room_and_solar_surplus():
    assert amps(peak_room_kw=-4.14) == 10           # 6,9 kW ryms → 10 A
    assert amps(ev_kw=4.0, solar_surplus_kw=6.9) == 10
    assert amps(phases=1, ev_kw=0, solar_surplus_kw=2.3) == 10


class FakeServices:
    def __init__(self):
        self.calls = []

    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, dict(data)))


class FakeHass:
    def __init__(self):
        self.services = FakeServices()


@pytest.mark.asyncio
async def test_lower_at_once_raise_at_most_once_a_minute_and_release(monkeypatch):
    from custom_components.axos_energy import ev_current
    from datetime import datetime, timedelta, timezone
    clock = [datetime(2027, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(ev_current.dt_util, "utcnow", lambda: clock[0])
    hass = FakeHass()
    c = EvCurrentControl(hass, switch_entity=None, current_entity="number.box_current", max_a=16)
    await c.update(16, "full")
    await c.update(10, "säkringen")                 # sänkning: direkt
    await c.update(16, "full")                      # höjning inom en minut: väntar
    assert [x[2]["value"] for x in hass.services.calls] == [16, 10]
    clock[0] += timedelta(seconds=61)
    await c.update(16, "full")
    await c.update(16, "full")                      # samma värde: ingen skrivning
    assert [x[2]["value"] for x in hass.services.calls] == [16, 10, 16]
    await c.update(8, "x")
    await c.release()
    assert hass.services.calls[-1][2]["value"] == 16 and c.sent is None


async def test_coordinator_lowers_the_current_when_the_fuse_is_tight(monkeypatch):
    from types import SimpleNamespace
    from custom_components.axos_energy.coordinator import AxosCoordinator
    hass = FakeHass()
    hass.states = SimpleNamespace(get=lambda _id: None)
    co = AxosCoordinator.__new__(AxosCoordinator)
    co.hass, co.ev_current = hass, None
    co.entry = SimpleNamespace(data={}, options={"ev_current_on": True, "ev_current_entity": "number.box", "ev_max_amps": 16,
                                                  "ev_min_amps": 6, "ev_phases": 3})
    co.controller = SimpleNamespace(peak_cap_kw=None, report=SimpleNamespace(action="self_use"))
    co.fuse_guard = SimpleNamespace(room_kw=-1.38, phases=3)     # 2 A per fas för mycket
    co.peak_guard = SimpleNamespace(room_kw=None)
    co._charge_now_active = lambda now: False
    await co._ev_current_tick(True, 11.04)
    assert hass.services.calls[-1][2]["value"] == 14 and "huvudsäkringen" in co.ev_current.reason
    await co._ev_current_tick(False, 0.0)                             # bilen ska inte ladda: full ström tillbaka
    assert hass.services.calls[-1][2]["value"] == 16
    co.entry.options["ev_current_on"] = False
    await co._ev_current_tick(True, 11.04)
    assert co.ev_current is None
