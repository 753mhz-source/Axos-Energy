#!/usr/bin/env python3
"""AXOS 3.2.3 additional validation and corrected regression criteria.
Usage: python axos_323_followup_tests.py /path/to/axos_energy --json result.json
Requires the two preceding harnesses. Executes original isolated coordinator methods with mocked HA.
"""
import asyncio, json, types, logging
from datetime import datetime
from collections import Counter
from zoneinfo import ZoneInfo
import sys as _sys; from pathlib import Path as _P; _sys.path.insert(0, str(_P(__file__).parent))
import extra_harness as a
h=a.h
from axos_energy.core.peak import PeakRules,PeakTracker,PeakGuard,plan_input
cases=[]
def check(name,category,kind="new"):
    def register(f):
        cases.append((name,category,kind,f));return f
    return register
def expect(ok,msg):
    if not ok: raise AssertionError(msg)
    return msg
async def noop(*args,**kwargs):pass
def coordinator(**kwargs):
    vals=dict(conf={},hass=h.HA(),controller=None,ev_charger=None,
        _ev_release_retry=None,_release_retry=None,_gave_up_alerted=False,
        async_update_listeners=lambda:None, model=types.SimpleNamespace(feed_ev=lambda *x:None),
        _ev_tick=noop,_ev_alert=noop,_comparison_tick=lambda *x:None,
        async_save_comparison=noop,_peak_tick=noop)
    vals.update(kwargs)
    return types.SimpleNamespace(**vals)
async def control_tick(c):
    await a.actual_method('_control_tick',dict(datetime=h.Clock,_kw=lambda *x:None,CONF_EV_ENTITY='ev',_LOGGER=logging.getLogger('test')))(c)
async def paused_ev():
    ha=h.HA();ha.state("switch.ev","on");s=h.Store()
    e=h.ev_charge.EvChargerControl(ha,"switch.ev",s);await e.apply(h.T,False)
    return ha,e,s
@check("Manual EV OFF with unavailable switch schedules and executes retry","EV","corrected")
async def _():
    ha,e,s=await paused_ev();ha.state("switch.ev","unavailable")
    c=coordinator(hass=ha,ev_charger=e)
    await a.actual_method("async_set_ev_control")(c,False)
    expect(c._ev_release_retry is e,"retry missing")
    await control_tick(c)
    expect(c._ev_release_retry is e,"retry lost while unavailable")
    ha.state("switch.ev","off")
    await control_tick(c)
    return expect(ha.states["switch.ev"].state=="on" and c._ev_release_retry is None and not e.we_turned_off,"charger state="+ha.states["switch.ev"].state+", retry="+str(c._ev_release_retry))
@check("Configured Stockholm timezone matches planned peak key in runtime coordinator","Peak","corrected")
async def _():
    zone=ZoneInfo("Europe/Stockholm");now=h.T
    conf=dict(peak_enabled=True,peak_price_kw=100,peak_target_kw=4)
    rules=PeakRules.from_conf(conf);p=PeakTracker(rules)
    starts=[h.at(15*i) for i in range(4)]
    inp=plan_input(rules,p,starts,now.astimezone(zone),zone)
    key=inp["periods"][0]
    _,ctrl=h.controller()
    c=coordinator(conf=conf,controller=ctrl,peak=p,peak_guard=PeakGuard(),
      _grid_import_kw=lambda:3.,_peak_no_meter_told=False,async_save_peaks=noop,
      data={"optimizer":{"peak":{"periods":{key:6.0}}}})
    await a.actual_method("_peak_tick",dict(PeakRules=PeakRules,dt_util=types.SimpleNamespace(as_local=lambda t:t.astimezone(zone))))(c,now)
    return expect(p.period==key and ctrl.peak_limit_kw==6.,f"runtime={p.period}; plan={key}; limit={ctrl.peak_limit_kw}")
@check("Manual battery OFF twice preserves pending release","Recovery")
async def _():
    d,ctrl=h.controller();await h.tick(ctrl);d.fail=True
    c=coordinator(controller=ctrl)
    off=a.actual_method("async_set_control")
    await off(c,False);expect(c._release_retry is ctrl,"first OFF did not schedule retry")
    await off(c,False);d.fail=False;h.setclock(h.at(10));await control_tick(c)
    return expect(d.mode!="charge",f"after repeated OFF + recovery: mode={d.mode}; retry={c._release_retry}")
@check("Manual EV OFF survives thrown transport error and resumes after recovery","EV")
async def _():
    ha,e,s=await paused_ev();ha.offline=True;c=coordinator(hass=ha,ev_charger=e)
    try:await a.actual_method("async_set_ev_control")(c,False)
    except OSError:pass
    ha.offline=False;await control_tick(c)
    return expect(ha.states["switch.ev"].state=="on",f"state={ha.states['switch.ev'].state}; retry={c._ev_release_retry}; persisted_pause={e.we_turned_off}")
