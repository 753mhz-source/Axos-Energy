#!/usr/bin/env python3
"""AXOS 3.6.2: physical phase-budget and pause transition tests with simulated HA, actual coordinator methods and driver objects. No live hardware. A three-phase inverter is modelled as balanced, single-phase EV on the busiest phase. Ideal AC power setpoints, no conversion losses. Adversarial distributions, not field failure rates."""
import asyncio, json, random, math, types
from collections import Counter
import axos_361_lifecycle_tests as old
h=old.h;f=old.f;expect=old.expect;cases=[]
def check(name,category):
 def reg(fn):cases.append((name,category,fn));return fn
 return reg
async def phase_case(phases,base_a,plan_kw,max_a=16):
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=phases)
 co.conf['ev_max_amps']=max_a;c.max_a=float(max_a)
 ha.states['sensor.load_kw'].state=str(sum(base_a)*.23)
 co._phase_amps=lambda:list(base_a)
 state=await old.tick(ha,co,0,battery_mode='grid_charge',battery_kw=plan_kw)
 ev_a=state[1] if state[0]=='on' else 0.
 after=[v+d.kw/.69 for v in base_a]
 if phases==1:after[base_a.index(max(base_a))]+=ev_a
 else:after=[v+ev_a for v in after]
 return dict(phases=phases,configured_max_a=max_a,base_a=[round(x,3) for x in base_a],ev_a=ev_a,battery_kw=round(d.kw,4),max_phase_a=round(max(after),4),allowed_a=co.fuse_guard.main_fuse_a*co.fuse_guard.margin,phase_amps=[round(x,4) for x in after],battery_cap_kw=ctrl.fuse_cap_kw)
@check('Single-phase EV plus three-phase battery obey the busiest phase, not only total kW','Phase budget')
async def _():
 data=await phase_case(1,[5.,5.,5.],8.)
 return expect(data['max_phase_a']<=data['allowed_a']+.02,str(data))
@check('Three-phase EV and battery share margin on an unevenly loaded grid','Phase budget')
async def _():
 data=await phase_case(3,[5.,8.,12.],8.)
 return expect(data['max_phase_a']<=data['allowed_a']+.02,str(data))
@check('A long confirmed fuse pause never restores full current even with a stale plan','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture();await old.tick(ha,co,0)
 for i in range(1,61):
  st=await old.tick(ha,co,i,age=25)
  expect(st==('off',6.),f'minute={i}; state={st}')
 return f'60 consecutive paused rounds; transport writes={len(ha.service_calls)}; final={st}'
@check('Calm-period recovery must use the newest fuse measurement before switching on','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture(real_fuse=True)
 ha.states['sensor.load_kw'].state='12.11';await old.tick(ha,co,0)
 expect(ha.states['switch.ev'].state=='off','setup did not pause')
 ha.states['sensor.load_kw'].state='8.11'
 i=1
 while co._ev_fuse_calm is None and i<6:
  await old.tick(ha,co,i);i+=1
 expect(co._ev_fuse_calm is not None,'calm period never started')
 recovery_min=int((co._ev_fuse_calm-h.T).total_seconds()/60)+3
 while i<recovery_min:
  await old.tick(ha,co,i);i+=1
 expect(ha.states['switch.ev'].state=='off','setup resumed early')
 ha.states['sensor.load_kw'].state='12.11';ha.service_calls.clear()
 final=await old.tick(ha,co,recovery_min)
 on=[x for x in ha.service_calls if x[1]=='turn_on']
 return expect(not on,f'room changed 5->1 kW just before the recovery round; final={final}; commands={ha.service_calls}')
@check('Missing current feedback during a fuse pause cannot count as confirmed minimum current','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture();ha.ignore_ids.add('number.ev_amps');ha.states['number.ev_amps'].state='unavailable'
 for i in range(5):
  if i==1:co.fuse_guard.room_kw=5.
  t=h.at(i);h.setclock(t);co.data=h.plan(t,mode='self_use',kw=0);co.data['optimizer']['ev_status']='planerad';co.data['optimizer']['current_decision']['ev_kw']=6
  await co._control_tick()
 return expect(ha.states['switch.ev'].state=='off',f'current is unavailable; cached sent={c.sent}; switch={ha.states["switch.ev"].state}; commands={ha.service_calls}')
@check('Persisted fuse pause is not released on restart with a still unsafe fresh fuse measurement','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture(real_fuse=True);ha.states['sensor.load_kw'].state='12.11';await old.tick(ha,co,0)
 expect(ch.we_turned_off and ha.states['switch.ev'].state=='off','setup pause failed')
 # Recreate coordinator-owned volatile state after a process restart, reuse the persisted EV switch ownership.
 restarted=old.EvChargerControl(ha,'switch.ev',ch._store);await restarted.async_load()
 co.ev_charger=restarted;co.ev_current=None;co._ev_fuse_pause=None;co._ev_fuse_calm=None;co._ev_current_req=None;co._last_ev_tick=None;co.fuse_guard=old.FuseGuard()
 ha.service_calls.clear();final=await old.tick(ha,co,1)
 return expect(not any(s=='turn_on' for _,s,_ in ha.service_calls),f'persisted ownership={restarted.we_turned_off}; final={final}; commands={ha.service_calls}')
@check('Retrying a price-plan pause while switch ignores OFF must not restore higher current','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture(room=1.);await c.update(6,'existing limit');ha.ignore_ids.add('switch.ev')
 final=await old.tick(ha,co,1,wants=False)
 return expect(final[0]=='off' or final[1]<=6,f'ignored economic stop, current still constrained by fuse room=1 kW; state={final}; commands={ha.service_calls}')
@check('A genuinely confirmed low setting plus stable headroom permits recovery','EV lifecycle')
async def _():
 ha,co,c,ch=old.fixture();await old.tick(ha,co,0);co.fuse_guard.room_kw=5.
 for i in range(1,5):final=await old.tick(ha,co,i)
 return expect(final[0]=='on' and final[1]<=7,f'after four mins stable room=5 kW; final={final}')
async def random_cases():
 rng=random.Random(3622026);out={}
 for phases in [1,3]:
  c=Counter();examples=[]
  for i in range(1000):
   base=[rng.uniform(1,16) for _ in range(3)];d=await phase_case(phases,base,rng.uniform(1,8),rng.choice([6,8,10,13,16]));c['cases']+=1
   if d['ev_a']>0 and d['battery_kw']>0:c['both charging']+=1
   if d['max_phase_a']>d['allowed_a']+.02:
    c['worst phase above budget']+=1
    if len(examples)<3:examples.append(d)
  out[str(phases)+'-phase EV']={'counts':dict(c),'examples':examples}
 return out
async def main():
 out=[]
 for n,cat,fn in cases:
  try:d=await asyncio.wait_for(fn(),10);s='PASS'
  except AssertionError as e:d=str(e);s='FAIL'
  except Exception as e:d=f'{type(e).__name__}: {e}';s='ERROR'
  print(s,cat,n,d,flush=True);out.append(dict(name=n,category=cat,status=s,detail=d))
 rd=await random_cases();print(rd,flush=True)
 j=dict(version=h.manifest['version'],scope=__doc__,counts=dict(Counter(x['status'] for x in out)),cases=out,randomized=rd)
 if h.args.json:h.args.json.write_text(json.dumps(j,ensure_ascii=False,indent=2)+'\n')
 return int(any(x['status']!='PASS' for x in out))
if __name__=='__main__':raise SystemExit(asyncio.run(main()))
