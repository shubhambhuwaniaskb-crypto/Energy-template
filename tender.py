"""Configurable tender rules. Illustrative profiles, not certified RfS interpretations.
All energies MWh, rates INR/kWh; a model year is Jan-Dec non-leap (365 days).
"""
import numpy as np
from grid_limits import export_limited
import math

DAYS=[31,28,31,30,31,30,31,31,30,31,30,31]
DEFAULT_TENDER=dict(enabled=False, name='Custom tender', source='', confirmed=False, peak_hours=[18,19,20,21], monthly_peak_hours=None, export_mw=0, solar_dc_ac=0, solar_availability_pct=100, wind_availability_pct=100, delivery_loss_pct=0, green_purchase_pct=0, green_purchase_mw=0, green_price=0, green_escalation=0, min_solar_ac_pct=0,min_wind_pct=0,min_storage_mw_pct=0,min_storage_hours=0, rules=[],contract_id='',bid_min=0,bid_max=0,storage_required=False,daily_hours=0,green_cap_pct=100,merchant_daily_guard=False,daily_peak_hours=None)

DEFAULT_TENDER.update(green_price_source='market',green_purchase_adder=0.25,green_strategy='threshold_first',allow_penalty_screen=False,max_penalty_months=2,max_penalty_deficit_pct=5.)

def number(v,lo=0,hi=1e9):
    a=float(v)
    if not math.isfinite(a) or not lo<=a<=hi:raise ValueError(f'Tender number {v} outside {lo}–{hi}.')
    return a

def hours(v):
    if not isinstance(v,list) or any(type(i) is not int or i<0 or i>23 for i in v):raise ValueError('Peak hours must be integer start hours 0–23.')
    return sorted(set(v))

def validate_tender(raw):
    if not isinstance(raw,dict):raise ValueError('Tender configuration must be an object.')
    t={**DEFAULT_TENDER,**raw}
    for k in ('enabled','confirmed','storage_required','merchant_daily_guard','allow_penalty_screen'):
        if type(t[k]) is not bool:raise ValueError(f'{k} must be boolean.')
    for k in ('solar_availability_pct','wind_availability_pct','delivery_loss_pct','green_purchase_pct','min_solar_ac_pct','min_wind_pct','min_storage_mw_pct'):t[k]=number(t[k],0,100 if k not in ('delivery_loss_pct',) else 99.99)
    for k in ('export_mw','solar_dc_ac','green_purchase_mw','green_price','min_storage_hours'):t[k]=number(t[k])
    if t['green_price_source'] not in ('market','fixed') or t['green_strategy'] not in ('threshold_first','full_demand'):raise ValueError('Invalid green purchase mode.')
    t['green_purchase_adder']=number(t['green_purchase_adder'],0,100)
    t['max_penalty_months']=number(t['max_penalty_months'],0,12)
    t['max_penalty_deficit_pct']=number(t['max_penalty_deficit_pct'],0,100)
    t['green_escalation']=number(t['green_escalation'],-99.99,1000)
    t['peak_hours']=hours(t['peak_hours'])
    for k in ('bid_min','bid_max','daily_hours','green_cap_pct'):t[k]=number(t[k],0,100 if k=='green_cap_pct' else 1e6)
    if t['green_purchase_pct']>t['green_cap_pct']:raise ValueError('External green purchase exceeds the contract cap.')
    if t['daily_peak_hours'] is not None:
        if len(t['daily_peak_hours'])!=365:raise ValueError('Daily peak schedule requires 365 rows.')
        t['daily_peak_hours']=[hours(v) for v in t['daily_peak_hours']]
    if t['daily_hours']:
        windows=t['daily_peak_hours'] or t['monthly_peak_hours'] or [t['peak_hours']]
        if any(len(hours(v))!=t['daily_hours'] for v in windows):raise ValueError('Each peak window must have the contracted number of hours.')
    if t['monthly_peak_hours'] is not None:
        if len(t['monthly_peak_hours'])!=12:raise ValueError('Enter 12 monthly peak windows.')
        t['monthly_peak_hours']=[hours(v) for v in t['monthly_peak_hours']]
    if not isinstance(t['rules'],list) or len(t['rules'])>30:raise ValueError('Maximum 30 independent tender rules.')
    rules=[]
    for i,r in enumerate(t['rules']):
        if not isinstance(r,dict):raise ValueError('Invalid tender rule.')
        r={**dict(name=f'Rule {i+1}',period='annual',scope='all',basis='demand',threshold_pct=100,multiplier=1.5,fixed_rate=0,group='',hard=True),**r}
        if r['period'] not in ('block','hourly','daily','monthly','annual') or r['scope'] not in ('all','peak','offpeak') or r['basis'] not in ('demand','scope_capacity','annual_capacity'):raise ValueError('Invalid tender rule period, scope or basis.')
        if r['basis']=='annual_capacity' and r['period']!='annual':raise ValueError('Full-year capacity basis is only available for annual rules.')
        if type(r['hard']) is not bool:raise ValueError('Hard constraint must be true or false.')
        for k in ('threshold_pct','multiplier','fixed_rate'):r[k]=number(r[k],0,100 if k=='threshold_pct' else 1e6)
        if not isinstance(r['name'],str) or not isinstance(r['group'],str):raise ValueError('Rule name and group must be text.')
        rules.append(r)
    t['rules']=rules
    if t['enabled'] and not rules:raise ValueError('Enable at least one tender assessment rule.')
    return t

