import json
from datetime import datetime

import pytest

from custom_components.axos_energy.drivers.foxess_cloud import (CloudClient, CloudError, FoxessCloudDriver, OFF, sign,
                                                                window_from)


class FakeClient:
    sn = "SN1"

    def __init__(self):
        self.windows = dict(OFF)
        self.min_soc = "10"
        self.log = []
        self.fail = False

    async def call(self, method, path, body=None, params=None):
        if self.fail:
            raise CloudError("nere")
        self.log.append((path, body))
        if path.endswith("forceChargeTime/get"):
            return dict(self.windows)
        if path.endswith("forceChargeTime/set"):
            self.windows = {k: v for k, v in body.items() if k != "sn"}
            return None
        if path.endswith("setting/get"):
            return {"value": self.min_soc}
        if path.endswith("setting/set"):
            self.min_soc = body["value"]
            return None
        raise AssertionError(path)

    def writes(self):
        return [p for p, _ in self.log if p.endswith("/set")]


def drv(client=None):
    c = client or FakeClient()
    return c, FoxessCloudDriver(c, min_soc_pct=10, max_soc_pct=100, max_power_kw=6)


def test_signature_uses_literal_backslash_r_n_like_the_proven_app():
    raw = "/p\\r\\nKEY\\r\\n123"
    import hashlib
    assert sign("/p", "KEY", "123") == hashlib.md5(raw.encode()).hexdigest()


def test_window_is_45_minutes_from_current_quarter_and_clipped_at_midnight():
    w = window_from(datetime(2026, 12, 16, 3, 7))
    assert (w["startTime1"], w["endTime1"]) == ({"hour": 3, "minute": 0}, {"hour": 3, "minute": 45})
    w = window_from(datetime(2026, 12, 16, 23, 40))
    assert w["endTime1"] == {"hour": 23, "minute": 59}


async def test_grid_charge_sets_a_window_once_and_not_again_while_same():
    c, d = drv()
    await d.grid_charge(3.0)
    assert c.windows["enable1"] is True
    n = len(c.writes())
    await d.grid_charge(3.0)
    assert len(c.writes()) == n                      # samma fönster: ingen ny skrivning


async def test_normal_closes_windows_and_restores_min_soc():
    c, d = drv()
    await d.hold(64)
    assert c.min_soc == "64"
    await d.grid_charge(3.0)
    await d.normal()
    assert c.windows["enable1"] is False and c.min_soc == "10"


async def test_hold_clamps_to_customers_limits_and_closes_charge_window():
    c, d = drv()
    await d.grid_charge(3.0)
    await d.hold(150)
    assert c.min_soc == "100" and c.windows["enable1"] is False
    c2, d2 = drv()
    await d2.hold(2)
    assert c2.min_soc == "10" or c2.writes() == []   # redan 10: ingen skrivning


async def test_never_writes_blindly_it_reads_first():
    c, d = drv()
    await d.normal()
    assert c.writes() == [] and any(p.endswith("forceChargeTime/get") for p, _ in c.log)


async def test_cloud_errors_surface_as_cloud_error_so_controller_can_count_them():
    c, d = drv()
    c.fail = True
    with pytest.raises(CloudError):
        await d.grid_charge(3.0)


async def test_feed_in_falls_back_to_hold_and_limit_release_is_a_noop():
    c, d = drv()
    await d.feed_in(55)
    assert c.min_soc == "55"
    await d.limit_discharge(None)                    # ska inte kasta
    with pytest.raises(NotImplementedError):
        await d.limit_discharge(20.0)


async def test_daily_call_cap_stops_runaway_loops():
    class Sess:
        def request(self, *a, **k):
            raise AssertionError("ska aldrig nå nätet")
    client = CloudClient(Sess(), "K", "SN", max_calls=0)
    with pytest.raises(CloudError, match="dygnstaket"):
        await client.call("GET", "/x")
