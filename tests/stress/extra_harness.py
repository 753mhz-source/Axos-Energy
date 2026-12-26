#!/usr/bin/env python3
"""Additional AXOS 3.2.2 offline tests. Usage: python axos_322_extra_tests.py path/to/axos_energy [--json results.json]
Requires axos_stress_test.py in the same folder (test doubles and helpers only).
Coordinator methods are executed directly from their source AST to avoid HA dependencies;
this is not an end-to-end Home Assistant test.
"""
import ast, asyncio, copy, importlib.util, json, math, sys, types
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
spec=importlib.util.spec_from_file_location('stress',Path(__file__).with_name('stress_harness.py'))
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
from axos_energy.core.peak import PeakRules, PeakTracker, PeakGuard, plan_input
from axos_energy.controller import current_decision
T=h.T
cases=[]
def check(name,category,severity="normal"):
    def register(f):
        cases.append((name,category,severity,f));return f
    return register
def expect(ok,detail):
    if not ok:raise AssertionError(detail)
    return detail
def actual_method(name,globals_dict=None):
    a=ast.parse((h.package/"coordinator.py").read_text())
    node=next(n for n in ast.walk(a) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name)
    ns=dict(globals_dict or {})
    tree=ast.Module(body=[node],type_ignores=[]);ast.fix_missing_locations(tree)
    exec(compile(tree,str(h.package/"coordinator.py"),"exec",flags=__import__('__future__').annotations.compiler_flag),ns)
    return ns[name]

@check("Malformed plan is rejected without forced charge (corrected criterion)","Control")
async def _():
    d,c=h.controller();await h.tick(c)
    r=await h.tick(c,h.at(1),{"generated_at":T.isoformat(),"optimizer":[]})
    return expect(d.mode!="charge" and r.action in ("normal","fel"),f"mode={d.mode}; report={r.action}")

@check("Manual OFF must keep pending release in coordinator","Control","critical")
async def _():
    d,c=h.controller();await h.tick(c);d.fail=True
    coord=types.SimpleNamespace(controller=c,_release_retry=None,_gave_up_alerted=False,async_update_listeners=lambda:None)
    await actual_method("async_set_control")(coord,False)
    return expect(coord._release_retry is c or coord.controller is c,f"on/off handler discarded controller={coord.controller is None}, retry={coord._release_retry}, pending={c.release_pending}, actual={d.mode}")

@check("Pending explicit release can recover on next scheduled tick","Control","critical")
async def _():
    d,c=h.controller();await h.tick(c);d.fail=True
    await c.release();d.fail=False;await h.tick(c,h.at(6),soc=None)
    return expect(not c.release_pending and d.mode!="charge",f"pending={c.release_pending}, mode={d.mode}, report={c.report.action}")

@check("Failed stop then missing SOC must retry stop","Control","critical")
async def _():
    d,c=h.controller();await h.tick(c);d.fail=True
    await h.tick(c,h.at(1),h.plan(h.at(1),mode="hold"));d.fail=False
    for i in range(2,7):await h.tick(c,h.at(i),soc=None)
    return expect(d.mode!="charge",f"after one failed hold and 5 missing SOC samples: actual={d.mode}; report={c.report.action}; internal charging={c._charging}")

@check("Unknown SOC on restart must not leave pre-existing forced charge indefinitely","Control","critical")
async def _():
    d,c=h.controller();d.mode="charge";d.kw=7
    for i in range(5):await h.tick(c,h.at(i),soc=None)
    return expect(d.mode!="charge",f"restart unknown SOC for 5 ticks, existing mode={d.mode}, {d.kw} kW")

@check("Missing fuse input for 61 min remains conservative","Control","high")
async def _():
    f=h.FuseGuard();f.update(T,house_kw=12)
    cap=f.update(h.at(61),house_kw=None)
    return expect(cap is not None and cap<=1.11,f"after 61 min cap={cap}")

@check("Partial phases without total load must not assume other phases are safe","Control","limitation")
async def _():
    f=h.FuseGuard();cap=f.update(T,house_kw=None,phase_amps=[2])
    return expect(cap is not None and cap<=1.11,f"only 1 of 3 phases visible; cap={cap} kW")

@check("Manual EV OFF with unavailable switch schedules retry","EV","high")
async def _():
    ha=h.HA();ha.state("switch.ev","on");s=h.Store()
    e=h.ev_charge.EvChargerControl(ha,"switch.ev",s);await e.apply(T,False);ha.state("switch.ev","unavailable")
    coord=types.SimpleNamespace(ev_charger=e,async_update_listeners=lambda:None)
    await actual_method("async_set_ev_control")(coord,False)
    return expect(coord.ev_charger is e or not e.we_turned_off,f"charger reference discarded={coord.ev_charger is None}, pause still persisted={e.we_turned_off}; no retry in OFF branch")

@check("Peak limits charging before fuse margin","Peak")
async def _():
    d,c=h.controller();c.fuse_cap_kw=5;c.peak_cap_kw=2;c.peak_limit_kw=4
    r=await h.tick(c)
    return expect(d.kw==2 and r.peak_limited,f"charge={d.kw}, peak_limited={r.peak_limited}")

