#!/usr/bin/env python3
"""AXOS 3.6.1 adversarial multi-round tests. Actual coordinator methods, actual driver classes, simulated HA. No live hardware. Run with package path and --json."""
import asyncio, json, types, math, logging, os, time
os.environ["TZ"]="UTC"
time.tzset()
from datetime import timedelta
from collections import Counter
import axos_361_retest_features as f
from axos_energy.controller import plan_age_s
from axos_energy.const import CONF_EV_ONE_BLOCK,CONF_EV_ENTITY,CONF_EV_SWITCH_ENTITY,CONF_SOC_ENTITY,CONF_LOAD_ENTITY,CONF_SOLAR_ENTITY
from axos_energy.core import ev_settings
from axos_energy.core.fuse_guard import FuseGuard
from axos_energy.ev_charge import EvChargerControl,decide,slack_needed,required_hours,best_block_start
from axos_energy.drivers.brands import make_brand_driver
h=f.h;a=f.a;dt=f.dt;expect=f.expect;cases=[]
def check(name,category):
 def register(fn):cases.append((name,category,fn));return fn
 return register
async def noop(*args,**kwargs):pass
def num(ha,e):
 try:return float(ha.states[e].state)
 except (KeyError,ValueError,TypeError):return None
N=dict(dt_util=dt,_num=num,_kw=num,CONF_SOLAR_ENTITY=CONF_SOLAR_ENTITY,CONF_LOAD_ENTITY=CONF_LOAD_ENTITY,
 CONF_SOC_ENTITY=CONF_SOC_ENTITY,CONF_EV_ENTITY=CONF_EV_ENTITY,CONF_EV_ONE_BLOCK=CONF_EV_ONE_BLOCK,
 CONF_EV_SWITCH_ENTITY=CONF_EV_SWITCH_ENTITY,datetime=h.Clock,timedelta=timedelta,plan_age_s=plan_age_s,
 decide=decide,slack_needed=slack_needed,required_hours=required_hours,best_block_start=best_block_start,
 ev_settings=ev_settings,target_amps=f.target_amps,EvCurrentControl=f.EvCurrentControl,
 _LOGGER=logging.getLogger('axos361test'),power_kw=lambda *args:None)
methods={n:a.actual_method(n,N) for n in ('_ev_tick','_ev_current_tick','_ev_current_ctl','_ev_fuse_pause_check','_control_tick','_update_fuse_guard')}
def fixture(*,controller=None,room=1.,phases=3,measured=True,real_fuse=False):
 ha,c=f.current_fixture(phases=phases)
 ha.state('sensor.ev_kw',0);ha.state('sensor.load_kw',5);ha.state('sensor.soc',50)
 charger=EvChargerControl(ha,'switch.ev',h.Store())
 co=f.prev.coordinator(hass=ha,controller=controller,ev_charger=charger,
    conf={'ev_current_on':True,'ev_current_entity':'number.ev_amps','ev_min_amps':6,'ev_max_amps':16,'ev_phases':phases,
          CONF_EV_ENTITY:'sensor.ev_kw',CONF_LOAD_ENTITY:'sensor.load_kw',CONF_SOC_ENTITY:'sensor.soc',CONF_EV_SWITCH_ENTITY:'switch.ev'},
    ev_current=c,_ev_fuse_pause=None,_ev_fuse_calm=None,_ev_current_req=None,
    ev_need_kwh=20.,ev_effective_need=20.,ev_ready_by=h.T+timedelta(hours=12),ev_car_soc=50,ev_floor_pct=10,
    _last_ev_tick=None,_ev_on_since=None,_block_started=False,_block_start=None,
    _probe_ev_soc=noop,_stop_at_target=noop,ev_request=lambda *args:None,ev_max_kw=lambda:11,
    _charge_now_active=lambda *args:False,
    fuse_guard=FuseGuard() if real_fuse else types.SimpleNamespace(room_kw=room if measured else None,phases=3),
    peak_guard=types.SimpleNamespace(room_kw=None),_phase_amps=lambda:[],_fuse_partial_told=False,_fuse_lost_told=False,
    model=types.SimpleNamespace(feed_ev=lambda *args:None,ev=types.SimpleNamespace(_sessions=[]),power=None,battery_power_entity=lambda:None),
    _learn_power=lambda *args:None,_watch_charging=noop,_watch_conflict=noop)
 for n,fn in methods.items():setattr(co,n,types.MethodType(fn,co))
 if not real_fuse:co._update_fuse_guard=lambda *args:None
 return ha,co,c,charger
