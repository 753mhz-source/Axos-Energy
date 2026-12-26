#!/usr/bin/env python3
"""AXOS 3.6.0 additional offline tests: EV current policy, onboarding diagnostics,
dashboard template and device/restore edge cases. No hardware or live HA.
Run with package directory and --json. Requires preceding test scripts.
"""
import asyncio, json, types, math, random, copy
from collections import Counter
import axos_323_followup_tests as prev
a=prev.a;h=prev.h
from datetime import timedelta
class Registry:
    def __init__(self):self.entities={}
    def async_get(self,e):return self.entities.get(e)
h.mod("homeassistant.helpers.entity_registry",async_get=lambda ha:ha.registry)
h.mod("homeassistant.helpers.device_registry",async_get=lambda ha:ha.devices)
from homeassistant.util import dt
dt.as_local=lambda t:t.astimezone(h.ZoneInfo("Europe/Stockholm"))
dt.now=lambda:h.clock
from axos_energy.ev_current import target_amps,EvCurrentControl
from axos_energy.core.install_check import InstallCheck
from axos_energy.dashboard import build_config,PLACEHOLDERS
from axos_energy.const import CONF_SOLAR_ENTITY,CONF_LOAD_ENTITY,CONF_SOC_ENTITY,CONF_PRICE_ENTITY,CONF_PEAK_GRID_ENTITY
from axos_energy.drivers.brands import make_brand_driver
cases=[]
def check(name,category):
    def register(f):
        cases.append((name,category,f));return f
    return register
expect=prev.expect
class HA(h.HA):
    def __init__(self):
        super().__init__();self.registry=Registry();self.devices=types.SimpleNamespace(devices={})
        self.states=States();self.service_calls=[]
    def state(self,e,v,platform='test',device_id='dev',**attrs):
        super().state(e,v,**attrs);self.states[e].entity_id=e
        self.registry.entities[e]=types.SimpleNamespace(entity_id=e,device_id=device_id,platform=platform)
    async def async_call(self,domain,service,data,blocking=True):
        self.service_calls.append((domain,service,dict(data)))
        if domain=="easee":
            if self.offline:raise OSError("offline")
            return
        await super().async_call(domain,service,data,blocking=blocking)
class States(dict):
    def async_all(self,domain=None):
        return [v for k,v in self.items() if not domain or k.split('.')[0]==domain]
def current_fixture(max_a=16,min_a=6,phases=3,original=16,easee=False):
    ha=HA();ha.state("switch.ev","on",platform="easee" if easee else "test")
    ha.state("number.ev_amps",original,min=6,max=32,unit_of_measurement="A")
    ctl=EvCurrentControl(ha,switch_entity="switch.ev",current_entity=None if easee else "number.ev_amps",max_a=max_a,min_a=min_a,phases=phases)
    h.setclock(h.T)
    return ha,ctl
def amps(**kw):
    d=dict(max_a=16,min_a=6,phases=3,ev_kw=0.,fuse_room_kw=None,fuse_phases=3,peak_room_kw=None,solar_surplus_kw=None)
    d.update(kw);return target_amps(**d)
@check("Nominal current follows available per-phase fuse room","EV current")
async def _():
    x=amps(ev_kw=6.9,fuse_room_kw=1.38)
    return expect(x==12,f"10 A + 2 A headroom -> {x} A")
@check("Peak cap and solar cap both restrict charging current","EV current")
async def _():
    x=amps(ev_kw=6.9,peak_room_kw=0.69,solar_surplus_kw=5)
    return expect(x==7,f"5 kW solar -> 7 A; got {x} A")
@check("Insufficient fuse headroom must not request minimum current above safe limit","EV current")
async def _():
    x=amps(ev_kw=0,fuse_room_kw=1.0)
    return expect(x*0.69<=1.0,f"1 kW room; request {x} A = {x*.69:.2f} kW")
@check("Negative fuse margin must not continue charging even at minimum current","EV current")
async def _():
    x=amps(ev_kw=4.14,fuse_room_kw=-3.0)
    return expect(x*.69<=1.14+1e-6,f"allowed 1.14 kW; request {x} A = {x*.69:.2f} kW")
@check("Invalid configured minimum greater than maximum must never exceed maximum","EV current")
async def _():
    x=amps(max_a=6,min_a=16)
    return expect(x<=6,f"configured max=6 A, min=16 A; request {x} A")
