#!/usr/bin/env python3
"""AXOS 3.6.4: safety confirmation and free-running transition tests. Actual coordinator methods and driver objects with simulated HA, no live hardware. Setpoint phase calculations assume balanced three-phase inverter, 230 V ideal AC and no losses."""
import asyncio,json,math,types,random
from collections import Counter
import axos_361_lifecycle_tests as old
from axos_energy.ev_charge import target_hold
h=old.h;f=old.f;expect=old.expect;cases=[]
def check(name,category):
 def reg(fn):cases.append((name,category,fn));return fn
 return reg
@check('Ignored emergency fuse stop must retain EV reservation in battery budget','Joint coordination')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(42*.23);co._phase_amps=lambda:[14.,14.,14.]
 ha.ignore_ids.add('switch.ev');final=await old.tick(ha,co,0,battery_mode='grid_charge',battery_kw=8)
 ev_a=final[1] if final[0]=='on' else 0;phase_a=14+ev_a+d.kw/.69
 return expect(final[0]=='off' or d.kw==0 or phase_a<=19+.02,f'fuse pause={co._ev_fuse_pause is not None}; ignored OFF; switch={final[0]}; EV setting={ev_a:.2f} A; battery={d.kw:.2f} kW; phase request={phase_a:.2f} A vs 19 A budget; calls={ha.service_calls}')
@check('Release of economic hold with stale plan and zero initial EV reading retains a safe current','Free-running transition')
async def _():
 ha,co,c,ch=old.fixture(room=5.)
 await ch.apply(h.T,False,'economic pause');ha.service_calls.clear()
 final=await old.tick(ha,co,1,age=25,ev=0.)
 return expect(final[0]=='off' or final[1]*.69<=5.+.01,f'room=5 kW; EV meter still zero before restart; final={final}; commands={ha.service_calls}')
@check('Free-running EV with stale plan and initially zero EV meter is still current-limited','Free-running transition')
async def _():
 ha,co,c,ch=old.fixture(room=5.);await c.update(6,'existing fuse limitation');ha.service_calls.clear()
 final=await old.tick(ha,co,1,age=25,ev=0.)
 return expect(final[0]=='off' or final[1]*.69<=5.+.01,f'stale plan; active EV control; switch on, power reading zero; final={final}; commands={ha.service_calls}')
@check('Target-SOC bonus-charge release must wait for safe confirmed current','EV transition')
async def _():
 ha,co,c,ch=old.fixture(room=5.)
 await ch.apply(h.T,False,'target reached');ha.service_calls.clear()
 co.conf.update(ev_stop_at_target=True,ev_bonus_on=True,ev_bonus_price=.50,ev_bonus_target_pct=100)
 co._target_hold=True;co.ev_source='från bilens nivå';co.ev_car_soc=80;co.ev_soc_suspect=False;co.ev_target_used=80;co._soc_live=True
 co.active_car=lambda:{'soc_entity':'sensor.car_soc'};ha.state('sensor.car_soc',80);ha.states['sensor.car_soc'].last_updated=h.at(1)
 method=old.a.actual_method('_stop_at_target',dict(target_hold=target_hold))
 co._stop_at_target=types.MethodType(method,co)
 t=h.at(1);h.setclock(t);co.data=h.plan(t,mode='self_use',kw=0);co.data['optimizer']['ev_status']='planerad';co.data['optimizer']['current_decision']['ev_kw']=6;co.data['optimizer']['plan']=[{'buy_price_sek_kwh':.1}]
 await co._control_tick()
 amps=float(ha.states['number.ev_amps'].state);sw=ha.states['switch.ev'].state
 return expect(sw=='off' or amps*.69<=5.+.01,f'bonus target release; room=5 kW; final={(sw,amps)}; reason={co.ev_control_reason}; commands={ha.service_calls}')
@check('Nonfinite current feedback must not create free headroom','Invalid measurement')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=old.fixture(controller=ctrl,real_fuse=True,phases=1)
 ha.states['sensor.load_kw'].state=str(15*.23);co._phase_amps=lambda:[5.,5.,5.]
 ha.states['number.ev_amps'].state='nan';ha.ignore_ids.add('number.ev_amps')
 t=h.at(0);h.setclock(t);co.data=h.plan(t,mode='grid_charge',kw=8);co.data['optimizer']['ev_status']='planerad';co.data['optimizer']['current_decision']['ev_kw']=6
 await co._control_tick()
 return expect(d.kw==0 or ha.states['switch.ev'].state=='off',f'nonfinite feedback=nan; cached={c.sent}; assumed={c.assumed_a()}; battery={d.kw:.2f} kW; commands={ha.service_calls}')
@check('Repeated ignored current reductions eventually force a confirmed charging pause','Recovery')
async def _():
 ha,co,c,ch=old.fixture(room=5.);ha.ignore_ids.add('number.ev_amps')
 for i in range(5):final=await old.tick(ha,co,i)
 return expect(final[0]=='off',f'ignored current command over five rounds; final={final}; retries={c.unconfirmed}; commands={ha.service_calls}')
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