def masks(t,n,steps):
    month=np.repeat(np.arange(12),np.array(DAYS)*24*steps)
    h=np.arange(n)//steps%24
    peak=np.zeros(n,dtype=bool)
    for m,hs in enumerate(t['monthly_peak_hours'] or [t['peak_hours']]*12):peak|=(month==m)&np.isin(h,hs)
    if t['daily_peak_hours'] is not None:
        peak=np.array([[h in hs for h in range(24)] for hs in t['daily_peak_hours']],dtype=bool).ravel().repeat(steps)
    return month,peak

def structural(x,t):
    solar=x['solar_mwp']/(t['solar_dc_ac'] or 1)
    p=x['discharge_mw'] or x['bess_mwh']/x['bess_hours']
    checks=[dict(name=n,actual=a,required=b,passed=a+1e-8>=b) for n,a,b in [('Solar AC MW',solar,x['bid_mw']*t['min_solar_ac_pct']/100),('Wind MW',x['wind_mw'],x['bid_mw']*t['min_wind_pct']/100),('Storage power MW',p,x['bid_mw']*t['min_storage_mw_pct']/100),('Nominal storage hours',x['bess_mwh']/p if p>0 else 0,t['min_storage_hours'])] if b>0]
    if t['storage_required']:checks.append(dict(name='Mandatory ESS',actual=x['bess_mwh'],required='Positive MWh',passed=x['bess_mwh']>0 and p>0))
    if t['bid_min'] or t['bid_max']:checks.append(dict(name='Eligible integer bid MW',actual=x['bid_mw'],required=f"{t['bid_min']:g}–{t['bid_max']:g}",passed=x['bid_mw']==int(x['bid_mw']) and x['bid_mw']>=t['bid_min'] and (not t['bid_max'] or x['bid_mw']<=t['bid_max'])))
    return checks

def assess(t,delivery,demand,bid,dt,month,peak):
    """Aggregate independently; no netting across assessed periods. Penalty groups take max of annual charges."""
    n=len(delivery); steps=round(1/dt); out=[]
    for i,r in enumerate(t['rules']):
        mask=np.ones(n,dtype=bool) if r['scope']=='all' else peak if r['scope']=='peak' else ~peak
        scope_hours=mask.sum()*dt
        if scope_hours==0:raise ValueError(f"Rule {r['name']} has no blocks in scope.")
        actual=np.where(mask,delivery,0.)
        basis=np.where(mask,demand if r['basis']=='demand' else bid*dt,0.)
        if r['basis']=='annual_capacity':basis=np.full(n,bid*dt)
        group={'block':np.arange(n),'hourly':np.arange(n)//steps,'daily':np.arange(n)//(24*steps),'monthly':month,'annual':np.zeros(n,dtype=int)}[r['period']]
        req=np.bincount(group,weights=basis)*r['threshold_pct']/100
        act=np.bincount(group,weights=actual)
        deficits=np.maximum(req-act,0); worst=float(np.max(np.divide(deficits,req,out=np.zeros_like(req),where=req>1e-9))*100)
        sf=float(deficits.sum()); required=float(req.sum())
        if required<=1e-9:raise ValueError(f"Rule {r['name']} has zero required energy; set a positive demand/threshold.")
        out.append(dict(name=r['name'],period=r['period'],scope=r['scope'],group=r['group'],hard=r['hard'],required_mwh=required,actual_mwh=float(act.sum()),shortfall_mwh=sf,worst_period_shortfall_pct=worst,failed_periods=int(np.count_nonzero(deficits>1e-6)),passed=bool(sf<=1e-6),tariff_mwh=sf*r['multiplier'],fixed_cr=sf*r['fixed_rate']/10000))
    return out

def penalty(rules,tariff):
    groups={}; total=0.
    for r in rules:
        val=r['tariff_mwh']*tariff/10000+r['fixed_cr']
        if r['group']:groups[r['group']]=max(groups.get(r['group'],0),val)
        else:total+=val
    return total+sum(groups.values())

def buy_green(t,delivery,low,bid,dt,prices=None,month=None):
    # Annual budget is an explicit percentage of scheduled minimum demand, not a legal default.
    available=max(0.,float(low.sum())*t['green_purchase_pct']/100)
    deficits=np.maximum(low-delivery,0)
    if t['green_purchase_mw']>0:deficits=np.minimum(deficits,t['green_purchase_mw']*dt)
    if export_limited(t):deficits=np.minimum(deficits,np.maximum(0,t['export_mw']*dt-delivery))
    # Cost-ranked direct renewable procurement, no charging with purchased energy.
    if prices is None:prices=np.zeros(len(low))
    out=np.zeros(len(low)); order=np.argsort(prices,kind='stable')
    def allocate(ids,budget):
        if budget<=0:return 0.
        room=np.maximum(0,deficits[ids]-out[ids]); q=np.maximum(0,np.minimum(room,budget-(np.cumsum(room)-room)));out[ids]+=q
        return float(q.sum())
    if t['green_strategy']=='threshold_first' and month is not None:
        rules=[r for r in t['rules'] if r['period']=='monthly' and r['scope']=='peak']
        if rules and t['daily_hours']:
            threshold=max(r['threshold_pct'] for r in rules)/100
            # Prioritise the cheapest missing energy in each month; chronological month allocation.
            for m in range(12):
                mask=month==m; need=max(0.,float(low[mask].sum())*threshold-float(delivery[mask & (low>0)].sum()))
                available-=allocate(order[month[order]==m],min(available,need))
            return out
    allocate(order,available)
    return out
