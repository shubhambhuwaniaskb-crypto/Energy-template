"""Storage vintage schedules and a fast bounded economic dispatch policy.
All energy quantities are AC MWh, except stored usable SOC. No grid charging.
"""
import math
import numpy as np
from numba import njit

BATTERY_DEFAULTS=dict(battery_plan_mode='legacy', augmentation_interval=1., augmentation_start=2., augmentation_target_pct=100., augmentation_schedule=[0.]*25, augmentation_cost_curve=[], augmentation_cfads=True, dispatch_policy='priority', battery_merchant_enabled=False, cycle_value=.10, solar_cuf_cap=False, battery_charge_c_rate=0., battery_discharge_c_rate=0., battery_pcs_availability_pct=100., battery_soc_reserve_pct=0., battery_charge_efficiency_pct=0., battery_discharge_efficiency_pct=0., battery_retirement_efc=0., battery_annual_efc_limit=0.,battery_calendar_health_curve=[],battery_pcs_availability_curve=[])

def validate_battery(x):
    for k in ('battery_charge_c_rate','battery_discharge_c_rate','battery_retirement_efc','battery_annual_efc_limit'):
        if x[k]<0:raise ValueError(k+' must be nonnegative.')
    for k in ('battery_pcs_availability_pct','battery_soc_reserve_pct','battery_charge_efficiency_pct','battery_discharge_efficiency_pct'):
        if not 0<=x[k]<=100:raise ValueError(k+' must be 0–100%.')
    if x['battery_soc_reserve_pct']>x['dod']:raise ValueError('Battery reserve cannot exceed depth of discharge.')
    if bool(x['battery_charge_efficiency_pct'])!=bool(x['battery_discharge_efficiency_pct']):raise ValueError('Enter both charge and discharge efficiencies or leave both at zero.')
    if x['battery_retirement_efc'] and x['battery_plan_mode']=='legacy':raise ValueError('Throughput retirement requires non-legacy repowering.')
    if x['battery_plan_mode'] not in ('legacy','none','annual','periodic','custom'):raise ValueError('Invalid battery augmentation mode.')
    if x['dispatch_policy'] not in ('priority','economic_fast','economic_lp','autonomous_lp','causal_fast'):raise ValueError('Invalid dispatch policy.')
    for k in ('augmentation_interval','augmentation_start'):
        if x[k]!=int(x[k]) or not 1<=x[k]<=25:raise ValueError(f'{k} must be an integer 1–25.')
        x[k]=int(x[k])
    if not 0<=x['augmentation_target_pct']<=150:raise ValueError('Augmentation target must be 0–150% of initial nameplate.')
    if x['cycle_value']<0:raise ValueError('Cycling value must be nonnegative.')
    for k in ('augmentation_cfads','battery_merchant_enabled','solar_cuf_cap'):
        if not isinstance(x[k],bool):raise ValueError(f'{k} must be true or false.')
    for k in ('battery_calendar_health_curve','battery_pcs_availability_curve'):
        a=np.asarray(x[k],dtype=float)
        if a.shape==(0,):continue
        if a.ndim!=1 or not x['years']<=len(a)<=25 or not np.isfinite(a).all() or (a<0).any() or (a>100).any():raise ValueError(k+': one percentage per year (0–100).')
        if k=='battery_calendar_health_curve' and ((np.diff(a)>1e-9).any() or a[0]<=0):raise ValueError('OEM calendar-only health curve must be non-increasing and start above zero.')
        x[k]=a.tolist()
    for k in ('augmentation_schedule','augmentation_cost_curve'):
        try:a=np.asarray(x[k],dtype=float)
        except (TypeError,ValueError):raise ValueError(f'Invalid {k}.')
        if k=='augmentation_cost_curve' and a.shape==(0,):continue
        if a.ndim!=1 or len(a)<x['years'] or len(a)>25 or not np.isfinite(a).all() or (a<0).any():raise ValueError(f'{k}: supply 1 value per operating year (up to 25), nonnegative.')
        x[k]=a.tolist()
    if x['battery_plan_mode']!='legacy':
        # Legacy single-event reserve is not applicable to a multiple-event programme.
        x['replace_year']=0;x['mmra_bess']=False
        if x['bess_mwh']==0 and (x['battery_plan_mode']=='custom' and any(x['augmentation_schedule'][:x['years']])):raise ValueError('Specify initial BESS before adding augmentation.')
    if x['solar_cuf_cap'] and (x['dispatch_mode']!='as_generated' or x['wind_mw']>0 or x['bess_mwh']>0 or x['tender_rules']['enabled'] or x['penalty_mode']!='annual'):
        raise ValueError('Solar CUF cap mode supports standalone as-generated solar, annual penalty mode, and no enabled tender rule set. Enter confirmed annual CUF limits manually.')
    if x['solar_cuf_cap'] and any(v<x['annual_cuf'] for v in x['annual_max'][:x['years']]):raise ValueError('Annual maximum CUF cannot be less than contractual minimum CUF.')
    if x['battery_plan_mode']=='custom' and x['augmentation_schedule'][0]>0:raise ValueError('Year 1 custom augmentation must be zero; include COD installations in initial BESS CAPEX.')
    if x['battery_plan_mode'] in ('annual','periodic') and x['augmentation_start']<2:raise ValueError('Augmentation starts in Year 2 or later; include COD installations in initial BESS CAPEX.')
    if x['dispatch_policy']=='causal_fast' and (x['tender_rules']['merchant_daily_guard'] or x['tender_rules']['green_purchase_pct']>0 or x['solar_cuf_cap'] or x.get('project_type')=='standalone_bess'):
        raise ValueError('Causal renewable dispatch currently requires no green procurement, retrospective daily merchant guard, solar CUF allocation or standalone storage.')
    if x['dispatch_policy']=='economic_lp' and x['battery_merchant_enabled']:raise ValueError('Lifetime LP currently supports PPA battery discharge only. Use fast economic policy for merchant battery discharge.')
    return x

