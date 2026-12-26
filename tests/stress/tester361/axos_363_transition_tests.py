#!/usr/bin/env python3
"""AXOS 3.6.3 edge tests: phase-aware restart, stale-plan restart, and power reservation with unconfirmed transport. Actual coordinator methods and driver objects with simulated HA, no live hardware. Setpoint-based phase calculations assume balanced three-phase inverter, 230 V ideal AC and no losses."""
import asyncio,json,math,types
from collections import Counter
import axos_361_lifecycle_tests as old
h=old.h;f=old.f;expect=old.expect;cases=[]
def check(name,category):
 def reg(fn):cases.append((name,category,fn));return fn
 return reg
@check('Single-phase recovery on a three-phase grid must require 6 A on the busiest phase','Phase recovery')
async def _():
 ha,co,c,ch=old.fixture(phases=1,room=1.)
 await old.tick(ha,co,0);expect(ha.states['switch.ev'].state=='off','setup did not pause')
 co.fuse_guard.room_kw=2.3 # 3.33 A per phase; less than the 6 A minimum, despite 2.3 kW equivalent
 ha.service_calls.clear()
 for i in range(1,8):final=await old.tick(ha,co,i)
 return expect(not any(s=='turn_on' for _,s,_ in ha.service_calls),f'equivalent headroom=2.3 kW = 3.33 A on busiest phase; final={final}; commands={ha.service_calls}')
@check('Reboot plus stale plan must preserve active unsafe fuse pause','EV transition')
async def _():
 ha,co,c,ch=old.fixture(real_fuse=True);ha.states['sensor.load_kw'].state='12.11';await old.tick(ha,co,0)
 expect(ch.we_turned_off and ha.states['switch.ev'].state=='off','setup pause failed')
 restarted=old.EvChargerControl(ha,'switch.ev',ch._store);await restarted.async_load()
 co.ev_charger=restarted;co.ev_current=None;co._ev_fuse_pause=None;co._ev_fuse_calm=None;co._ev_current_req=None;co._last_ev_tick=None;co.fuse_guard=old.FuseGuard()
 ha.service_calls.clear();final=await old.tick(ha,co,1,age=25)
 return expect(not any(s=='turn_on' for _,s,_ in ha.service_calls),f'known fresh room={co.fuse_guard.room_kw:.2f} kW; stale plan; final={final}; commands={ha.service_calls}')
@check('Resume after economic pause requires confirmed low current before switch turns on','EV transition')
async def _():
 ha,co,c,ch=old.fixture(room=5.)
 await ch.apply(h.T,False,'economic pause');expect(ha.states['switch.ev'].state=='off','setup pause failed')
 # Current write returns success without changing device state.
 ha.ignore_ids.add('number.ev_amps');ha.service_calls.clear();final=await old.tick(ha,co,1)
 return expect(final[0]=='off' or final[1]<=7,f'room=5 kW; ignored current command; final={final}; commands={ha.service_calls}')
@check('Ignored economic OFF still reserves EV per-phase current before charging battery','Joint coordination')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 ha.ignore_ids.add('switch.ev');final=await old.tick(ha,co,0,wants=False,battery_mode='grid_charge',battery_kw=8)
 ev_a=final[1] if final[0]=='on' else 0;phase_a=5+ev_a+d.kw/.69
 return expect(phase_a<=19+.02,f'ignored OFF; switch={final[0]}; EV={ev_a:.2f} A, battery={d.kw:.2f} kW; busiest phase={phase_a:.2f} A vs 19 A budget; req={co._ev_current_req}; calls={ha.service_calls}')
@check('Unavailable switch with ongoing measured charging is not confirmation of OFF','Joint coordination')
async def _():
 ha,co,c,ch=old.fixture(room=.5);await c.update(6,'existing limit');ha.states['switch.ev'].state='unavailable';ha.service_calls.clear()
 final=await old.tick(ha,co,1,wants=False,ev=4.14)
 return expect(final[1]<=6,f'switch unavailable but EV meter=4.14 kW; room=0.5 kW; final={final}; commands={ha.service_calls}')
@check('Known ignored current reduction does not free fictitious headroom for the battery','Joint coordination')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 # 16 A is the prior actual setting; user requests 6 A maximum. EV load is still zero at sample time.
 co.conf['ev_max_amps']=6;c.max_a=6.;ha.ignore_ids.add('number.ev_amps')
 final=await old.tick(ha,co,0,battery_mode='grid_charge',battery_kw=8)
 ev_a=final[1] if final[0]=='on' else 0;phase_a=5+ev_a+d.kw/.69
 # Device alone can exceed the margin, so require control to stop EV or at least not add battery charging.
 return expect(final[0]=='off' or d.kw==0 or phase_a<=19+.02,f'actual EV setting={ev_a} A; cached sent={c.sent}; battery={d.kw:.2f} kW; phase request={phase_a:.2f} A; budget=19 A; commands={ha.service_calls}')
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
