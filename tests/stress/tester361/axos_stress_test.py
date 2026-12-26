#!/usr/bin/env python3
"""Offline AXOS regression/stress harness, Python 3.11+ standard library only.
Usage: python axos_stress_test.py /path/to/axos_energy [--json results.json]
Pass the extracted package directory. Never connects to Home Assistant or hardware.
Synthetic plans (not the MILP solver). Test doubles model immediate writes unless
explicitly configured otherwise. These are engineering acceptance checks, not certification.
"""
import argparse, asyncio, copy, hashlib, importlib, json, logging, math, random, sys, time, types
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument("package",type=Path)
parser.add_argument("--json",type=Path)
args=parser.parse_args()
package=args.package.resolve()
manifest=json.loads((package/"manifest.json").read_text())
assert manifest["domain"]=="axos_energy"
logging.disable(logging.CRITICAL)
T=datetime(2026,1,1,12,tzinfo=timezone.utc)
clock=T
seed=3142026
results=[]; aggregate={}

# Import the unchanged implementation without importing HA's integration entry point.
def mod(name, **kwargs):
    m=types.ModuleType(name);m.__dict__.update(kwargs);sys.modules[name]=m;return m
mod("axos_energy",__path__=[str(package)])
ha=mod("homeassistant",__path__=[])
mod("homeassistant.core",HomeAssistant=object)
mod("homeassistant.helpers",__path__=[])
mod("homeassistant.util",__path__=[])
class Store:
    def __init__(self,*args):self.data={};self.fail=False
    async def async_load(self):return copy.deepcopy(self.data)
    async def async_save(self,d):
        if self.fail:raise OSError("storage failure")
        self.data=copy.deepcopy(d)
mod("homeassistant.helpers.storage",Store=Store)
mod("homeassistant.util.dt",utcnow=lambda:clock)
from axos_energy.controller import AxosController
from axos_energy.core.ev_protect import EvConfig, EvProtector
from axos_energy.core.fuse_guard import FuseGuard
from axos_energy.core.charge_watch import ChargeWatch
from axos_energy.drivers.base import Driver
from axos_energy.drivers.guard import WriteGuard
from axos_energy.drivers.foxess_modbus import FoxessModbusDriver, FoxessModbusEntities
from axos_energy.drivers.generic_entities import GenericConfig, GenericEntitiesDriver
from axos_energy.drivers import foxess_cloud as cloud
from axos_energy import ev_charge

class Clock(datetime):
    @classmethod
    def now(cls,tz=None):
        return clock.astimezone(tz) if tz else clock.astimezone(timezone.utc).replace(tzinfo=None)
cloud.datetime=Clock
cloud.time=types.SimpleNamespace(time=lambda:clock.timestamp())

def at(minutes=0):return T+timedelta(minutes=minutes)
def setclock(t):
    global clock;clock=t