def health(x,age):
    curve=x.get('battery_calendar_health_curve',[])
    if curve:return curve[min(age,len(curve)-1)]/100
    if x['degradation_timing']=='end_year':return 1. if age==0 else (1-x['bess_first_deg']/100)*(1-x['bess_deg']/100)**(age-1)
    return (1-x['bess_first_deg']/100)*(1-x['bess_deg']/100)**age

class VintagePlan:
    """Cohorts age with realised equivalent cycles, shared utilisation assumption.
    Prior-year cycling affects next-year usable energy; additions at start of year.
    """
    def __init__(self,x):self.x=x;self.vintages=[(0,x['bess_mwh'],0.)];self.last_effective={};self.current_health=[]
    def step(self,y):
        x=self.x;base=x['bess_mwh'];mode=x['battery_plan_mode'];curve=x['augmentation_cost_curve'];retired=addition=replacement=0.; retired_effective=0.; previous_effective=sum(self.last_effective.values())
        def h(v):return health(x,y-v[0])*max(0.,1-v[2]*x.get('battery_cycle_fade_pct_per_1000',0.)/100000)
        if mode=='legacy' and x['replace_year']==y+1:
            retired=base*x['replacement_pct']/100;retired_effective=previous_effective*x['replacement_pct']/100;self.vintages=[(0,base-retired,0.),(y,retired,0.)];replacement=retired
        elif y>0:
            keep=[]
            for v in self.vintages:
                if (x.get('battery_max_age_years',0) and y-v[0]>=x['battery_max_age_years']) or h(v)<x.get('battery_retirement_health_pct',0)/100 or (x.get('battery_retirement_efc',0)>0 and v[2]>=x['battery_retirement_efc']-1e-7):
                    retired+=v[1];retired_effective+=self.last_effective.get(v[0],0.)
                else:keep.append(v)
            self.vintages=keep
        before=sum(v[1]*h(v) for v in self.vintages)
        if mode=='custom':addition=x['augmentation_schedule'][y]
        elif mode in ('annual','periodic') and y+1>=x['augmentation_start'] and (y+1-x['augmentation_start'])%(1 if mode=='annual' else x['augmentation_interval'])==0:
            gap=max(0.,base*x['augmentation_target_pct']/100-before);new_health=health(x,0)
            if gap>1e-9 and new_health<=0:raise ValueError('New battery has zero usable health.')
            addition=gap/new_health if new_health>0 else 0.
        if addition>0:self.vintages.append((y,addition,0.))
        nominal=sum(v[1] for v in self.vintages);effective=sum(v[1]*h(v) for v in self.vintages)
        self.current_health=[h(v) for v in self.vintages];self.last_effective={v[0]:v[1]*h(v) for v in self.vintages}
        rate=curve[y] if curve and mode!='legacy' else x['replace_cost']*(1-x['replace_decline']/100)**y
        return dict(battery_operating_year=y+1,battery_nameplate_mwh=nominal,battery_effective_mwh=effective,battery_augmentation_mwh=addition,battery_retired_mwh=retired,battery_replacement_mwh=replacement,battery_augmentation_rate=rate,battery_augmentation_capex=addition*rate,battery_health=100*effective/nominal if nominal else 100.,battery_retired_soc_fraction=min(1.,retired_effective/previous_effective) if previous_effective else 0., battery_max_cohort_efc=max((v[2] for v in self.vintages),default=0.))
    def record_cycles(self,cycles):self.vintages=[(v,q,c+cycles) for v,q,c in self.vintages]
    def throughput_budget(self):
        # Conservative fixed cohort share for the year. Enforce the first cohort
        # to exhaust its warranty; replace/augment at the next year boundary.
        total=sum(v[1]*h for v,h in zip(self.vintages,self.current_health))
        limits=[]; lifetime=self.x['battery_retirement_efc']; annual=self.x['battery_annual_efc_limit']
        for v,h in zip(self.vintages,self.current_health):
            if h<=0 or v[1]<=0:continue
            if lifetime:limits.append(max(0.,lifetime-v[2])*total/h)
            if annual:limits.append(annual*total/h)
        return min(limits,default=float('inf'))
    def record_throughput(self,dc_mwh):
        # Equal proportional use of each cohort's remaining capacity, EFC on original nameplate.
        total=sum(v[1]*h for v,h in zip(self.vintages,self.current_health))
        if total>0:self.vintages=[(v,q,c+dc_mwh*h/total) for (v,q,c),h in zip(self.vintages,self.current_health)]

