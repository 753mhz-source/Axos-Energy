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


def test_pause_instead_of_rounding_up_to_the_minimum_and_never_above_maximum():
    assert amps(fuse_room_kw=-20) == 0                 # 0 = pausa
    assert amps(ev_kw=0, fuse_room_kw=1.0) == 0        # 6 A på 3 faser är 4,14 kW: ryms inte
    assert amps(ev_kw=0, fuse_room_kw=4.2) == 6
    assert amps(max_a=6, min_a=16) == 6                # felaktig inställning: aldrig över största
    assert amps(ev_kw=0, fuse_room_kw=100) == 16


def test_peak_room_and_solar_surplus():
    assert amps(peak_room_kw=-4.14) == 10           # 6,9 kW ryms → 10 A
    assert amps(ev_kw=4.0, solar_surplus_kw=6.9) == 10
    assert amps(phases=1, ev_kw=0, solar_surplus_kw=2.3) == 10


class FakeServices:
    def __init__(self, shown=None):
        self.calls = []
        self.shown = shown if shown is not None else {}

    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, dict(data)))
        if service == "set_value":
            self.shown[data["entity_id"]] = str(data["value"])     # laddboxen tar emot och visar värdet


class FakeHass:
    def __init__(self):
        from types import SimpleNamespace
        self.services = FakeServices()
        self.states = SimpleNamespace(get=lambda e: SimpleNamespace(state=self.services.shown[e], attributes={})
                                      if e in self.services.shown else None)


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
    co = AxosCoordinator.__new__(AxosCoordinator)
    co.hass, co.ev_current = hass, None
    co.entry = SimpleNamespace(data={}, options={"ev_current_on": True, "ev_current_entity": "number.box", "ev_max_amps": 16,
                                                  "ev_min_amps": 6, "ev_phases": 3})
    co.controller = SimpleNamespace(peak_cap_kw=None, report=SimpleNamespace(action="self_use"))
    co.fuse_guard = SimpleNamespace(room_kw=-1.38, phases=3)     # 2 A per fas för mycket
    co.ev_charger = None
    co.peak_guard = SimpleNamespace(room_kw=None)
    co._charge_now_active = lambda now: False
    await co._ev_current_tick(True, 11.04)
    assert hass.services.calls[-1][2]["value"] == 14 and "huvudsäkringen" in co.ev_current.reason
    await co._ev_current_tick(False, 0.0)                             # bilen ska inte ladda: full ström tillbaka
    assert hass.services.calls[-1][2]["value"] == 16
    co.entry.options["ev_current_on"] = False
    await co._ev_current_tick(True, 11.04)
    assert co.ev_current is None