@check("Startup missing fuse sensors with valid charge plan blocks unrestricted charging","Fuse")
async def _():
    f=h.FuseGuard();cap=f.update(h.T,house_kw=None,phase_amps=[2])
    d,c=h.controller();c.fuse_cap_kw=cap
    await h.tick(c)
    return expect(d.mode!="charge",f"partial phases + no total at startup: cap={cap}; mode={d.mode}; kW={d.kw}")
@check("Failed Modbus stop (silent success) reports unsafe state","Modbus")
async def _():
    ha,driver=h.modbus();_,ctrl=h.controller(driver)
    await h.tick(ctrl);ha.ignore_ids.add(h.E.work_mode)
    await h.tick(ctrl,h.at(1),h.plan(h.at(1),mode="self_use"))
    report=ctrl.report.action
    return expect(ha.states[h.E.work_mode].state!="Force Charge" or report=="fel",f"mode={ha.states[h.E.work_mode].state}; report={report}")
@check("Cloud silent stop is subsequently reconciled","Cloud")
async def _():
    remote,driver=h.cloud_driver();_,ctrl=h.controller(driver)
    await h.tick(ctrl);remote.ignore=True
    await ctrl.release()
    remote.ignore=False
    h.setclock(h.at(60))
    await ctrl.tick(h.at(60),None,soc_pct=None,load_kw=0.,ev_kw=None)
    return expect(remote.window==h.cloud.OFF,f"after 60 min: remote window={remote.window}; pending={ctrl.release_pending}; report={ctrl.report.action}")
@check("Battery OFF retry works on normal single toggle after service recovery","Recovery")
async def _():
    d,ctrl=h.controller();await h.tick(ctrl);d.fail=True
    c=coordinator(controller=ctrl)
    await a.actual_method("async_set_control")(c,False);d.fail=False
    h.setclock(h.at(10));await control_tick(c)
    return expect(d.mode=="normal" and c._release_retry is None,f"mode={d.mode}; retry={c._release_retry}")
@check("Spring DST hour boundary must not add nonexistent minutes","Peak")
async def _():
    from datetime import timedelta, timezone
    zone=ZoneInfo("Europe/Stockholm")
    rules=PeakRules(enabled=True,price_high_kw=100,price_low_kw=100,one_per_day=False)
    p=PeakTracker(rules)
    # 01:00 local to 03:00 local is exactly one physical hour.
    t=datetime(2026,3,29,0,tzinfo=timezone.utc)
    for i in range(60):p.record((t+timedelta(minutes=i)).astimezone(zone),0 if i<59 else 12)
    p.record((t+timedelta(minutes=60)).astimezone(zone),0)
    # Last half-minute ramp (0->12) + final minute at 12 = 0.3 kWh over 60 min.
    val=p.peaks[0]["kw"]
    return expect(abs(val-.3)<.001,f"recorded hourly mean={val} kW, expected 0.3 kW")
@check("Fall repeated hour must account for final real minute","Peak")
async def _():
    from datetime import timedelta, timezone
    zone=ZoneInfo("Europe/Stockholm")
    rules=PeakRules(enabled=True,price_high_kw=100,price_low_kw=100,one_per_day=False)
    p=PeakTracker(rules)
    t=datetime(2026,10,25,0,tzinfo=timezone.utc)
    for i in range(60):p.record((t+timedelta(minutes=i)).astimezone(zone),0 if i<59 else 12)
    p.record((t+timedelta(minutes=60)).astimezone(zone),0)
    val=p.peaks[0]["kw"]
    return expect(abs(val-.3)<.001,f"recorded hourly mean={val} kW, expected 0.3 kW")
async def main():
    out=[]
    for n,c,k,f in cases:
        try: d=await asyncio.wait_for(f(),5);st="PASS"
        except AssertionError as e:d=str(e);st="FAIL"
        except Exception as e:d=f"{type(e).__name__}: {e}";st="ERROR"
        out.append(dict(name=n,category=c,kind=k,status=st,detail=d))
        print(f"{st:5} [{c}] {n}: {d}")
    rep={"version":h.manifest["version"],"scope":"original isolated coordinator methods and mocked hardware; no live HA; offline","counts":dict(Counter(r["status"] for r in out)),"cases":out}
    if h.args.json:h.args.json.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+"\n")
    return int(any(r["status"]!="PASS" for r in out))
if __name__=="__main__":raise SystemExit(asyncio.run(main()))