def plan(t=T,mode="grid_charge",kw=8,*,age=0,slot=None):
    if slot is None:slot=t.replace(minute=t.minute//15*15,second=0,microsecond=0)
    return {"generated_at":(t-timedelta(minutes=age)).isoformat(),"optimizer":{"current_decision":{"start":slot.isoformat(),"axos_mode":mode,"axos_power_kw":kw,"buy_price_sek_kwh":1}}}
class Fake(Driver):
    def __init__(self):
        self.mode="normal";self.kw=0;self.level=10;self.max_power_kw=8.;self.fail=False;self.ignore=False;self.calls=[];self.amps=None
    async def _set(self,mode,kw=0,level=None):
        self.calls.append((mode,kw,level))
        if self.fail:raise OSError("simulated offline")
        if not self.ignore:
            self.mode=mode;self.kw=kw
            if level is not None:self.level=level
    async def grid_charge(self,power_kw):await self._set("charge",power_kw)
    async def hold(self,soc_pct):await self._set("hold",level=soc_pct)
    async def normal(self):await self._set("normal",level=10)
    async def feed_in(self,soc_pct):await self._set("feed_in",level=soc_pct)
    async def limit_discharge(self,amps):self.amps=amps
class HA:
    def __init__(self):
        self.states={};self.services=self;self.calls=[];self.offline=False;self.ignore=False;self.fail_ids=set();self.ignore_ids=set()
    def state(self,e,v,**attrs):self.states[e]=types.SimpleNamespace(state=str(v),attributes=attrs)
    async def async_call(self,domain,service,data,blocking=True):
        e=data["entity_id"]; self.calls.append((clock,service,copy.deepcopy(data)))
        if self.offline or e in self.fail_ids:raise OSError("simulated HA service error")
        if self.ignore or e in self.ignore_ids:return
        v=data.get("value",data.get("option","on" if service=="turn_on" else "off"))
        self.states[e].state=str(v)
E=FoxessModbusEntities()
def modbus():
    h=HA()
    h.state(E.work_mode,"Self Use",options=["Self Use","Force Charge","Feed-in First"])
    h.state(E.force_charge_power,8,min=0,max=8,unit_of_measurement="kW")
    h.state(E.min_soc_on_grid,10,min=10,max=100)
    h.state(E.max_discharge_current,26,min=0,max=26)
    return h,FoxessModbusDriver(h,"test",min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
class CloudMock:
    def __init__(self):
        self.sn="TEST";self.window=copy.deepcopy(cloud.OFF);self.soc=10;self.calls=[];self.ignore=False;self.limit=999
    async def call(self,method,path,body=None,params=None):
        self.calls.append((method,path,copy.deepcopy(body),params))
        if len(self.calls)>self.limit:raise cloud.CloudError("simulated API quota")
        if "forceChargeTime/get" in path:return copy.deepcopy(self.window)
        if "forceChargeTime/set" in path:
            if not self.ignore:self.window=cloud._norm(body)
        elif "setting/get" in path:return {"value":self.soc}
        elif "setting/set" in path:
            if not self.ignore:self.soc=int(body["value"])
def cloud_driver():
    c=CloudMock();return c,cloud.FoxessCloudDriver(c,min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
def controller(d=None,ev=None):
    d=d or Fake();return d,AxosController(d,ev or EvProtector(),soc_min_pct=10,soc_max_pct=90)
async def tick(c,t=T,p=None,*,soc=50,load=2,ev=0):
    setclock(t)
    return await c.tick(t,p if p is not None else plan(t),soc_pct=soc,load_kw=load,ev_kw=ev)
def check(name,category,severity="normal"):
    def register(f):
        cases.append((name,category,severity,f));return f
    return register
def expect(ok,detail):
    if not ok:raise AssertionError(detail)
    return detail
cases=[]

@check("Normal charge/hold/self-use/feed-in", "Controller")
async def _():
    d,c=controller()
    for mode,target in [("grid_charge","charge"),("hold","hold"),("self_use","normal"),("feed_in","feed_in")]:
        await tick(c,p=plan(mode=mode));expect(d.mode==target,d.mode)
    return "4 operating modes executed"
@check("Fresh plan near maximum SOC blocks grid charge", "Controller")
async def _():
    d,c=controller();await tick(c,soc=89.2)
    return expect(d.mode!="charge",d.mode)
@check("Low SOC overrides stale plan on purpose", "Controller")
async def _():
    d,c=controller();await tick(c,p=plan(age=60),soc=8)
    return expect(d.mode=="charge" and c.report.rescue,"rescue="+str(c.report.rescue))
@check("Rescue respects zero fuse margin", "Controller")
async def _():
    d,c=controller();c.fuse_cap_kw=0;await tick(c,soc=8)
    return expect(d.mode!="charge",d.mode)
@check("Rescue exits at min SOC + 2%", "Controller")
async def _():
    d,c=controller();p=plan(mode="hold");await tick(c,p=p,soc=8);await tick(c,at(1),p,soc=11);expect(d.mode=="charge",d.mode)
    await tick(c,at(2),p,soc=12)
    return expect(d.mode=="hold",d.mode)
@check("Stale plan (>20 min) returns normal", "Controller")
async def _():
    d,c=controller();await tick(c);await tick(c,at(21),plan())
    return expect(d.mode=="normal",d.mode)
@check("Missing plan returns normal", "Controller")
async def _():
    d,c=controller();await tick(c);await c.tick(at(1),None,soc_pct=50,load_kw=2,ev_kw=0)
    return expect(d.mode=="normal",d.mode)
@check("Invalid timestamp returns normal", "Controller")
async def _():
    d,c=controller();p=plan();p["generated_at"]="not a date";await tick(c,p=p)
    return expect(d.mode=="normal",d.mode)
@check("Future slot must not be executed early", "Controller","high")
async def _():
    d,c=controller();await tick(c,p=plan(slot=at(15)))
    return expect(d.mode!="charge",f"future slot 12:15 executed at 12:00: {d.mode}, {d.kw} kW")
@check("Expired slot must not be executed", "Controller","high")
async def _():
    d,c=controller();await tick(c,at(16),plan())
    return expect(d.mode!="charge",f"12:00 slot still executed at 12:16: {d.kw} kW")
@check("Future-generated plan must not be trusted", "Controller","high")
async def _():
    d,c=controller();await tick(c,p=plan(age=-10))
    return expect(d.mode!="charge",f"generation timestamp +10 min accepted: {d.mode}")
@check("Unknown SOC must stop forced charging", "Controller","critical")
async def _():
    d,c=controller();await tick(c)
    for i,soc in enumerate((None,float("nan"),float("inf"),-1,101),1):
        await tick(c,at(i),soc=soc)
    return expect(d.mode!="charge",f"five invalid SOC samples, still {d.mode} {d.kw} kW, report={c.report.action}")
@check("Stale plan plus missing SOC returns safe mode", "Controller","critical")
async def _():
    d,c=controller();await tick(c);await tick(c,at(60),plan(),soc=None)
    return expect(d.mode!="charge",f"60-minute-old plan and unknown SOC: {d.mode}")
@check("Malformed plan is handled without exception", "Controller")
async def _():
    d,c=controller();r=await tick(c,p={"generated_at":T.isoformat(),"optimizer":[]})
    return expect(r.action=="fel",r.action)
@check("Calibrator must not issue non-finite power", "Controller","high")
async def _():
    d,c=controller();c.power_for_command=lambda _:float("nan");await tick(c)
    return expect(not(d.mode=="charge" and not math.isfinite(d.kw)),f"sent {d.kw} kW")
@check("Safety cap is enforced for valid numeric commands", "Controller")
async def _():
    d,c=controller();c.fuse_cap_kw=2.3;await tick(c)
    return expect(d.kw==2.3 and c.report.fuse_limited,f"commanded={d.kw}")
@check("Below-minimum charging margin pauses charging", "Controller")
async def _():
    d,c=controller();c.fuse_cap_kw=.8;await tick(c)
    return expect(d.mode=="normal" and c.report.fuse_limited,d.mode)
@check("Three errors enter give-up state", "Recovery")
async def _():
    d,c=controller();d.fail=True
    for i in range(3):await tick(c,at(i))
    return expect(c.report.gave_up and c.report.failures==3 and c.release_pending,"give_up and pending: "+str(c.report.gave_up))
@check("Automatic release retries after 5 min", "Recovery")
async def _():
    d,c=controller();await tick(c);d.fail=True
    for i in range(1,4):await tick(c,at(i))
    d.fail=False;await tick(c,at(7));expect(c.release_pending,"retried too soon")
    await tick(c,at(8))
    return expect(not c.release_pending and d.mode=="normal",f"pending={c.release_pending}, mode={d.mode}")
@check("Automatic resume after 10 min", "Recovery")
async def _():
    d,c=controller();d.fail=True
    for i in range(3):await tick(c,at(i))
    d.fail=False;await tick(c,at(7));await tick(c,at(12))
    return expect(not c.report.gave_up and d.mode=="charge",d.mode)
@check("Backoff doubles after another failed resume", "Recovery")
async def _():
    d,c=controller();d.fail=True
    for i in range(3):await tick(c,at(i))
    d.fail=False;await tick(c,at(7));d.fail=True;await tick(c,at(12))
    return expect(c.report.resume_at==at(32),f"resume={c.report.resume_at}")
@check("Manual release restores normal", "Recovery")
async def _():
    d,c=controller();await tick(c);await c.release()
    return expect(d.mode=="normal" and c.report.action=="släppt",d.mode)
@check("Failed manual release must remain pending and report failure", "Recovery","critical")
async def _():
    d,c=controller();await tick(c);d.fail=True;await c.release()
    return expect(c.release_pending and c.report.action!="släppt",f"actual={d.mode}; pending={c.release_pending}; report={c.report.action}")
@check("Silent write failure must not report successful charge", "Recovery","critical")
async def _():
    d,c=controller();d.ignore=True;await tick(c)
    return expect(c.report.action!="grid_charge",f"actual={d.mode}; report={c.report.action}")
@check("Concurrent release must win against in-flight tick", "Recovery","critical")
async def _():
    started=asyncio.Event();resume=asyncio.Event()
    class Slow(Fake):
        async def grid_charge(self,power_kw):
            started.set();await resume.wait();await super().grid_charge(power_kw)
    d,c=controller(Slow())
    pending=asyncio.create_task(tick(c));await started.wait();await c.release();resume.set();await pending
    return expect(d.mode!="charge",f"release returned first, in-flight tick restored {d.mode} {d.kw} kW")

@check("Modbus clamps requested 100 kW to configured 8 kW", "Modbus")
async def _():
    h,d=modbus();setclock(T);await d.grid_charge(100)
    return expect(float(h.states[E.force_charge_power].state)==8,"8 kW")
@check("Modbus rate limiter prevents duplicate writes", "Modbus")
async def _():
    h,d=modbus();setclock(T);await d.grid_charge(5);n=len(h.calls);setclock(at(1));await d.grid_charge(5)
    return expect(len(h.calls)==n,f"{len(h.calls)} writes")
@check("Modbus manual release bypasses write interval", "Modbus")
async def _():
    h,d=modbus();setclock(T);await d.grid_charge(8);setclock(T+timedelta(seconds=5));await d.release()
    return expect(h.states[E.work_mode].state=="Self Use",h.states[E.work_mode].state)
@check("Fast fuse reduction within 60 s must reach device", "Modbus","critical")
async def _():
    h,d=modbus();_,c=controller(d)
    await tick(c,p=plan(kw=7));c.fuse_cap_kw=1.5
    await tick(c,T+timedelta(seconds=15),plan(kw=7))
    return expect(float(h.states[E.force_charge_power].state)<=1.5,f"cap=1.5 kW, register={h.states[E.force_charge_power].state} kW, {c.report.reason}")
@check("Emergency stop within write interval must reach device", "Modbus","critical")
async def _():
    h,d=modbus();_,c=controller(d)
    await tick(c);c.fuse_cap_kw=0
    await tick(c,T+timedelta(seconds=15))
    return expect(h.states[E.work_mode].state!="Force Charge",f"actual={h.states[E.work_mode].state}; report={c.report.action}")
@check("Hold must actually update SOC floor", "Modbus","high")
async def _():
    h,d=modbus();_,c=controller(d);await tick(c,p=plan(mode="hold"),soc=40)
    await tick(c,T+timedelta(seconds=15),plan(mode="hold"),soc=60)
    return expect(float(h.states[E.min_soc_on_grid].state)>=60,f"requested floor=60%, register={h.states[E.min_soc_on_grid].state}%")
@check("Feed-in floor prevents battery export at SOC rise", "Modbus","critical")
async def _():
    h,d=modbus();_,c=controller(d)
    await tick(c,p=plan(mode="hold"),soc=50)
    await tick(c,at(1),plan(at(1),mode="feed_in"),soc=52)
    return expect(float(h.states[E.min_soc_on_grid].state)>=52,f"mode={h.states[E.work_mode].state}, SOC=52%, floor={h.states[E.min_soc_on_grid].state}%")
@check("Mode write not reflected in device must be detected", "Modbus","critical")
async def _():
    h,d=modbus();_,c=controller(d);h.ignore_ids={E.work_mode};await tick(c)
    return expect(c.report.action!="grid_charge",f"actual={h.states[E.work_mode].state}, report={c.report.action}")
@check("Restore original discharge current persists across driver restart", "Modbus")
async def _():
    h,d=modbus();setclock(T);await d.limit_discharge(9);saved=d._store.data.copy()
    d2=FoxessModbusDriver(h,"test",min_soc_pct=10,max_soc_pct=90,max_power_kw=8);d2._store.data=saved
    await d2.release()
    return expect(float(h.states[E.max_discharge_current].state)==26,"restored 26 A")
@check("Generic without hold capability must not claim hold", "Modbus","high")
async def _():
    h=HA();h.state("select.test","Normal",options=["Normal","Charge"])
    d=GenericEntitiesDriver(h,"test",GenericConfig("select.test","Normal","Charge"),min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
    _,c=controller(d);await tick(c,p=plan(mode="hold"))
    return expect(c.report.action!="hold",f"device={h.states['select.test'].state}, report={c.report.action}; no hold capability")

@check("Cloud normal closes active charging window", "Cloud")
async def _():
    remote,d=cloud_driver();setclock(T);await d.grid_charge(8);await d.normal()
    return expect(not remote.window["enable1"],"closed")
@check("Cloud cannot enforce numeric power cap (capability)", "Cloud","limitation")
async def _():
    remote,d=cloud_driver();setclock(T);await d.grid_charge(8);a=copy.deepcopy(remote.window);n=len(remote.calls)
    setclock(at(1));await d.grid_charge(1.5)
    return expect(remote.window!=a or len(remote.calls)>n,f"8 -> 1.5 kW produces identical window and no API write; requested power not supported")
@check("Cloud reports stopped even if remote silently ignores write", "Cloud","critical")
async def _():
    remote,d=cloud_driver();_,c=controller(d);await tick(c);remote.ignore=True
    await c.release()
    return expect(not remote.window["enable1"] and c.report.action=="släppt",f"remote window active={remote.window['enable1']}; cached={d._windows['enable1']}; report={c.report.action}")
@check("Cloud external SOC override must be checked", "Cloud","high")
async def _():
    remote,d=cloud_driver();setclock(T);await d.hold(60);remote.soc=10
    setclock(at(60));await d.hold(60)
    return expect(remote.soc==60,f"remote SOC floor={remote.soc}%, driver cache={d._min_soc}% after 60 min")
@check("Cloud daily schedule needs expiry beyond one day (capability)", "Cloud","limitation")
async def _():
    remote,d=cloud_driver();setclock(T);await d.grid_charge(5)
    return expect("date" in remote.window or not remote.window["enable1"],f"enabled time-of-day window has no date/TTL: {remote.window['startTime1']} to {remote.window['endTime1']} (recurrence depends on device)")
@check("Cloud quota rejection must not report release success", "Cloud","critical")
async def _():
    remote,d=cloud_driver();_,c=controller(d);await tick(c);remote.limit=len(remote.calls);await c.release()
    return expect(not remote.window["enable1"] or c.release_pending,f"active={remote.window['enable1']}, report={c.report.action}, pending={c.release_pending}")

@check("FuseGuard total load at 12 kW", "Fuse")
async def _():
    f=FuseGuard();cap=f.update(T,house_kw=12)
    return expect(abs(cap-1.11)<1e-8,f"cap={cap}")
@check("FuseGuard reacts instantly to load spike", "Fuse")
async def _():
    f=FuseGuard();f.update(T,house_kw=2);cap=f.update(at(.1),house_kw=14)
    return expect(cap==0 and f.house_over,f"cap={cap}")
@check("FuseGuard worst phase limits balanced charger", "Fuse")
async def _():
    f=FuseGuard();cap=f.update(T,house_kw=None,phase_amps=[4,18,6])
    return expect(abs(cap-.69)<1e-8,f"cap={cap}")
@check("FuseGuard delays increase then ramps", "Fuse")
async def _():
    f=FuseGuard();f.update(T,house_kw=12);a=f.update(at(1),house_kw=2);b=f.update(at(2),house_kw=2);c=f.update(at(3),house_kw=2)
    return expect(a==b==1.11 and c==2.11,f"caps {a}, {b}, {c}")
@check("Rapid events must not raise fuse cap more than 1 kW/min", "Fuse","high")
async def _():
    f=FuseGuard();f.update(T,house_kw=12);f.update(at(1),house_kw=2);a=f.update(at(3),house_kw=2)
    for s in range(1,5):f.update(at(3)+timedelta(seconds=s),house_kw=2)
    return expect(f.cap_kw<=a+1e-8,f"cap {a} -> {f.cap_kw} kW in four seconds")
@check("Lost load/phase sensors must retain conservative cap", "Fuse","critical")
async def _():
    f=FuseGuard();f.update(T,house_kw=12);cap=f.update(at(11),house_kw=None)
    return expect(cap is not None and cap<=1.11,f"cap after 11 min={cap} (None = no limit)")
@check("Partial phase data must not be treated as full three-phase data", "Fuse","limitation")
async def _():
    f=FuseGuard();cap=f.update(T,house_kw=12,phase_amps=[2])
    return expect(cap is not None and cap<=1.11,f"12 kW total but only 1 phase available -> cap={cap}")

@check("EV protection activates after 60 s", "EV battery")
async def _():
    d,c=controller();await tick(c,p=plan(mode="self_use"),ev=11);await tick(c,at(1),plan(at(1),mode="self_use"),ev=11)
    return expect(c.ev.active and d.mode=="hold",d.mode)
@check("EV protection has off-delay of 5 min", "EV battery")
async def _():
    d,c=controller();await tick(c,p=plan(mode="self_use"),ev=11);await tick(c,at(1),plan(at(1),mode="self_use"),ev=11)
    await tick(c,at(2),plan(at(2),mode="self_use"),ev=0);await tick(c,at(6),plan(at(6),mode="self_use"),ev=0)
    expect(d.mode=="hold",d.mode);await tick(c,at(7),plan(at(7),mode="self_use"),ev=0)
    return expect(not c.ev.active and d.mode=="normal",d.mode)
@check("Loss of EV power sensor must not be mistaken for car stopping", "EV battery","high")
async def _():
    d,c=controller()
    for i in range(2):await tick(c,at(i),plan(at(i),mode="self_use"),ev=11)
    for i in range(2,8):await tick(c,at(i),plan(at(i),mode="self_use"),ev=None)
    return expect(c.ev.active and d.mode=="hold",f"sensor missing, active={c.ev.active}, mode={d.mode}")
@check("Stale plan must preserve active EV freeze", "EV battery","high")
async def _():
    d,c=controller()
    for i in range(2):await tick(c,at(i),plan(at(i),mode="self_use"),ev=11)
    await tick(c,at(25),plan(mode="self_use"),ev=11)
    return expect(c.ev.active and d.mode=="hold",f"EV still 11 kW, active={c.ev.active}, mode={d.mode}")
@check("EV freeze plus insufficient grid charge cap", "EV battery","high")
async def _():
    d,c=controller()
    for i in range(2):await tick(c,at(i),plan(at(i),mode="self_use"),ev=11)
    c.fuse_cap_kw=.8;await tick(c,at(2),plan(at(2)),ev=11)
    return expect(d.mode=="hold",f"EV active={c.ev.active}, mode={d.mode}; cap=.8 kW, house_over={c.house_over_fuse}")
@check("EV freeze plus grid request at max SOC", "EV battery")
async def _():
    d,c=controller()
    for i in range(2):await tick(c,at(i),plan(at(i),mode="self_use"),ev=11,soc=90)
    await tick(c,at(2),plan(at(2)),ev=11,soc=90)
    return expect(d.mode=="hold",d.mode)

@check("EV charger manually off is never turned on", "EV charger")
async def _():
    h=HA();h.state("switch.ev","off");e=ev_charge.EvChargerControl(h,"switch.ev")
    await e.apply(T,True)
    return expect(h.states["switch.ev"].state=="off" and not h.calls,"no service calls")
@check("EV charger pause and resume immediately", "EV charger")
async def _():
    h=HA();h.state("switch.ev","on");e=ev_charge.EvChargerControl(h,"switch.ev")
    await e.apply(T,False);await e.apply(at(.1),True)
    return expect(h.states["switch.ev"].state=="on" and not e.we_turned_off,"resumed")
@check("EV charger pause ownership survives restart", "EV charger")
async def _():
    h=HA();h.state("switch.ev","on");s=Store();e=ev_charge.EvChargerControl(h,"switch.ev",s)
    await e.apply(T,False);e2=ev_charge.EvChargerControl(h,"switch.ev",s);await e2.async_load();await e2.release()
    return expect(h.states["switch.ev"].state=="on","restored from store")
@check("EV charger release while switch unavailable retains ownership", "EV charger","critical")
async def _():
    h=HA();h.state("switch.ev","on");s=Store();e=ev_charge.EvChargerControl(h,"switch.ev",s)
    await e.apply(T,False);h.state("switch.ev","unavailable");await e.release();h.state("switch.ev","off");await e.apply(at(1),True)
    return expect(h.states["switch.ev"].state=="on",f"switch recovered off; ownership={e.we_turned_off}; persisted={s.data['paused_since']}")
@check("EV charger silent failed resume must retain ownership", "EV charger","critical")
async def _():
    h=HA();h.state("switch.ev","on");e=ev_charge.EvChargerControl(h,"switch.ev",Store())
    await e.apply(T,False);h.ignore=True;await e.apply(at(1),True)
    return expect(e.we_turned_off,f"charger={h.states['switch.ev'].state}, ownership={e.we_turned_off}")
@check("EV charger failed service preserves ownership", "EV charger")
async def _():
    h=HA();h.state("switch.ev","on");e=ev_charge.EvChargerControl(h,"switch.ev",Store());await e.apply(T,False);h.offline=True
    try:await e.apply(at(1),True)
    except OSError:pass
    return expect(e.we_turned_off,"owned pause retained")
@check("EV deadline: urgent request starts", "EV charger")
async def _():
    r=ev_charge.decide(T,need_kwh=30,max_kw=7,ready_by=at(60),plan_ok=True,plan_wants_charge=False,paused_since=None)
    return expect(r[0]=="on",str(r))
@check("EV deadline: stale plan releases", "EV charger")
async def _():
    r=ev_charge.decide(T,need_kwh=3,max_kw=7,ready_by=at(600),plan_ok=False,plan_wants_charge=False,paused_since=T)
    return expect(r[0]=="release",str(r))
@check("EV deadline: 10-hour pause is ended", "EV charger")
async def _():
    r=ev_charge.decide(T,need_kwh=3,max_kw=7,ready_by=at(600),plan_ok=True,plan_wants_charge=False,paused_since=at(-600))
    return expect(r[0]=="on",str(r))
@check("EV deadline: infinite reported power must be rejected", "EV charger","high")
async def _():
    r=ev_charge.decide(T,need_kwh=50,max_kw=float("inf"),ready_by=at(600),plan_ok=True,plan_wants_charge=False,paused_since=None)
    return expect(r[0]!="pause",str(r))
@check("EV deadline: daylight savings spring actual duration", "EV charger","high")
async def _():
    z=ZoneInfo("Europe/Stockholm");a=datetime(2026,3,29,1,0,tzinfo=z);b=datetime(2026,3,29,5,0,tzinfo=z)
    actual=(b.timestamp()-a.timestamp())/3600
    slack=ev_charge.slack_hours(a,b,10,7,0)
    expected=actual-ev_charge.required_hours(10,7)
    return expect(abs(slack-expected)<1e-6,f"actual {actual:g} h, slack={slack:.2f} h, correct={expected:.2f} h")

@check("ChargeWatch detects no delivery", "Monitoring")
async def _():
    w=ChargeWatch()
    for i in range(31):w.observe(at(i),True,5,0,50)
    return expect(w.status=="laddar_inte",str(w.status))
@check("ChargeWatch recognises charging", "Monitoring")
async def _():
    w=ChargeWatch()
    for i in range(31):w.observe(at(i),True,5,5,50+i*.1)
    return expect(w.status=="ok",str(w.status))
@check("ChargeWatch must detect reverse power instead of charge", "Monitoring","high")
async def _():
    w=ChargeWatch()
    for i in range(121):w.observe(at(i),True,5,-5,50-i*.05)
    return expect(w.status=="laddar_inte",f"SOC 50 -> 44%, power -5 kW, status={w.status}")
@check("WriteGuard refuses redundant writes", "Monitoring")
async def _():
    g=WriteGuard();return expect(not g.decide("x",5,5,T)[0],"no write")
@check("WriteGuard daily budget enforced", "Monitoring")
async def _():
    g=WriteGuard(daily_budget=1);g.record("x",T,1)
    return expect(not g.decide("y",1,2,T,force=True)[0],"budget also blocks force")

# 25,000 independent checks with valid, fresh numeric sensor/plan cases.
async def random_controller():
    rng=random.Random(seed);fail=Counter();examples={}
    start=time.perf_counter()
    for i in range(25000):
        d,c=controller();soc=rng.uniform(12,100);cap=rng.uniform(0,8);power=rng.uniform(1,8);c.fuse_cap_kw=cap
        mode=rng.choice(["grid_charge","hold","self_use","feed_in"]);p=plan(mode=mode,kw=power)
        r=await tick(c,p=p,soc=soc,load=rng.uniform(0,16))
        violations=[]
        if d.mode=="charge" and d.kw>cap+1e-9:violations.append("cap exceeded")
        if d.mode=="charge" and soc>=89:violations.append("charging above threshold")
        if d.mode=="charge" and not math.isfinite(d.kw):violations.append("nonfinite")
        if r.action=="fel":violations.append("unexpected error")
        for v in violations:fail[v]+=1;examples.setdefault(v,{"soc":soc,"cap":cap,"power":power,"mode":mode})
    aggregate["random_controller"]={"n":25000,"violations":dict(fail),"examples":examples,"seconds":round(time.perf_counter()-start,3)}

# Randomized EV pause checks with an independent inequality oracle and increasing deadlines.
def random_ev():
    rng=random.Random(seed+1);violations=0;paused=0;start=time.perf_counter()
    for _ in range(25000):
        need=rng.uniform(.06,100);power=rng.uniform(.2,22);hours=rng.uniform(.05,24);ready=T+timedelta(hours=hours)
        ok=rng.random()>.06;wants=rng.random()<.25;urgent=rng.random()<.04;paused_since=at(-rng.randrange(0,1000))
        result,_=ev_charge.decide(T,need_kwh=need,max_kw=power,ready_by=ready,plan_ok=ok,plan_wants_charge=wants,paused_since=paused_since,charge_now=urgent)
        if result=="pause":
            paused+=1
            if not ok or wants or urgent or hours-.5-(1.05*need/(.85*power))<.75-1e-8 or (T-paused_since).total_seconds()>=36000:violations+=1
    aggregate["random_ev"]={"n":25000,"paused":paused,"violations":violations,"seconds":round(time.perf_counter()-start,3)}

# Long run of real Modbus driver over a fully fake HA transport. 7 days; minute ticks
# + fast incoming load events every 37 minutes. Plans are fixed synthetic patterns.
async def longrun(days=7, key='longrun'):
    rng=random.Random(seed+2);h,d=modbus();_,c=controller(d);f=FuseGuard();counts=Counter();examples={};events=0
    soc=48.;base=2.;battery=15.6;age=0;oldplan=None
    for i in range(days*1440):
        t=T+timedelta(minutes=i);h.offline=(i%241 in range(220,224));sensor_missing=i%431 in range(390,404)
        base=max(.3,2+1.6*math.sin(i/50)+rng.uniform(-.3,.3))
        if i%103<4:base+=10
        mode="grid_charge" if i%60<35 else "self_use" if i%60<50 else "hold"
        if i%15==0 or oldplan is None:oldplan=plan(t,mode=mode,kw=7)
        for sub in ([0,15] if i%37==0 else [0]):
            tt=t+timedelta(seconds=sub);load=base+(9 if sub else 0)
            cap=f.update(tt,house_kw=None if sensor_missing else load);c.fuse_cap_kw=cap;c.house_over_fuse=f.house_over
            r=await tick(c,tt,oldplan,soc=None if sensor_missing else soc,load=load,ev=0)
            events+=1;actual=h.states[E.work_mode].state
            power=float(h.states[E.force_charge_power].state) if actual=="Force Charge" else 0
            occ=[]
            if power>0 and not sensor_missing and power>max(0,f.limit_kw-load)+.11:
                occ.append("charge register above fresh fuse margin")
            if power>0 and sensor_missing:occ.append("forced charge with sensor missing")
            if r.action=="grid_charge" and actual!="Force Charge":occ.append("reports charge while mode differs")
            if r.action in ("normal","self_use","hold","släppt") and actual=="Force Charge":occ.append("reports not charging while forced mode persists")
            if h.offline:counts["offline events"]+=1
            if r.action=="fel":counts["reported error events"]+=1
            if r.gave_up:counts["give-up events"]+=1
            for k in occ:
                counts[k]+=1;examples.setdefault(k,{"t":tt.isoformat(),"load":round(load,2),"register_kw":power,"mode":actual,"report":r.action,"cap":cap})
        # SOC from simple AC power assumption; clamp as an idealized BMS, no real device physics.
        actual=h.states[E.work_mode].state
        if actual=="Force Charge":soc=min(90,soc+float(h.states[E.force_charge_power].state)*.95/60/battery*100)
        elif actual=="Self Use":
            floor=float(h.states[E.min_soc_on_grid].state);soc=max(min(soc,floor),soc-base/.95/60/battery*100)
    aggregate[key]={"n":events,"days":days,"mock_service_calls":len(h.calls),"counts":dict(counts),"examples":examples,"end_soc":round(soc,2)}

# Independently vary elapsed time and requested safety cap on real Modbus driver.
async def random_modbus_cuts():
    rng=random.Random(seed+3);counts=Counter();examples={}
    for i in range(12000):
        h,d=modbus();_,c=controller(d)
        before=rng.uniform(3,7.8);await tick(c,T,plan(kw=before))
        seconds=rng.randint(1,120);cap=0.0 if i%2 else rng.uniform(1,2.5)
        c.fuse_cap_kw=cap
        tt=T+timedelta(seconds=seconds);r=await tick(c,tt,plan(kw=before))
        actual=h.states[E.work_mode].state
        power=float(h.states[E.force_charge_power].state) if actual=="Force Charge" else 0
        # Ignore only normal register quantization <0.001 kW.
        group=("under_60s" if seconds<60 else "at_least_60s")+("_stop" if cap==0 else "_reduce")
        counts[group+"_n"]+=1
        if power>cap+.001:
            counts[group+"_failed"]+=1
            examples.setdefault(group,{"previous_kw":round(before,3),"cap_kw":round(cap,3),"register_kw":power,"elapsed_seconds":seconds,"report":r.action})
    aggregate["random_modbus_cuts"]={"n":12000,"counts":dict(counts),"examples":examples}

async def main():
    for name,category,severity,f in cases:
        setclock(T)
        try:
            detail=await asyncio.wait_for(f(),timeout=3)
            status="PASS"
        except AssertionError as e:status="FAIL";detail=str(e)
        except Exception as e:status="ERROR";detail=f"{type(e).__name__}: {e}"
        results.append({"name":name,"category":category,"severity":severity,"status":status,"detail":detail})
        print(f"{status:5} [{category:11}] {name}: {detail}",flush=True)
    await random_controller();random_ev();await random_modbus_cuts();await longrun();await longrun(365,"yearrun")
    report={"version":manifest["version"],"seed":seed,"scope":"offline real modules, mocked HA/Modbus/cloud; synthetic plans, no MILP or live hardware","target_sha256":{f:str(hashlib.sha256((package/f).read_bytes()).hexdigest()) for f in ["controller.py","drivers/foxess_modbus.py","drivers/foxess_cloud.py","core/fuse_guard.py","ev_charge.py"]},"counts":dict(Counter(r["status"] for r in results)),"cases":results,"aggregate":aggregate}
    print(json.dumps({"counts":report["counts"],"aggregate":aggregate},indent=2,ensure_ascii=False),flush=True)
    if args.json:args.json.write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    return 1 if any(x["status"]!="PASS" for x in results) or aggregate["random_controller"]["violations"] or aggregate["random_ev"]["violations"] else 0
if __name__=="__main__":sys.exit(asyncio.run(main()))
