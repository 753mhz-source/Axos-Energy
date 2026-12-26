#!/usr/bin/env python3
"""AXOS 3.4.0 brand-adapter acceptance tests against offline HA doubles.
No real hardware; fixtures are explicit representations of the interfaces expected
by the drivers, not a verification of external integrations/firmware. Requires
axos_stress_test.py in the same folder. Run with package path and --json.
"""
import asyncio, json, types, random
from collections import Counter
import importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('stress',Path(__file__).with_name('stress_harness.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
class Registry:
    def __init__(self):self.entities={}
    def async_get(self,e):return self.entities.get(e)
h.mod("homeassistant.helpers.entity_registry",async_get=lambda ha:ha.registry)
h.mod("homeassistant.helpers.device_registry",async_get=lambda ha:ha.devices)
from homeassistant.util import dt
dt.as_local=lambda moment:moment.astimezone(h.ZoneInfo("Europe/Stockholm"))
from axos_energy.drivers.brands import BRANDS,make_brand_driver,DriverError
cases=[]
def check(name,category):
    def register(f):
        cases.append((name,category,f));return f
    return register
def expect(ok,msg):
    if not ok:raise AssertionError(msg)
    return msg
class States(dict):
    def async_all(self,domain=None):
        return [v for k,v in self.items() if not domain or k.split('.')[0]==domain]
class HA(h.HA):
    def __init__(self):
        super().__init__();self.states=States();self.registry=Registry()
        self.devices=types.SimpleNamespace(devices={})
        self.service_calls=[];self.physical={"mode":"normal","watts":0}
        self.ignore_services=set()
    def state(self,e,v,platform='test',device_id='dev',**attrs):
        super().state(e,v,**attrs);self.states[e].entity_id=e
        self.registry.entities[e]=types.SimpleNamespace(entity_id=e,device_id=device_id,platform=platform)
    async def async_call(self,domain,service,data,blocking=True):
        self.service_calls.append((domain,service,dict(data)))
        if self.offline:raise OSError("offline")
        if (domain,service) in self.ignore_services:return
        if domain=="huawei_solar":
            self.physical.update(mode="charge",watts=int(data["power"])) if service=="forcible_charge" else self.physical.update(mode="normal",watts=0)
            return
        if domain=="sonnenbatterie":
            if service=="set_operating_mode":self.physical["mode"]=data["mode"]
            else:self.physical["watts"]=int(data["power"])
            return
        if domain=="button":
            control=next(v.state for k,v in self.states.items() if k.endswith("_remotecontrol_power_control"))
            watts=next(v.state for k,v in self.states.items() if k.endswith("_remotecontrol_active_power"))
            self.physical.update(mode=control,watts=float(watts))
            return
        eid=data["entity_id"]
        if self.ignore or eid in self.ignore_ids:return
        if service=="select_option":
            st=self.states[eid];option=data["option"]
            if st.attributes.get("options") and option not in st.attributes["options"]:raise ValueError("invalid option")
            if eid.endswith("_force_charge"):
                st.state="Idle" if option=="Cancel" else "Running"
                return
        await super().async_call(domain,service,data,blocking=blocking)
# Nominal fixtures (role, starting value, allowable range/options). Distinct physical device registry metadata.
FIX={
"huawei_solar":{"discharge_power":(5000,0,8000)},
"sungrow":{"ems":("self_consumption","self_consumption","forced"),"cmd":("stop","stop","charge","discharge"),"power":(2000,0,8000)},
"solaredge":{"control":("Maximize Self Consumption","Maximize Self Consumption","Remote Control"),
"command":("Charge from Solar Power","Charge from Solar Power and Grid","Charge from Solar Power","Solar Power Only (Off)"),
"default":("Maximize Self Consumption","Maximize Self Consumption"),"ac_policy":("Never","Never","Always Allowed"),"charge_limit":(5000,0,8000),"timeout":(7200,0,10000)},
"goodwe":{"mode":("general","general","eco_charge"),"dod":(90,0,100)},
"solax":{"control":("Disabled","Disabled","Enabled Battery Control","Enabled No Discharge","Enabled Feedin Priority"),"power":(0,-8000,8000),"autorepeat":(1800,0,3600),"trigger":("unknown",)},
"deye_solarman":{"tou":("Week","Disabled","Week")},
"victron":{"mode":("SELF_CONSUMPTION","SELF_CONSUMPTION","KEEP_CHARGED"),"discharge":(5000,-1,10000)},
"enphase":{"reserve":(10,0,100),"grid":("off",)},
"tesla_powerwall":{"reserve":(10,0,100),"grid":("off",),"mode":("self_consumption","self_consumption","autonomous")},
"sonnen":{},
"givenergy":{"force":("Idle","Idle","Running","60","Cancel"),"pause":("Disabled","Disabled","PauseDischarge"),"rate":(5000,0,8000)}
}
def add_role(ha,d,role,vals,prefix="site",device_id="dev",platform=None):
    domain,endings=(d.REQUIRED.get(role) or d.OPTIONAL[role]); eid=f"{domain}.{prefix}_{endings[0]}"
    v,*rest=vals
    attrs={"min":rest[0],"max":rest[1]} if domain=="number" else {"options":rest} if domain=="select" else {}
    ha.state(eid,v,platform=platform or (d.PLATFORMS or (d.integration,))[0],device_id=device_id,**attrs)
    return eid
def fixture(key):
    ha=HA();d=make_brand_driver(key,ha,"test",min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
    for role,vals in FIX[key].items():add_role(ha,d,role,vals)
    if key=="deye_solarman":
        for n in range(1,7):
            add_role(ha,d,f"time{n}",(f"{(n-1)*4:02}:00:00",))
            add_role(ha,d,f"soc{n}",(10,0,100))
            add_role(ha,d,f"power{n}",(8000,0,8000))
            add_role(ha,d,f"charging{n}",("Disabled","Disabled","Grid"))
    if key=="sonnen":
        ha.devices.devices["dev"]=types.SimpleNamespace(id="dev",identifiers={("sonnenbatterie","serial")})
    return ha,d
def state(ha,d,role):return ha.states[d.ent(role)].state
def charging(ha,d,key):
    if key=="huawei_solar":return ha.physical["mode"]=="charge"
    if key=="sungrow":return state(ha,d,"ems")=="forced" and state(ha,d,"cmd")=="charge"
    if key=="solaredge":return state(ha,d,"control")=="Remote Control" and state(ha,d,"command")=="Charge from Solar Power and Grid"
    if key=="goodwe":return state(ha,d,"mode")=="eco_charge"
    if key=="solax":return ha.physical["mode"]=="Enabled Battery Control"
    if key=="deye_solarman":return state(ha,d,f"charging{d._active()}")=="Grid"
    if key=="victron":return state(ha,d,"mode")=="KEEP_CHARGED"
    if key in ("enphase","tesla_powerwall"):return state(ha,d,"grid")=="on" and float(state(ha,d,"reserve"))==100
    if key=="sonnen":return ha.physical["mode"]=="manual" and ha.physical["watts"]>0
    if key=="givenergy":return state(ha,d,"force")=="Running"
def watts(ha,d,key):
    role={"sungrow":"power","solaredge":"charge_limit","deye_solarman":f"power{d._active()}" if key=="deye_solarman" else "", "givenergy":"rate"}.get(key)
    return float(state(ha,d,role)) if role else float(ha.physical["watts"])
def register_nominal(key):
    @check(f"{key}: charge / deduplicate / hold / normal / release","Nominal")
    async def _():
        ha,d=fixture(key);h.setclock(h.T)
        expect(not d.missing(),f"missing {d.missing()}")
        await d.grid_charge(4);expect(charging(ha,d,key),"charge command not reflected")
        if d.power_control:expect(watts(ha,d,key)<=4000,f"power={watts(ha,d,key)} W")
        n=len(ha.service_calls);await d.grid_charge(4)
        expect(len(ha.service_calls)==n,f"duplicate writes {len(ha.service_calls)-n}")
        h.setclock(h.at(1));await d.hold(50)
        expect(not charging(ha,d,key),"hold left charge active")
        h.setclock(h.at(2));await d.grid_charge(4)
        await d.release()
        expect(not charging(ha,d,key),"release left charge active")
        return f"nominal command/state sequence OK; total calls={len(ha.service_calls)}"
for name in BRANDS:register_nominal(name)
def register_no_power(key):
    @check(f"{key}: insufficient fuse/peak margin blocks full-power mode; sufficient cap permits it","Safety")
    async def _():
        ha,d=fixture(key);_,c=h.controller(d)
        c.fuse_cap_kw=3;c.peak_cap_kw=6
        await h.tick(c,p=h.plan(kw=2))
        expect(not charging(ha,d,key),"charged beyond fuse margin")
        c.fuse_cap_kw=9;c.peak_cap_kw=4;c.peak_limit_kw=5
        await h.tick(c,h.at(1),h.plan(h.at(1),kw=2))
        expect(not charging(ha,d,key),"charged beyond peak margin")
        c.peak_cap_kw=9
        r=await h.tick(c,h.at(2),h.plan(h.at(2),kw=2))
        expect(charging(ha,d,key) and r.action=="grid_charge","full charge not activated when capacity sufficient")
        c.fuse_cap_kw=2
        await h.tick(c,h.at(3),h.plan(h.at(3),kw=2),soc=8)
        expect(not charging(ha,d,key),"rescue exceeded fuse margin")
        return "fuse and peak caps block full-power start; rescue cap also enforced"
for name in ("goodwe","victron","enphase","tesla_powerwall"):register_no_power(name)
@check("FoxESS Cloud controller stops full-power charging when cap insufficient, including rescue","Safety")
async def _():
    remote,d=h.cloud_driver();_,c=h.controller(d);c.fuse_cap_kw=3
    await h.tick(c,p=h.plan(kw=2));expect(remote.window==h.cloud.OFF,"grid charging enabled")
    c.fuse_cap_kw=9;t=h.at(1);await h.tick(c,t,h.plan(t,kw=2));expect(remote.window!=h.cloud.OFF,"did not charge")
    c.fuse_cap_kw=2;t=h.at(2);await h.tick(c,t,h.plan(t,kw=2),soc=8)
    expect(remote.window==h.cloud.OFF,"rescue enabled excess")
    return "full-power charge blocked below cap; rescue stopped"
def register_fast_cut(key):
    @check(f"{key}: 4 to 1.5 kW safety cut within 5 seconds","Safety")
    async def _():
        ha,d=fixture(key);h.setclock(h.T);await d.grid_charge(4)
        h.setclock(h.T+h.timedelta(seconds=5));await d.grid_charge(1.5)
        return expect(watts(ha,d,key)<=1500,f"register or command={watts(ha,d,key)} W")
for name in BRANDS:
    if name not in ("goodwe","victron","enphase","tesla_powerwall"):register_fast_cut(name)
@check("Huawei: reduction <100 W still respects safety limit","Safety")
async def _():
    ha,d=fixture("huawei_solar");h.setclock(h.T);await d.grid_charge(4)
    h.setclock(h.T+h.timedelta(seconds=5));await d.grid_charge(3.95)
    return expect(watts(ha,d,"huawei_solar")<=3950,f"requested 3950; command {watts(ha,d,'huawei_solar')} W")
@check("GoodWe discovery must only bind entities from the selected integration","Discovery")
async def _():
    ha,d=fixture("goodwe")
    wrong=add_role(ha,d,"mode",("general","general","eco_charge"),prefix="aaa_other",platform="unrelated",device_id="other")
    h.setclock(h.T);await d.grid_charge(4)
    return expect(ha.states[wrong].state=="general",f"unrelated entity written: {wrong}={ha.states[wrong].state}")
@check("Sungrow discovery must not combine controls from different inverter devices","Discovery")
async def _():
    ha,d=fixture("sungrow")
    wrong=add_role(ha,d,"power",(7000,0,8000),prefix="aaa_other",device_id="dev2")
    h.setclock(h.T);await d.grid_charge(4)
    ids=[d.ent(x) for x in d.REQUIRED];devices={ha.registry.entities[i].device_id for i in ids}
    return expect(len(devices)==1,f"resolved roles={ids}, devices={sorted(devices)}")
@check("Discovery must not reject a valid target only because unrelated same-suffix entity is unavailable","Discovery")
async def _():
    ha,d=fixture("goodwe");add_role(ha,d,"mode",("unavailable","general","eco_charge"),prefix="aaa_other",platform="unrelated")
    return expect(not d.missing(),f"missing={d.missing()}; valid GoodWe entity present")
@check("Deye preflight rejects incomplete active program","Discovery")
async def _():
    ha,d=fixture("deye_solarman");h.setclock(h.T)
    del ha.states[d.ent("charging4")]
    # Local time 13:00, active program 4.
    return expect(bool(d.missing()),f"active={d._active()}, missing={d.missing()}")
@check("Deye without active power entity must not be classified as adjustable power","Safety")
async def _():
    ha,d=fixture("deye_solarman");h.setclock(h.T)
    del ha.states[d.ent(f"power{d._active()}")]
    return expect(bool(d.missing()) or not d.power_control,f"missing={d.missing()}, power_control={d.power_control}")
@check("Deye release at program boundary must not leave recurring earlier grid-charge program enabled","Recovery")
async def _():
    ha,d=fixture("deye_solarman");h.setclock(h.T);await d.grid_charge(4);old=d._active()
    h.setclock(h.at(240));await d.release()
    return expect(state(ha,d,f"charging{old}")=="Disabled",f"active={d._active()}, previous program {old} charging={state(ha,d,f'charging{old}')}, SOC={state(ha,d,f'soc{old}')}")
@check("Victron restart after hold restores prior discharge power","Recovery")
async def _():
    ha,d=fixture("victron");h.setclock(h.T);await d.hold(50)
    d2=make_brand_driver("victron",ha,"test",min_soc_pct=10,max_soc_pct=90,max_power_kw=8)
    d2._store.data=d._store.data
    await d2.release()
    return expect(float(state(ha,d2,"discharge"))==5000,f"after restart/release discharge={state(ha,d2,'discharge')} W")
@check("Victron unlimited discharge setting (-1) is restored after hold","Recovery")
async def _():
    ha,d=fixture("victron");ha.states[d.ent("discharge")].state="-1";h.setclock(h.T);await d.hold(50);held=float(state(ha,d,"discharge"));await d.release()
    return expect(held==0 and float(state(ha,d,"discharge"))==-1,f"hold={held} W; release={state(ha,d,'discharge')} W")
@check("Tesla release restores permission to charge from grid when it started off","Recovery")
async def _():
    ha,d=fixture("tesla_powerwall");h.setclock(h.T);await d.grid_charge(4);await d.release()
    return expect(state(ha,d,"grid")=="off",f"grid-charging permission={state(ha,d,'grid')}; reserve={state(ha,d,'reserve')}")
@check("Huawei cold-start normal mode stops a pre-existing forced charge","Recovery")
async def _():
    ha,d=fixture("huawei_solar");ha.physical.update(mode="charge",watts=4000);h.setclock(h.T)
    _,c=h.controller(d);await h.tick(c,p=h.plan(mode="self_use"))
    return expect(ha.physical["mode"]=="normal",f"report={c.report.action}; pre-existing timed command={ha.physical}")
@check("SolaX ignored trigger detectable even when local configuration looks correct","Verification")
async def _():
    ha,d=fixture("solax");ha.ignore_services.add(("button","press"));_,c=h.controller(d)
    await h.tick(c);r=await h.tick(c,h.at(1))
    return expect(r.action=="fel" or ha.physical["mode"]=="Enabled Battery Control",f"report={r.action}; remote={ha.physical}, local control={state(ha,d,'control')}")
@check("Huawei preflight must detect missing entity device association","Discovery")
async def _():
    ha,d=fixture("huawei_solar");ha.registry.entities[d.ent("discharge_power")].device_id=None
    return expect(bool(d.missing()),f"missing={d.missing()}")
@check("No power-control mode cannot execute a partial optimizer plan exactly","Planning")
async def _():
    ha,d=fixture("goodwe");_,c=h.controller(d)
    r=await h.tick(c,p=h.plan(kw=2))
    return expect(not charging(ha,d,"goodwe") or "2.0 kW" in r.reason,f"planned 2 kW, full-power mode={charging(ha,d,'goodwe')}, report={r.reason}")
@check("Adjustable power driver must not clamp a safety-limited charge up to its register minimum","Safety")
async def _():
    ha,d=fixture("sungrow");ha.states[d.ent("power")].attributes["min"]=2000
    _,c=h.controller(d);c.fuse_cap_kw=1.5
    r=await h.tick(c)
    return expect(not charging(ha,d,"sungrow") or watts(ha,d,"sungrow")<=1500,f"cap=1.5 kW; register={watts(ha,d,'sungrow')} W; report={r.action}")
@check("GoodWe full-power charging blocked by fuse cap retains EV battery freeze","Safety")
async def _():
    ha,d=fixture("goodwe");_,c=h.controller(d);c.fuse_cap_kw=4
    for i in range(3):await h.tick(c,h.at(i),h.plan(h.at(i)),ev=11)
    return expect(not c.ev.active or float(state(ha,d,"dod"))<=50,f"ev.active={c.ev.active}; DoD={state(ha,d,'dod')}%; expected hold at SOC=50%; report={c.report.action}")
@check("Mode options rejected at setup instead of first live write","Discovery")
async def _():
    ha,d=fixture("sungrow");ha.states[d.ent("ems")].attributes["options"]=["self_consumption"]
    return expect(bool(d.missing()),f"missing={d.missing()}; forced option unavailable")
async def randomized():
    """Random controller requests for four new full-power-only drivers.
    Fresh fixture per case to isolate limit policy, no claim of actual delivered kW.
    """
    rng=random.Random(3402026);count=Counter();examples={}
    for key in ("goodwe","victron","enphase","tesla_powerwall"):
        for i in range(1000):
            ha,d=fixture(key);_,c=h.controller(d)
            cap=rng.uniform(0,12);peak=rng.uniform(0,12);soc=rng.uniform(0,100)
            c.fuse_cap_kw=cap;c.peak_cap_kw=peak;c.peak_limit_kw=5
            r=await h.tick(c,p=h.plan(kw=rng.uniform(1,8)),soc=soc)
            count["cases"]+=1
            if charging(ha,d,key) and cap<8:
                count["full-power charge with insufficient fuse cap"]+=1
                examples.setdefault("fuse",(key,cap,peak,soc,r.reason))
            if charging(ha,d,key) and peak<8 and soc>9:
                count["full-power charge with insufficient peak cap (non-rescue)"]+=1
                examples.setdefault("peak",(key,cap,peak,soc,r.reason))
    cuts=Counter();cut_examples={}
    for key in BRANDS:
        if key in ("goodwe","victron","enphase","tesla_powerwall"):continue
        for i in range(1000):
            ha,d=fixture(key);h.setclock(h.T)
            initial=rng.uniform(2,8)
            await d.grid_charge(initial)
            before=watts(ha,d,key)
            # Include both major cuts and sub-100 W cuts at randomized offsets.
            target=max(1., before/1000-rng.uniform(.001,.099)) if i%2 else rng.uniform(1.,max(1.001,before/1000))
            h.setclock(h.T+h.timedelta(seconds=rng.uniform(1,59)))
            await d.grid_charge(target)
            actual=watts(ha,d,key);cuts["cases"]+=1
            if actual>target*1000+1e-6:
                cuts[key+" overshoot"]+=1
                cut_examples.setdefault(key,dict(before_w=before,target_w=round(target*1000,3),after_w=actual))
    return {"full_power": {"counts":dict(count),"examples":examples},"adjustable_cuts":{"counts":dict(cuts),"examples":cut_examples}}
async def main():
    out=[]
    for n,c,f in cases:
        try:d=await asyncio.wait_for(f(),5);st="PASS"
        except AssertionError as e:d=str(e);st="FAIL"
        except Exception as e:d=f"{type(e).__name__}: {e}";st="ERROR"
        out.append(dict(name=n,category=c,status=st,detail=d))
        print(f"{st:5} [{c}] {n}: {d}",flush=True)
    rand=await randomized();print(rand)
    rep={"version":h.manifest["version"],"scope":__doc__,"counts":dict(Counter(r["status"] for r in out)),"cases":out,"randomized":rand}
    if h.args.json:h.args.json.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+"\n")
    return int(any(r["status"]!="PASS" for r in out))
if __name__=="__main__":raise SystemExit(asyncio.run(main()))
