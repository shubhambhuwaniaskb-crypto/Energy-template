"""Standalone AC-coupled BESS: fixed assured delivery, externally supplied charging.
Annual two-stage LP: minimize physical shortage, then procurement + cycling cost.
No simultaneous import/export: non-overlapping contractual charge/discharge windows.
"""
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import diags, hstack, csr_matrix, vstack
from grid_limits import effective_limit

STANDALONE_DEFAULTS=dict(standalone_merchant=False,project_type='auto',charging_source='purchaser',charging_import_mw=0.,charging_rate=0.,charging_escalation=0.,charging_profile=[100. if h<18 or h>=22 else 0. for h in range(24)],capacity_fee_lakh_mw_month=0.,capacity_fee_escalation=0.,capacity_payment_mode='monthly_linear',capacity_delivery_target_pct=100.,capacity_shortfall_penalty_rate=0.,capacity_penalty_cap_pct=100.)
TYPES=('auto','solar','wind','hybrid','renewable_bess','standalone_bess')

def is_storage(x):return x.get('project_type')=='standalone_bess'
def needs_prices(x):return x['merchant_enabled'] or (x['tender_rules']['enabled'] and x['tender_rules']['green_purchase_pct']>0 and x['tender_rules']['green_price_source']=='market') or (is_storage(x) and x['charging_source']=='paid_market')

def validate_project(x):
    typ=x['project_type'];s=x['solar_mwp'];w=x['wind_mw'];b=x['bess_mwh']
    if typ not in TYPES:raise ValueError('Invalid project type.')
    if typ=='solar' and not(s>0 and w==b==0):raise ValueError('Vanilla solar requires solar > 0, wind and BESS = 0.')
    if typ=='wind' and not(w>0 and s==b==0):raise ValueError('Vanilla wind requires wind > 0, solar and BESS = 0.')
    if typ=='hybrid' and not(s>0 and w>0 and b==0):raise ValueError('Solar-wind hybrid requires both renewable capacities > 0 and BESS = 0.')
    if typ=='renewable_bess' and not(s+w>0 and b>0):raise ValueError('Renewable + BESS requires generation and storage capacity.')
    if not is_storage(x):
        if x['standalone_merchant']:raise ValueError('Merchant storage mode requires standalone BESS.')
        if s+w<=0:raise ValueError('At least one generating technology is required; select standalone BESS for externally charged storage.')
        if x['capacity_fee_lakh_mw_month']!=0:raise ValueError('Standalone capacity fee is only supported for standalone BESS.')
        if b==0:
            x.update(charge_mw=0.,discharge_mw=0.,battery_merchant_enabled=False,battery_plan_mode='none',replace_year=0,mmra_bess=False,augmentation_schedule=[0.]*25)
        return x
    if s!=0 or w!=0 or b<=0:raise ValueError('Standalone BESS requires solar and wind = 0 and positive BESS MWh.')
    if x['grid_limit_mode']!='explicit':raise ValueError('Standalone BESS requires explicit PSS and export connectivity MW.')
    if x['dispatch_mode']!='scheduled':raise ValueError('Standalone BESS uses a scheduled assured delivery profile, not as-generated delivery.')
    if x['standalone_merchant']:
        if not x['merchant_enabled'] or x['charging_source'] not in ('paid_fixed','paid_market') or x['capacity_fee_lakh_mw_month'] or x['tariff'] or any(x['min_profile']) or any(x['max_profile']) or x['annual_cuf'] or x['tender_rules']['enabled'] or x.get('demand_profile') is not None:raise ValueError('Merchant storage requires paid charging, merchant sales, zero PPA/fee/schedules, no tender rules.')
    elif x['merchant_enabled'] or x['battery_merchant_enabled'] or x['solar_cuf_cap'] or x['tender_rules']['green_purchase_pct']>0:raise ValueError('Standalone assured BESS does not support merchant sales, solar CUF cap or direct green purchase for delivery. Use charging source instead.')
    if x['charging_source'] not in ('purchaser','paid_fixed','paid_market'):raise ValueError('Select purchaser-supplied, fixed paid or market charging.')
    if any(x[k]<0 for k in ('charging_import_mw','charging_rate','capacity_fee_lakh_mw_month')) or any(x[k]<=-100 for k in ('charging_escalation','capacity_fee_escalation')):raise ValueError('Invalid charging/fee inputs.')
    if x['capacity_payment_mode'] not in ('monthly_linear','monthly_threshold','annual_linear'):raise ValueError('Invalid capacity payment mode.')
    if not 0<x['capacity_delivery_target_pct']<=100 or x['capacity_shortfall_penalty_rate']<0 or not 0<=x['capacity_penalty_cap_pct']<=100:raise ValueError('Invalid standalone settlement assumptions.')
    a=np.asarray(x['charging_profile'],dtype=float)
    if a.shape!=(24,) or not np.isfinite(a).all() or (a<0).any() or (a>100).any():raise ValueError('Charging availability must be 24 hourly percentages, 0–100.')
    x['charging_profile']=a.tolist()
    if x['initial_soc_pct']!=0:raise ValueError('Standalone BESS must start empty; pre-COD charging is not modelled.')
    return x