@check("Immediate reduction, rate-limited increase, no redundant writes","EV current")
async def _():
    ha,c=current_fixture();await c.update(16,"normal")
    h.setclock(h.T+timedelta(seconds=5));await c.update(8,"cap")
    expect(ha.states["number.ev_amps"].state=="8","cut not applied")
    await c.update(12,"room");expect(c.sent==8,"increase too soon")
    h.setclock(h.T+timedelta(seconds=65));await c.update(12,"room");await c.update(12,"same")
    return expect(c.sent==12 and len(ha.service_calls)==3,f"writes={len(ha.service_calls)}; final={c.sent}")
@check("Easee dynamic limit refreshes before TTL and restores full current","EV current")
async def _():
    ha,c=current_fixture(easee=True);await c.update(8,"cap")
    expect(ha.service_calls[-1][2]["time_to_live"]==15,"TTL incorrect")
    h.setclock(h.at(9));await c.update(8,"same");expect(len(ha.service_calls)==1,"premature renew")
    h.setclock(h.at(10));await c.update(8,"same");expect(len(ha.service_calls)==2,"no renew")
    await c.release()
    return expect(ha.service_calls[-1][2]["current"]==16 and c.sent is None,f"calls={ha.service_calls}")
@check("Ignored EV current write is detected or retried on next round","EV current")
async def _():
    ha,c=current_fixture();ha.ignore_ids.add("number.ev_amps")
    await c.update(6,"cap");ha.ignore_ids.clear();h.setclock(h.at(1));await c.update(6,"same")
    return expect(ha.states["number.ev_amps"].state=="6",f"actual={ha.states['number.ev_amps'].state} A; cached={c.sent}; writes={len(ha.service_calls)}")
@check("Failed release must keep restoration pending after communication returns","EV current")
async def _():
    ha,c=current_fixture();await c.update(6,"cap");ha.offline=True;await c.release()
    ha.offline=False;h.setclock(h.at(1));await c.release()
    return expect(ha.states["number.ev_amps"].state=="16",f"actual={ha.states['number.ev_amps'].state} A; cached={c.sent}")
def make_co(ha,ctl,**kwargs):
    opts=dict(conf={},hass=ha,controller=None,ev_current=ctl,fuse_guard=types.SimpleNamespace(room_kw=None,phases=3),
              peak_guard=types.SimpleNamespace(room_kw=None),_ev_current_ctl=lambda:ctl,
              _charge_now_active=lambda _:False)
    opts.update(kwargs)
    return types.SimpleNamespace(**opts)
async def ev_tick(co,charging=True,ev_kw=0.):
    return await a.actual_method("_ev_current_tick",dict(target_amps=target_amps,
        CONF_SOLAR_ENTITY=CONF_SOLAR_ENTITY,CONF_LOAD_ENTITY=CONF_LOAD_ENTITY,
        _kw=lambda ha,e:float(ha.states[e].state) if e in ha.states else None,dt_util=dt))(co,charging,ev_kw)
@check("Actual coordinator pauses EV when fuse room is below charging minimum","EV coordinator")
async def _():
    ha,c=current_fixture();co=make_co(ha,c,fuse_guard=types.SimpleNamespace(room_kw=1.,phases=3))
    await ev_tick(co,ev_kw=0.)
    return expect(ha.states["switch.ev"].state=="off" or float(ha.states["number.ev_amps"].state)*.69<=1.,f"switch={ha.states['switch.ev'].state}; current={c.sent} A")
@check("Actual coordinator does not assume unlimited fuse margin when unavailable","EV coordinator")
async def _():
    ha,c=current_fixture();co=make_co(ha,c);await ev_tick(co)
    return expect(ha.states["switch.ev"].state=="off" or c.sent is None or c.sent<=6,f"no measured margin; sent={c.sent} A")
@check("Actual coordinator honors solar preference when enough surplus exists","EV coordinator")
async def _():
    ha,c=current_fixture();ha.state("sensor.pv",6);ha.state("sensor.load",1)
    co=make_co(ha,c,conf={"ev_solar_only":True,CONF_SOLAR_ENTITY:"sensor.pv",CONF_LOAD_ENTITY:"sensor.load"})
    await ev_tick(co)
    return expect(c.sent==7,f"5 kW surplus; sent={c.sent} A")
@check("Current control-only run refreshes fuse guard even with battery control off","EV coordinator")
async def _():
    ha,c=current_fixture();co=prev.coordinator(hass=ha,controller=None)
    co.ev_current=c;co._ev_tick=lambda *args:ev_tick(make_co(ha,c))
    calls=[];co._update_fuse_guard=lambda *args:calls.append(args)
    await prev.control_tick(co)
    return expect(bool(calls),f"fuse refresh calls={len(calls)}; current={c.sent} A")