async def test_failed_release_is_retried_and_ignored_write_is_rewritten(monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    from custom_components.axos_energy import ev_current
    clock = [datetime(2027, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(ev_current.dt_util, "utcnow", lambda: clock[0])
    shown = {"v": "16"}
    hass = FakeHass()
    hass.states = SimpleNamespace(get=lambda _id: SimpleNamespace(state=shown["v"]))
    c = EvCurrentControl(hass, switch_entity=None, current_entity="number.box", max_a=16)
    await c.update(6, "säkringen")                      # laddboxen visar fortfarande 16
    clock[0] += timedelta(seconds=61)
    await c.update(6, "säkringen")
    assert len(hass.services.calls) == 2 and c.unconfirmed == 1
    shown["v"] = "6"

    async def offline(*a, **k):
        raise OSError("borta")
    hass.services.async_call = offline
    await c.release()
    assert c.release_pending and c.sent == 6
    hass.services = FakeServices()
    hass.services.async_call_orig = hass.services.async_call

    async def online(domain, service, data, blocking=False):
        shown["v"] = str(data["value"])
        hass.services.calls.append((domain, service, dict(data)))
    hass.services.async_call = online
    await c.release()
    assert not c.release_pending and c.sent is None and shown["v"] == "16"


async def test_coordinator_pauses_when_even_the_minimum_does_not_fit_and_resumes_after_calm(monkeypatch):
    from types import SimpleNamespace
    from datetime import datetime, timedelta, timezone
    from custom_components.axos_energy.coordinator import AxosCoordinator
    from custom_components.axos_energy import coordinator as cmod
    clock = [datetime(2027, 1, 1, 18, tzinfo=timezone.utc)]
    monkeypatch.setattr(cmod.dt_util, "now", lambda: clock[0])
    paused = []

    class Charger:
        async def apply(self, now, on, reason="", force=False):
            paused.append((on, force))
    hass = FakeHass()
    co = AxosCoordinator.__new__(AxosCoordinator)
    co.hass, co.ev_current, co.ev_charger = hass, None, Charger()
    co._ev_fuse_pause = co._ev_fuse_calm = None
    co.entry = SimpleNamespace(data={}, options={"ev_current_on": True, "ev_current_entity": "number.box", "ev_max_amps": 16,
                                                  "ev_min_amps": 6, "ev_phases": 3})
    co.controller = SimpleNamespace(peak_cap_kw=None, report=SimpleNamespace(action="self_use"))
    co.fuse_guard = SimpleNamespace(room_kw=1.0, phases=3)
    co.peak_guard = SimpleNamespace(room_kw=None)
    co._charge_now_active = lambda now: False
    await co._ev_current_tick(True, 0.0)
    assert paused == [(False, True)] and co._ev_fuse_pause is not None
    assert co._ev_fuse_pause_check(clock[0], 0.0)                       # fortfarande för lite
    co.fuse_guard.room_kw = 5.0
    assert co._ev_fuse_pause_check(clock[0], 0.0)                       # måste vara lugnt i 3 minuter
    clock[0] += timedelta(minutes=3)
    assert not co._ev_fuse_pause_check(clock[0], 0.0) and co._ev_fuse_pause is None


async def test_without_fuse_readings_the_car_gets_only_the_minimum():
    from types import SimpleNamespace
    from custom_components.axos_energy.coordinator import AxosCoordinator
    hass = FakeHass()
    co = AxosCoordinator.__new__(AxosCoordinator)
    co.hass, co.ev_current, co.ev_charger = hass, None, None
    co._ev_fuse_pause = co._ev_fuse_calm = None
    co.entry = SimpleNamespace(data={}, options={"ev_current_on": True, "ev_current_entity": "number.box"})
    co.controller = None
    co.fuse_guard = SimpleNamespace(room_kw=None, phases=3)
    co.peak_guard = SimpleNamespace(room_kw=None)
    co._charge_now_active = lambda now: False
    await co._ev_current_tick(True, 4.0)
    assert hass.services.calls[-1][2]["value"] == 6 and "saknas" in co.ev_current.reason


async def test_assumed_current_is_what_the_charger_shows_not_what_axos_sent():
    hass = FakeHass()
    c = EvCurrentControl(hass, switch_entity=None, current_entity="number.box", max_a=16)
    hass.services.shown["number.box"] = "16"
    c.sent = 6                                          # skickat men inte gått fram
    assert c.assumed_a() == 16
    del hass.services.shown["number.box"]               # går inte att läsa: räkna försiktigt med största
    assert c.assumed_a() == 16
    hass.services.shown["number.box"] = "6"
    assert c.assumed_a() == 6


async def test_every_switch_on_path_goes_through_the_safety_gate():
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from custom_components.axos_energy.ev_charge import EvChargerControl
    calls = []
    state = {"v": "off"}

    class Services:
        async def async_call(self, domain, service, data, blocking=False):
            calls.append(service)
            state["v"] = "on" if service == "turn_on" else "off"
    hass = SimpleNamespace(services=Services(),
                           states=SimpleNamespace(get=lambda e: SimpleNamespace(state=state["v"], attributes={})))
    ch = EvChargerControl(hass, "switch.box")
    ch.we_turned_off = True
    allowed = {"v": False}

    async def gate(reason):
        return allowed["v"]
    ch.before_on = gate
    now = datetime(2027, 1, 1, tzinfo=timezone.utc)
    await ch.apply(now, True, "planen")
    await ch.release()
    assert calls == [] and ch.we_turned_off            # spärren höll: ingen väg slog på
    allowed["v"] = True
    await ch.release()
    assert calls == ["turn_on"] and not ch.we_turned_off


def test_nan_current_counts_as_unknown():
    hass = FakeHass()
    c = EvCurrentControl(hass, switch_entity=None, current_entity="number.box", max_a=16)
    hass.services.shown["number.box"] = "nan"
    c.sent = 6
    assert c.actual() is None and c.assumed_a() == 16


async def test_a_lowering_keeps_the_old_current_reserved_for_two_minutes(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from custom_components.axos_energy import ev_current
    clock = [datetime(2027, 1, 1, tzinfo=timezone.utc)]
    monkeypatch.setattr(ev_current.dt_util, "utcnow", lambda: clock[0])
    hass = FakeHass()
    hass.services.shown["number.box"] = "16"
    c = EvCurrentControl(hass, switch_entity=None, current_entity="number.box", max_a=16)
    await c.update(6, "säkringen")                      # Home Assistant visar 6 direkt
    assert c.actual() == 6 and c.assumed_a() == 16      # men bilen kan fortfarande dra 16 A en stund
    clock[0] += timedelta(seconds=121)
    assert c.assumed_a() == 6