def charging_rates(x,p,y,n):
    if x['charging_source']=='purchaser':return np.zeros(n)
    if x['charging_source']=='paid_fixed':return np.full(n,x['charging_rate']*(1+x['charging_escalation']/100)**y)
    return np.broadcast_to(np.asarray(p,dtype=float),(n,)).copy()+x['charging_rate']*(1+x['charging_escalation']/100)**y

def dispatch(x,required,contractual_high,high,cap,cm,dm,ec,ed,dt,opening,p,y,budget):
    n=len(required); hours=np.arange(n)//round(1/dt)%24
    if np.any(np.abs(required-contractual_high)>1e-6):raise ValueError('Standalone assured BESS requires fixed MW delivery (minimum = maximum).')
    if not np.any(required>1e-9):raise ValueError('Set a positive assured delivery schedule for standalone BESS.')
    availability=np.asarray(x['charging_profile'])[hours]/100
    import_limit=min(x['pss_mw'],x['charging_import_mw'],cm,x['radial_network']['trunk_mw'] if x.get('radial_network') else float('inf'))
    cmax=np.where(required>1e-9,0.,availability*import_limit*dt)
    dmax=np.minimum(np.minimum(required,high),dm*dt)
    rates=charging_rates(x,p,y,n)
    if np.any((availability>0)&(required>1e-9)):raise ValueError('Standalone charge and assured discharge windows must not overlap; edit the charging schedule.')
    # c,d,soc; import/export windows disjoint, grid and PCS bounds explicit.
    ident=diags(np.ones(n),0,format='csr'); diff=diags([np.ones(n),-np.ones(n-1)],[0,-1],shape=(n,n),format='csr')
    eq=hstack([-ec*ident,ident/ed,diff],format='csr'); rhs=np.zeros(n);rhs[0]=opening
    db=hstack([csr_matrix((1,n)),csr_matrix(np.ones((1,n))),csr_matrix((1,n))],format='csr')
    ub=db if np.isfinite(budget) else None; br=np.array([budget]) if ub is not None else None
    bounds=np.column_stack([np.zeros(3*n),np.r_[cmax,dmax,np.full(n,cap)]])
    # Empty year-end SOC or retain only opening inventory (no speculative terminal charging).
    bounds[-1,1]=min(cap,opening)
    if cap<=1e-12 or not np.any(cmax>0) and opening<=1e-12 or not np.any(dmax>0):
        c=np.zeros(n);d=np.zeros(n);soc=np.full(n,opening)
    else:
        q=linprog(np.r_[np.zeros(n),-np.ones(n),np.zeros(n)],A_eq=eq,b_eq=rhs,A_ub=ub,b_ub=br,bounds=bounds,method='highs')
        if not q.success:raise ValueError('Standalone delivery LP failed: '+q.message)
        delivery=float(q.x[n:2*n].sum()); aub=db*-1; ab=np.array([-delivery+1e-7])
        if ub is not None:aub=vstack([ub,aub],format='csr');ab=np.r_[br,ab]
        # Minimise paid charging; deterministic tie-break discourages unnecessary throughput.
        q2=linprog(np.r_[rates+1e-7,np.full(n,1e-7),np.zeros(n)],A_eq=eq,b_eq=rhs,A_ub=aub,b_ub=ab,bounds=bounds,method='highs')
        if not q2.success:raise ValueError('Standalone charging cost LP failed: '+q2.message)
        c,d,soc=np.maximum(q2.x.reshape(3,n),0.)
    op=np.r_[opening,soc[:-1]];loss=c*(1-ec)+d*(1/ed-1)
    if (c-cmax).max()>1e-6 or (d-dmax).max()>1e-6 or np.minimum(c,d).max()>1e-6:raise ValueError('Standalone import or export constraint violated.')
    out=np.column_stack([np.zeros(n),d,np.maximum(required-d,0),np.zeros(n),soc,c,d,op,np.zeros(n),required,high,loss,np.full(n,cap)])
    return out,c,rates,cmax