async def tick(ha,co,minute,*,age=0,ev=0.,wants=True,battery_mode='self_use',battery_kw=0.):
 t=h.at(minute);h.setclock(t);ha.states['sensor.ev_kw'].state=str(ev)
 co.data=h.plan(t,mode=battery_mode,kw=battery_kw,age=age)
 co.data['optimizer']['ev_status']='planerad';co.data['optimizer']['current_decision']['ev_kw']=6 if wants else 0
 await co._control_tick()
 return ha.states['switch.ev'].state,float(ha.states['number.ev_amps'].state)
@check('Fuse pause survives next scheduled round without restoring unrestricted current','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();first=await tick(ha,co,0);second=await tick(ha,co,1)
 expect(first==('off',6.),f'first round={first}')
 return expect(second==('off',6.),f'first={first}; next={second}; fuse pause={co._ev_fuse_pause is not None}; calls={ha.service_calls}')
@check('Ignored fuse stop must keep issuing stop or retain minimum current, never restore maximum','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();ha.ignore_ids.add('switch.ev')
 first=await tick(ha,co,0);second=await tick(ha,co,1)
 return expect(second[0]=='off' or second[1]<=6,f'ignored stop: first={first}; next={second}; pause={co._ev_fuse_pause is not None}; calls={ha.service_calls}')
@check('Recovered switch must accept retry at next minute despite normal 5-minute limit','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();ha.ignore_ids.add('switch.ev');await tick(ha,co,0);ha.ignore_ids.clear();second=await tick(ha,co,1)
 return expect(second[0]=='off',f'restored link: state={second}; calls={ha.service_calls}')
@check('Recovery after 3 quiet minutes must write safe amperage before re-enabling switch','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();await tick(ha,co,0);co.fuse_guard.room_kw=5.
 for i in range(1,4):await tick(ha,co,i)
 before=float(ha.states['number.ev_amps'].state);ha.service_calls.clear();final=await tick(ha,co,4)
 # Check state at time turn_on is requested, using known current just before this round and actual call order.
 trace=ha.service_calls; on=next((i for i,(_,s,d) in enumerate(trace) if s=='turn_on'),None)
 safe=next((i for i,(_,s,d) in enumerate(trace) if s=='set_value' and d['value']<=7),None)
 return expect(final[0]=='on' and on is not None and (before<=7 or (safe is not None and safe<on)),f'before recovery={before} A; after={final}; on index={on}; safe-current index={safe}; calls={trace}')
@check('Stale plan must not release an active fuse-safety pause while the fuse still lacks headroom','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();await tick(ha,co,0);second=await tick(ha,co,1,age=25)
 return expect(second[0]=='off',f'fresh->stale plan state={second}; room={co.fuse_guard.room_kw} kW; calls={ha.service_calls}')
@check('Free-running EV follows available headroom in steady state','EV lifecycle')
async def _():
 ha,co,c,ch=fixture();co.ev_effective_need=0;await c.update(6,'already restricted');second=await tick(ha,co,1,ev=6*.69)
 return expect(second[1]<=7 or second[0]=='off',f'free-running current follows headroom: {second}; measured EV=4.14 kW; room=1 kW')
@check('No measured fuse margin and no measured EV power should not initiate full-current charge','EV lifecycle')
async def _():
 ha,co,c,ch=fixture(measured=False);first=await tick(ha,co,0)
 return expect(first[0]=='off' or first[1]<=6,f'no margin: {first}')
@check('Joint first-round battery and EV charging share rather than double-allocate one fuse margin','Coordination')
async def _():
 d,ctrl=h.controller();ha,co,c,ch=fixture(controller=ctrl,real_fuse=True)
 await tick(ha,co,0,battery_mode='grid_charge',battery_kw=8)
 ev_req=float(ha.states['number.ev_amps'].state)*.69 if ha.states['switch.ev'].state=='on' else 0
 total=5+ev_req+d.kw
 return expect(total<=co.fuse_guard.limit_kw+1e-6,f'base=5 kW; EV requested={ev_req:.2f} kW; battery requested={d.kw:.2f} kW; total={total:.2f} kW; fuse budget={co.fuse_guard.limit_kw:.2f} kW (setpoints, not measured hardware)')
@check('Explicitly selected inverter disappearance blocks YAML fallback','Discovery')
async def _():
 ha=f.HA();ha.state('select.yaml_inverter_operation_mode','general',platform='goodwe',options=['general','eco_charge']);ha.registry.entities.clear()
 d=make_brand_driver('goodwe',ha,'test',min_soc_pct=10,max_soc_pct=90,max_power_kw=8,device_id='missing-device')
 return expect(bool(d.missing()),f'selected=missing-device; fallback={d._find("mode")}; missing={d.missing()}')
@check('Explicit inverter selection writes only chosen device when two complete options exist','Discovery')
async def _():
 ha=f.HA()
 for p in ('aaa','zzz'):
  ha.state(f'select.{p}_inverter_operation_mode','general',platform='goodwe',device_id=p,options=['general','eco_charge'])
  ha.state(f'number.{p}_depth_of_discharge',90,platform='goodwe',device_id=p,min=0,max=100)
 d=make_brand_driver('goodwe',ha,'test',min_soc_pct=10,max_soc_pct=90,max_power_kw=8,device_id='zzz')
 expect(not d.missing(),str(d.missing()));await d.grid_charge(4)
 return expect(ha.states['select.aaa_inverter_operation_mode'].state=='general' and ha.states['select.zzz_inverter_operation_mode'].state=='eco_charge',f'calls={ha.service_calls}')
@check('Unconfirmed restoration when current state temporarily unavailable is retained','EV current')
async def _():
 ha,c=f.current_fixture();await c.update(6,'cap');ha.states['number.ev_amps'].state='unavailable';ha.ignore_ids.add('number.ev_amps');await c.release();ha.ignore_ids.clear();ha.states['number.ev_amps'].state='6';await c.release()
 return expect(float(ha.states['number.ev_amps'].state)==16,f'actual={ha.states["number.ev_amps"].state}; pending={c.release_pending}; calls={ha.service_calls}')
@check('Installation diagnostic rejects infinite electricity price','Install')
async def _():
 ha=f.HA();ha.state('sensor.price','inf');ha.state('sensor.soc',50);ha.state('sensor.load',2);ha.state('sensor.pv',0)
 co=f.install_co(ha);await f.install_tick(co)
 return expect(co.install_check.no_price==1,f'infinite price treated as available: no_price={co.install_check.no_price}')
async def main():
 out=[]
 for n,c,fn in cases:
  try:d=await asyncio.wait_for(fn(),5);s='PASS'
  except AssertionError as e:d=str(e);s='FAIL'
  except Exception as e:d=f'{type(e).__name__}: {e}';s='ERROR'
  print(s,c,n,d,flush=True);out.append(dict(name=n,category=c,status=s,detail=d))
 j=dict(version=h.manifest['version'],scope=__doc__,counts=dict(Counter(x['status'] for x in out)),cases=out)
 if h.args.json:h.args.json.write_text(json.dumps(j,ensure_ascii=False,indent=2)+'\n')
 return int(any(x['status']!='PASS' for x in out))
if __name__=='__main__':raise SystemExit(asyncio.run(main()))
