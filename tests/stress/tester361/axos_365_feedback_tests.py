#!/usr/bin/env python3
"""AXOS 3.6.5: safety under stale plan and feedback-lag test. Real coordinator methods and driver objects, simulated HA. Optimistic state examples explicitly model a hypothetical integration reporting the requested state before the physical device applies it; not claims about any specific hardware. Ideal 230 V balanced three-phase battery setpoints; no losses."""
import asyncio,json,types
from collections import Counter
import axos_361_lifecycle_tests as old
h=old.h;f=old.f;expect=old.expect;cases=[]
def check(name,category):
 def reg(fn):cases.append((name,category,fn));return fn
 return reg
@check('Stale plan must not prevent a new fuse pause when the currently charging EV no longer fits at minimum current','Plan independence')
async def _():
 ha,co,c,ch=old.fixture(room=5.)
 # 6 A three-phase charging was permitted; household load now increases by 8 kW (room goes from 5 to -3).
 await c.update(6,'existing limit');co.fuse_guard.room_kw=-3.
 final=await old.tick(ha,co,1,age=25,ev=4.14)
 return expect(final[0]=='off',f'stale plan; current EV power=4.14 kW, room=-3 kW, allowed EV power=1.14 kW < minimum 4.14 kW; final={final}; commands={ha.service_calls}')
@check('A confirmed economic stop with zero measured EV power releases battery headroom','Positive coordination')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 final=await old.tick(ha,co,0,wants=False,battery_mode='grid_charge',battery_kw=8)
 return expect(final[0]=='off' and d.kw>0 and 5+d.kw/.69<=19+.02,f'confirmed switch off and measured EV=0; battery={d.kw:.2f} kW, phase={5+d.kw/.69:.2f} A; commands={ha.service_calls}')
@check('Economic resume recovers when delayed current feedback finally agrees','Positive recovery')
async def _():
 ha,co,c,ch=old.fixture(room=5.)
 await ch.apply(h.T,False,'economic pause');ha.ignore_ids.add('number.ev_amps');ha.service_calls.clear()
 first=await old.tick(ha,co,1);expect(first[0]=='off','resumed before feedback')
 ha.ignore_ids.clear();second=await old.tick(ha,co,2)
 return expect(second[0]=='on' and second[1]*.69<=5.+.01,f'ignored first reduction, then normal feedback; first={first}; second={second}; commands={ha.service_calls}')
@check('Optimistic current-state echo cannot be treated as independent proof that physical power was released','Feedback model')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 co.conf['ev_max_amps']=6;c.max_a=6.
 # The ordinary HA test double immediately echoes the setpoint. Model a real charger that has not applied it yet.
 physical_current=16.
 final=await old.tick(ha,co,0,battery_mode='grid_charge',battery_kw=8)
 first_kw=d.kw;phase=5+(physical_current if final[0]=='on' else 0)+first_kw/.69
 return expect(first_kw==0 or final[0]=='off' or phase<=19+.02,f'hypothetical immediate optimistic HA echo={final[1]} A; independently modeled physical setting={physical_current} A; first battery={first_kw:.2f} kW, phase request={phase:.2f} A')
@check('Optimistic switch OFF echo without EV power telemetry does not establish a physical stop','Feedback model')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 await c.update(6,'previous fuse limit');ha.states['sensor.ev_kw'].state='unavailable';ha.service_calls.clear()
 # Off command is echoed in HA, but a delayed physical stop has not happened yet. No independent EV measurement.
 t=h.T;h.setclock(t);co.data=h.plan(t,mode='grid_charge',kw=8);co.data['optimizer']['ev_status']='planerad';co.data['optimizer']['current_decision']['ev_kw']=0
 await co._control_tick()
 amps=float(ha.states['number.ev_amps'].state);physical_switch='on';phase=5+amps+d.kw/.69
 return expect(d.kw==0 or (phase<=19+.02),f'hypothetical OFF echo={ha.states["switch.ev"].state}, physically={physical_switch}; EV telemetry unavailable; current limit={amps} A; battery={d.kw:.2f} kW; possible phase request={phase:.2f} A; commands={ha.service_calls}')
async def main():
 out=[]
 for n,cat,fn in cases:
  try:d=await asyncio.wait_for(fn(),10);s='PASS'
  except AssertionError as e:d=str(e);s='FAIL'
  except Exception as e:d=f'{type(e).__name__}: {e}';s='ERROR'
  print(s,cat,n,d,flush=True);out.append(dict(name=n,category=cat,status=s,detail=d))
 j=dict(version=h.manifest['version'],scope=__doc__,counts=dict(Counter(x['status'] for x in out)),cases=out)
 if h.args.json:h.args.json.write_text(json.dumps(j,ensure_ascii=False,indent=2)+'\n')
 return int(any(x['status']!='PASS' for x in out))
if __name__=='__main__':raise SystemExit(asyncio.run(main()))