@check("Fuse limit takes priority over peak target","Peak")
async def _():
    d,c=h.controller();c.fuse_cap_kw=1.5;c.peak_cap_kw=4;c.peak_limit_kw=6
    r=await h.tick(c)
    return expect(d.kw==1.5 and r.fuse_limited,f"charge={d.kw}, fuse_limited={r.fuse_limited}")

@check("Peak already exceeded stops forced charging","Peak")
async def _():
    d,c=h.controller();c.peak_cap_kw=0;c.peak_limit_kw=4
    await h.tick(c)
    return expect(d.mode!="charge",d.mode)

@check("Peak guard lower than threshold preserves EV protection","Peak")
async def _():
    d,c=h.controller()
    for i in range(2):await h.tick(c,h.at(i),h.plan(h.at(i),mode="self_use"),ev=11)
    c.peak_cap_kw=.2;c.peak_limit_kw=4
    await h.tick(c,h.at(2),ev=11)
    return expect(d.mode=="hold",d.mode)

@check("Rescue SOC overrides economic peak target","Peak")
async def _():
    d,c=h.controller();c.peak_cap_kw=0;c.peak_limit_kw=3;c.fuse_cap_kw=2
    r=await h.tick(c,soc=8)
    return expect(r.rescue and d.kw==2,f"rescue={r.rescue}, {d.kw} kW, still fuse-limited")

def rules(**kw):return PeakRules(enabled=True,price_high_kw=100,price_low_kw=50,**kw)

@check("Hourly constant 4 kW measured and stored","Peak")
async def _():
    r=rules();p=PeakTracker(r)
    for i in range(61):p.record(T+timedelta(minutes=i),4)
    return expect(abs(p.peaks[0]["kw"]-4)<.001,f"peaks={p.peaks}")

@check("One peak per day and top 3 tracked","Peak")
async def _():
    p=PeakTracker(rules());p._add(T,4);p._add(T+timedelta(hours=1),8);p._add(T+timedelta(days=1),3);p._add(T+timedelta(days=2),5);p._add(T+timedelta(days=3),2)
    return expect([x["kw"] for x in p.top()]==[8,5,3] and abs(p.fee_so_far(1)-533.33)<.01,f"top={p.top()}, fee={p.fee_so_far(1)}")

@check("Night weighting halves peak","Peak")
async def _():
    p=PeakTracker(rules(night_factor=.5));t=T.replace(hour=23)
    for i in range(61):p.record(t+timedelta(minutes=i),6)
    return expect(p.peaks[0]["kw"]==3,f"peaks={p.peaks}")

@check("Top tracker storage round trip","Peak")
async def _():
    p=PeakTracker(rules());p._add(T,7);p._add(T+timedelta(days=1),4);q=PeakTracker(p.rules);q.load(copy.deepcopy(p.to_dict()))
    return expect(q.top()==p.top(),f"tops={q.top()}")

@check("PeakGuard accurately deducts already imported energy","Peak")
async def _():
    r=rules(target_kw=4);p=PeakTracker(r);now=T+timedelta(minutes=30)
    p.period=T.isoformat();p.energy_kwh=1.5;p.covered_h=.5
    g=PeakGuard();cap=g.update(now,r,p,house_import_kw=2)
    return expect(abs(cap-2.6)<.01,f"cap={cap}, 4 kW target less .2 margin")

@check("Month rollover must not assign prior-minute energy to new month","Peak","high")
async def _():
    p=PeakTracker(rules());last=datetime(2026,1,31,23,59,tzinfo=timezone.utc)
    p.record(last,10);p.record(last+timedelta(minutes=1),0)
    return expect(abs(p.energy_kwh)<1e-8,f"at exactly new month start, already counted {p.energy_kwh:.5f} kWh")

@check("Partly observed hour should be marked estimated or excluded","Peak","limitation")
async def _():
    p=PeakTracker(rules());t=T
    for i in range(16):p.record(t+timedelta(minutes=i),8)
    # Force missing observations until period ends.
    for i in range(16,60):p.record(t+timedelta(minutes=i),None)
    p.record(t+timedelta(minutes=60),0)
    return expect(not p.peaks or "coverage" in p.peaks[0],f"15 min at 8 kW; claimed hourly peak with no coverage marker: {p.peaks}")

@check("Economic peak guard releases cap on missing import sensor (documented behavior)","Peak","limitation")
async def _():
    p=PeakTracker(rules(target_kw=4));p.period=T.isoformat();p.energy_kwh=0
    g=PeakGuard();a=g.update(h.at(1),p.rules,p,house_import_kw=3)
    b=g.update(h.at(2),p.rules,p,house_import_kw=None)
    return expect(b is not None,f"cap before={a}, after missing grid sensor={b}")

@check("Hourly peak key remains consistent across OS and configured timezone","Peak","high")
async def _():
    p=PeakTracker(rules(target_kw=4));zone=ZoneInfo("Europe/Stockholm")
    starts=[T+timedelta(minutes=15*i) for i in range(4)]
    inp=plan_input(p.rules,p,starts,T,zone);k=p.rules.period_start(T).isoformat()
    return expect(k in inp["periods"],f"runtime key={k}; planning key={inp['periods'][0]} (if OS is UTC vs configured Stockholm)")