def day(chk,*,soc=lambda i:40+10*math.sin(i/300),load=1.2,solar=lambda i:3.0 if 600<i<1000 else 0.,price=True,forecast=3.0):
    for i in range(1441):
        chk.feed(h.T.replace(hour=0)+timedelta(minutes=i),soc=soc(i),load_kw=load,solar_kw=solar(i),price_ok=price,forecast_kw=forecast)
    return chk
@check("Healthy installation gives no warnings after 24 hours","Install")
async def _():
    c=day(InstallCheck())
    ok,warn=c.findings()
    return expect(c.due(h.T.replace(hour=0)+timedelta(days=1)) and len(ok)==4 and not warn,f"OK={ok}; WARN={warn}")
@check("Wrong SOC / load / night PV / missing prices are caught","Install")
async def _():
    c=day(InstallCheck(),soc=lambda i:120,load=600,solar=lambda i:2.,price=False)
    ok,warn=c.findings(True)
    return expect(len(warn)==4,f"warnings={warn}")
@check("Absent solar despite expected sun is caught by pure diagnostic","Install")
async def _():
    c=day(InstallCheck(),solar=lambda i:0.,forecast=3)
    return expect(any("forecast" in w for w in c.findings(True)[1]),f"warnings={c.findings(True)[1]}")
@check("Install timing and persistence are reproducible","Install")
async def _():
    c=InstallCheck()
    for i in range(720):c.feed(h.T+timedelta(minutes=i),soc=40+i/100,load_kw=1,solar_kw=0,price_ok=True)
    expect(not c.due(h.at(720)),"too early")
    d=InstallCheck.from_dict(c.to_dict())
    return expect(d.due(h.at(1440)) and d.samples==720 and d.soc==c.soc,f"samples={d.samples}; saved observations={len(d.soc)}")
def install_co(ha):
    return types.SimpleNamespace(hass=ha,conf={CONF_PRICE_ENTITY:"sensor.price",CONF_SOC_ENTITY:"sensor.soc",CONF_LOAD_ENTITY:"sensor.load",CONF_SOLAR_ENTITY:"sensor.pv"},
        install_check=InstallCheck(),_install_store=h.Store(),english=True,
        data={"solar_forecast_now_kw":3.0,"solar_forecast":{"watts":{h.T.isoformat():3000}}})
async def install_tick(co):
    def num(ha,e):
        try:return float(ha.states[e].state)
        except (ValueError,KeyError):return None
    await a.actual_method("_install_tick",dict(dt_util=dt,_num=num,_kw=num,CONF_PRICE_ENTITY=CONF_PRICE_ENTITY,
        CONF_SOC_ENTITY=CONF_SOC_ENTITY,CONF_LOAD_ENTITY=CONF_LOAD_ENTITY,CONF_SOLAR_ENTITY=CONF_SOLAR_ENTITY))(co,h.T)
@check("Installation coordinator passes forecast into diagnostic sensor check","Install")
async def _():
    ha=HA();ha.state("sensor.price",1);ha.state("sensor.soc",50);ha.state("sensor.load",2);ha.state("sensor.pv",0)
    co=install_co(ha);await install_tick(co)
    return expect(co.install_check.forecast_max_kw>0,f"forecast input supplied 3 kW; captured={co.install_check.forecast_max_kw}")
@check("Installation diagnostic rejects nonnumeric electricity price","Install")
async def _():
    ha=HA();ha.state("sensor.price","not_a_price");ha.state("sensor.soc",50);ha.state("sensor.load",2);ha.state("sensor.pv",0)
    co=install_co(ha);await install_tick(co)
    return expect(co.install_check.no_price==1,f"sample count={co.install_check.samples}; missing price={co.install_check.no_price}")
@check("Dashboard substitutes actual sensor names and omits missing optional fields","Dashboard")
async def _():
    conf={CONF_SOLAR_ENTITY:"sensor.user_pv",CONF_LOAD_ENTITY:"sensor.user_load",CONF_SOC_ENTITY:"sensor.user_soc"}
    cfg=build_config(conf,None);s=json.dumps(cfg)
    return expect(all(v in s for v in conf.values()) and not any(x in s for x in [*PLACEHOLDERS,"weather.forecast_home"]),f"views={len(cfg['views'])}; provided sensors inserted, unmapped placeholders removed")
@check("English and Swedish translation keys match recursively","Translation")
async def _():
    def paths(d,p=()):
        if isinstance(d,dict):
            return {x for k,v in d.items() for x in paths(v,p+(k,))}
        return {p}
    sv=paths(json.loads((h.package/"translations/sv.json").read_text()));en=paths(json.loads((h.package/"translations/en.json").read_text()))
    return expect(sv==en,f"Swedish keys={len(sv)} English keys={len(en)}; missing English={list(sv-en)[:5]}; missing Swedish={list(en-sv)[:5]}")