def monthly_ledger(required,delivered,imported,rates,steps):
    ends=np.cumsum([0,31,28,31,30,31,30,31,31,30,31,30,31])*24*steps
    return [dict(month=i+1,required_mwh=float(required[a:b].sum()),delivered_mwh=float(delivered[a:b].sum()),shortfall_mwh=float(np.maximum(0,required[a:b]-delivered[a:b]).sum()),charging_mwh=float(imported[a:b].sum()),charging_cost_cr=float(np.dot(imported[a:b],rates[a:b])/10000)) for i,(a,b) in enumerate(zip(ends[:-1],ends[1:]))]

def settlement(x,e,i):
    """Configurable delivery-based settlement; not a legal availability formula. No inferred purchaser relief."""
    if not is_storage(x) or x.get('standalone_merchant'):return [],0.,0.
    gross=x['bid_mw']*x['capacity_fee_lakh_mw_month']/100*(1+x['capacity_fee_escalation']/100)**i
    target=x['capacity_delivery_target_pct']/100;rows=[]
    for r in e['standalone_monthly_energy']:
        req=r['required_mwh'];deliv=r['delivered_mwh'];threshold=req*target
        ratio=min(1.,max(0.,deliv/threshold)) if threshold>1e-9 else 0.
        fraction=(1. if ratio>=1-1e-9 else 0.) if x['capacity_payment_mode']=='monthly_threshold' else ratio
        payable=gross*fraction;penalty=max(0.,threshold-deliv)*x['capacity_shortfall_penalty_rate']/10000
        if gross>0:penalty=min(penalty,gross*x['capacity_penalty_cap_pct']/100)
        rows.append({**r,'delivery_ratio_pct':100*deliv/req if req>0 else None,'gross_fee_cr':gross,'capacity_fee_cr':payable,'capacity_deduction_cr':gross-payable,'capacity_shortfall_penalty_cr':penalty})
    fee=sum(r['capacity_fee_cr'] for r in rows)
    if x['capacity_payment_mode']=='annual_linear':
        req=sum(r['required_mwh'] for r in rows);deliv=sum(r['delivered_mwh'] for r in rows);fee=12*gross*min(1.,deliv/(req*target)) if req>0 else 0.
        for r in rows:r['capacity_fee_cr']=None;r['capacity_deduction_cr']=None
    return rows,fee,sum(r['capacity_shortfall_penalty_cr'] for r in rows)

def capacity_fee(x,e,i):return settlement(x,e,i)[1]
def capacity_penalty(x,e,i):return settlement(x,e,i)[2]