def engineering_limits(x,bp):
    effective=bp['battery_effective_mwh']
    cap=effective*(x['dod']-x['battery_soc_reserve_pct'])/100
    power_base=cap if x['power_rating_basis']=='usable' else x['bess_mwh']
    cm=(x['charge_mw'] or power_base/x['bess_hours']) if cap>0 else 0.
    dm=(x['discharge_mw'] or power_base/x['bess_hours']) if cap>0 else 0.
    curve=x.get('battery_pcs_availability_curve',[]);availability=curve[bp.get('battery_operating_year',1)-1] if curve else x['battery_pcs_availability_pct']
    cm*=availability/100;dm*=availability/100
    rte=x['rte']/100
    ec,ed=(rte,1.) if x['efficiency_split']=='charge_only' else ((1.,rte) if x['efficiency_split']=='discharge_only' else (math.sqrt(rte),math.sqrt(rte)))
    if x['battery_charge_efficiency_pct']:ec=x['battery_charge_efficiency_pct']/100;ed=x['battery_discharge_efficiency_pct']/100
    # C-rate is specified at the DC cells; convert to AC limits on the dispatch bus.
    if x['battery_charge_c_rate']:cm=min(cm,effective*x['battery_charge_c_rate']/ec)
    if x['battery_discharge_c_rate']:dm=min(dm,effective*x['battery_discharge_c_rate']*ed)
    return cap,cm,dm,ec,ed

def schedule(x):
    # Static preview: no cycling forecast; actual dispatch feeds back realised cycles.
    plan=VintagePlan(x)
    return [plan.step(y) for y in range(x['years'])]

@njit(cache=True)
def policy(gen,low,high,price,export,capacity,charge_mw,discharge_mw,ec,ed,dt,opening,cycle,merchant,discharge_allowed,style,discharge_budget=np.inf):
    """Chronological forecast-informed policy; backward reserve protects PPA demand.
    Style 0 reserves only, styles 1/2 additionally try two arbitrage thresholds.
    """
    n=len(gen);reserve=np.zeros(n+1);steps=int(round(24/dt));out=np.zeros((n,13));merchant_dis=np.zeros(n)
    # Reserve the energy required for full scheduled delivery before future charging opportunities.
    for i in range(n-1,-1,-1):
        need=min(max(0.,high[i]-gen[i]),discharge_mw*dt)/ed
        can_charge=min(max(0.,gen[i]-high[i]),charge_mw*dt)*ec
        reserve[i]=min(capacity,max(0.,reserve[i+1]+need-can_charge))
    soc=opening
    for day in range((n+steps-1)//steps):
        start=day*steps;end=min(n,start+steps);future=price[start:min(n,end+steps)]
        # Two bounded price thresholds (no claim of globally optimal dispatch).
        qlo=np.quantile(future,.25 if style==1 else .40);qhi=np.quantile(future,.80 if style==1 else .65)
        for i in range(start,end):
            g=gen[i];op=soc;direct=min(g,high[i]);surplus=g-direct;dis=0.;charge=0.;md=0.
            if direct<high[i]:
                dis=min(high[i]-direct,discharge_mw*dt,soc*ed,max(0.,discharge_budget));soc-=dis/ed;discharge_budget-=dis
            if dis<=1e-10 and surplus>0:
                necessary=max(0.,reserve[i+1]-soc)/ec
                # Energy beyond the export limit has no immediate merchant value.
                room=max(0.,export[i]-direct);free=max(0.,surplus-room)
                want=necessary
                if merchant and style>0 and (price[i]<=qlo+1e-10 and qhi*ec*ed>max(0.,price[i])+cycle*(1+ec*ed)):
                    want=max(want,surplus)
                if merchant and style>0 and qhi>cycle:want=max(want,free)
                charge=min(surplus,charge_mw*dt,max(0.,capacity-soc)/ec,want);soc+=charge*ec
            if merchant and style>0 and discharge_allowed[i] and charge<=1e-10 and dis<=1e-10 and price[i]>=qhi-1e-10 and price[i]>cycle:
                # Only sell after covering the current PPA and retaining forecast reserve.
                headroom=max(0.,export[i]-direct-surplus)
                md=min(headroom,discharge_mw*dt,max(0.,soc-reserve[i+1])*ed,max(0.,discharge_budget));discharge_budget-=md
                soc-=md/ed
            delivery=direct+dis;excess=surplus-charge+md;loss=charge*(1-ec)+(dis+md)*(1/ed-1)
            soc=min(capacity,max(0.,soc));merchant_dis[i]=md
            out[i,0]=g;out[i,1]=delivery;out[i,2]=max(0.,low[i]-delivery);out[i,3]=excess;out[i,4]=soc;out[i,5]=charge;out[i,6]=dis+md;out[i,7]=op;out[i,8]=direct;out[i,9]=low[i];out[i,10]=high[i];out[i,11]=loss;out[i,12]=capacity
    return out,merchant_dis