def driver(key):
    ha=HA();d=make_brand_driver(key,ha,"test",min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
    return ha,d
@check("Two complete same-brand devices require explicit selection, not lexicographic guessing","Discovery")
async def _():
    ha,d=driver("sungrow")
    for p in ("aaa","zzz"):
        ha.state(f"select.{p}_ems_mode","self_consumption",platform="sungrow_modbus",device_id=p,options=["self_consumption","forced"])
        ha.state(f"select.{p}_battery_forced_charge_discharge","stop",platform="sungrow_modbus",device_id=p,options=["stop","charge"])
        ha.state(f"number.{p}_battery_forced_charge_discharge_power",2000,platform="sungrow_modbus",device_id=p,min=0,max=8000)
    return expect(bool(d.missing()),f"two fully eligible devices; missing={d.missing()}; auto-bound device={d._device}")
@check("Wrong integration cannot be discovered through registered-entity fallback","Discovery")
async def _():
    ha,d=driver("goodwe");ha.state("select.unrelated_inverter_operation_mode","general",platform="unrelated",options=["general","eco_charge"])
    return expect(bool(d.missing()),f"no GoodWe integration present; driver resolves {d._find('mode')}; missing={d.missing()}")
@check("Victron intentional zero discharge limit is not increased on normal/release","Recovery")
async def _():
    ha,d=driver("victron")
    ha.state("select.site_settings_ess_mode","SELF_CONSUMPTION",platform="victron",options=["SELF_CONSUMPTION","KEEP_CHARGED"])
    ha.state("number.site_settings_ess_maxdischargepower",0,platform="victron",min=-1,max=10000)
    h.setclock(h.T);await d.release()
    limit=ha.states[d.ent("discharge")].state
    return expect(float(limit)==0,f"initial=0 W; release={limit} W")
def random_cases():
    rng=random.Random(3602026);count=Counter();examples={}
    for i in range(10000):
        phases=rng.choice([1,3]);fuse_phases=3;max_a=rng.choice([16,32]);min_a=6
        ev=rng.uniform(0,max_a*phases*.23);fuse=rng.uniform(-7,12);peak=rng.choice([None,rng.uniform(-4,10)])
        solar=rng.choice([None,rng.uniform(0,12)])
        raw=min(max_a,ev/(phases*.23)+fuse/(fuse_phases*.23))
        if peak is not None:raw=min(raw,(ev+peak)/(phases*.23))
        if solar is not None:raw=min(raw,solar/(phases*.23))
        x=amps(max_a=max_a,min_a=min_a,phases=phases,ev_kw=ev,fuse_room_kw=fuse,fuse_phases=fuse_phases,peak_room_kw=peak,solar_surplus_kw=solar)
        count["scenarios"]+=1
        fuse_limit=ev/(phases*.23)+fuse/(fuse_phases*.23)
        if fuse_limit<min_a:
            count["fuse headroom alone below minimum"]+=1
            if x>0 and x>fuse_limit+1e-6:
                count["current requested above calculated fuse limit"]+=1
        if raw>=min_a:
            count["feasible"]+=1
            if x>raw+1e-6:count["feasible overshoot"]+=1
        else:
            count["below minimum: no feasible running current"]+=1
            if x>=min_a:
                count["minimum requested despite infeasible current"]+=1
                examples.setdefault("min_floor",dict(raw_a=round(raw,2),requested_a=x,ev_kw=round(ev,2),fuse_room_kw=round(fuse,2),peak_room_kw=peak,solar_kw=solar))
    return {"counts":dict(count),"examples":examples}
async def main():
    out=[]
    for n,c,f in cases:
        try:d=await asyncio.wait_for(f(),5);st="PASS"
        except AssertionError as e:d=str(e);st="FAIL"
        except Exception as e:d=f"{type(e).__name__}: {e}";st="ERROR"
        out.append(dict(name=n,category=c,status=st,detail=d))
        print(f"{st:5} [{c}] {n}: {d}",flush=True)
    rand=random_cases();print(rand)
    rep={"version":h.manifest["version"],"scope":__doc__,"counts":dict(Counter(r["status"] for r in out)),"cases":out,"randomized":rand}
    if h.args.json:h.args.json.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+"\n")
    return int(any(r["status"]!="PASS" for r in out))
if __name__=="__main__":raise SystemExit(asyncio.run(main()))