@check("Plan input includes already elapsed part of current quarter (double count check)","Peak","high")
async def _():
    r=rules(target_kw=4);p=PeakTracker(r);now=T+timedelta(minutes=7);p.period=T.isoformat();p.energy_kwh=3*7/60;p.covered_h=7/60
    starts=[T+timedelta(minutes=15*i) for i in range(4)]
    d=plan_input(r,p,starts,now);first=d["periods"][0]
    # The optimizer uses grid_import * 0.25 per slot, plus energy_so_far.
    math_kw=(d["energy_so_far"].get(first,0)+len(starts)*3*.25)/r.period_h
    return expect(abs(math_kw-3)<1e-8,f"constant actual 3 kW, already 7 minutes; model represents period as {math_kw:.2f} kW")

@check("Current decision across fall DST repeated hour uses actual instant","Control","high")
async def _():
    z=ZoneInfo("Europe/Stockholm");a=datetime(2026,10,25,2,0,tzinfo=z,fold=0);b=datetime(2026,10,25,2,0,tzinfo=z,fold=1)
    p={"optimizer":{"plan":[{"start":a.isoformat(),"tag":"first"},{"start":b.isoformat(),"tag":"second"}]}}
    d=current_decision(p,b+timedelta(minutes=0))
    # Explicit fold=1 because datetime arithmetic resets fold.
    d=current_decision(p,b)
    return expect(d is not None and d["tag"]=="second",f"second 02:00: {d}")

@check("Feed-in floor cannot be below measured SOC when above configured max","Control","high")
async def _():
    ha,d=h.modbus();_,c=h.controller(d)
    await h.tick(c,p=h.plan(mode="feed_in"),soc=95)
    level=float(ha.states[h.E.min_soc_on_grid].state)
    return expect(ha.states[h.E.work_mode].state!="Feed-in First" or level>=95,f"SOC=95%, floor={level}%, mode={ha.states[h.E.work_mode].state}; actual export is not simulated")

@check("Sub-1% Feed-in floor increase must not be suppressed","Control","high")
async def _():
    ha,d=h.modbus();_,c=h.controller(d)
    ha.states[h.E.min_soc_on_grid].state="50"
    await h.tick(c,p=h.plan(mode="feed_in"),soc=50.6)
    level=float(ha.states[h.E.min_soc_on_grid].state)
    return expect(ha.states[h.E.work_mode].state!="Feed-in First" or level>=50.6,f"SOC=50.6%, floor={level}%, mode={ha.states[h.E.work_mode].state}; actual export is not simulated")

@check("Sub-0.1 kW fuse reduction must not be suppressed","Control","limitation")
async def _():
    ha,d=h.modbus();_,c=h.controller(d)
    await h.tick(c,p=h.plan(kw=5))
    c.fuse_cap_kw=4.95
    await h.tick(c,T+timedelta(seconds=5),h.plan(kw=5))
    actual=float(ha.states[h.E.force_charge_power].state)
    return expect(actual<=4.951,f"cap=4.95, register={actual}; normal 0.1 kW deadband")

async def classify_year():
    # Same 365-day replay with extra event labels; does not change scenario generation.
    import inspect
    source=inspect.getsource(h.longrun)
    source=source.replace('async def longrun(', 'async def labelled_longrun(')
    source=source.replace('counts[k]+=1;examples.setdefault(k,','counts[k]+=1;counts[k+(" (offline)" if h.offline else " (online)")]+=1;counts[k+" / report:"+str(r.action)]+=1;examples.setdefault(k,')
    source=source.replace('if power>0 and sensor_missing:occ.append("forced charge with sensor missing")','if power>0 and sensor_missing:occ.append("forced charge with sensor missing");counts["sensor missing / consecutive:"+str(c._soc_missing)]+=1')
    exec(source,h.__dict__)
    await h.labelled_longrun(365,"extra_year")
    return h.aggregate["extra_year"]

async def main():
    out=[]
    for n,c,s,f in cases:
        try:d=await asyncio.wait_for(f(),timeout=3);st="PASS"
        except AssertionError as e:d=str(e);st="FAIL"
        except Exception as e:d=f"{type(e).__name__}: {e}";st="ERROR"
        out.append(dict(name=n,category=c,severity=s,status=st,detail=d))
        print(f"{st:5} [{c}] {n}: {d}",flush=True)
    annual={}  # årskörningen görs av stress_harness
    rep={"annual_fault_labels":annual,"version":h.manifest["version"],"scope":"supplementary offline checks; mocked transport; no real FoxESS or Home Assistant, isolated original coordinator method branches","counts":dict(Counter(r["status"] for r in out)),"cases":out}
    print(rep["counts"]);print(json.dumps(annual,indent=2))
    if h.args.json:h.args.json.write_text(json.dumps(rep,indent=2,ensure_ascii=False)+"\n")
    return int(any(r["status"]!="PASS" for r in out))
if __name__=="__main__":sys.exit(asyncio.run(main()))
