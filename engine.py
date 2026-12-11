"""Independent, deterministic preliminary renewable-energy model. INR crore unless noted."""
from pathlib import Path
from client_data import generation_required
from standalone import is_storage, needs_prices, validate_project
import csv, io, json, math
import numpy as np
from scipy.optimize import brentq
from solutioning import dispatch, dispatch_blocks, COLUMNS
from native_defaults import DEFAULTS
from cost_register import validate_costs
from decision import validate_decision, target_flows, target_irr, funding_ok
from tender import DEFAULT_TENDER, validate_tender, masks, assess, structural, buy_green
from finance3 import NEW_DEFAULTS, validate_extra, financial, dated_npv
from battery import validate_battery, schedule as battery_schedule
from functools import lru_cache
from risk import validate_risk
from generation import resource_ledger, check_blocks, AUDIT_COLUMNS
from grid_limits import limits, with_effective_export, export_limited
try:
    from numba import njit
except ImportError:
    def njit(*args,**kwargs): return lambda f:f
ROOT=Path(__file__).resolve().parent
DEFAULTS["tender_rules"]=DEFAULT_TENDER
CR=1e7

DEFAULTS['radial_network']=None
DEFAULTS['environmental_markets']=None
DEFAULTS['business_vertical']='utility'
DEFAULTS['commercial_review_confirmed']=False

@lru_cache(maxsize=4)
def load_profile(text,n):
    f=io.StringIO(text); reader=csv.DictReader(f)
    if not reader.fieldnames or not {'wind_per_mw','solar_per_mwp'}<=set(reader.fieldnames): raise ValueError('Generation CSV must have wind_per_mw and solar_per_mwp columns (average MW per installed MW or MWp).')
    multi='operating_year' in reader.fieldnames
    # Optional explicit block IDs are one-based, resetting each operating year.
    # Legacy hour labels are retained as metadata, not silently treated as timestamps.
    values=[]
    for i,r in enumerate(reader):
        if 'block' in reader.fieldnames and float(r['block'])!=i%n+1:
            raise ValueError(f'Generation block sequence invalid at CSV row {i+2}; expected {i%n+1}.')
        values.append((float(r['wind_per_mw']),float(r['solar_per_mwp']),float(r['operating_year'])) if multi else (float(r['wind_per_mw']),float(r['solar_per_mwp'])))
    a=np.array(values,dtype=float)
    if 'operating_year' in reader.fieldnames:
        if not len(a) or len(a)%n or len(a)>25*n:raise ValueError('Multi-year generation requires complete years (1–25).')
        yy=a[:,2];expected=np.repeat(np.arange(1,len(a)//n+1),n)
        if not np.array_equal(yy,expected):raise ValueError('Multi-year CSV must be sorted by operating_year (1, 2, …), with complete sequential blocks.')
        a=a[:,:2].copy().reshape(-1,n,2)
    elif a.shape!=(n,2): raise ValueError(f'Expected {n:,} sequential generation rows, received {len(a):,}.')
    if not np.isfinite(a).all() or (a<0).any(): raise ValueError('Generation values must be finite and nonnegative.')
    a.setflags(write=False)
    return a

@lru_cache(maxsize=4)
def load_prices(text, start, years,unit='INR/kWh'):
    r=csv.DictReader(io.StringIO(text)); columns=[str(start+i) for i in range(years)]
    if not r.fieldnames or not set(columns)<=set(r.fieldnames): raise ValueError(f'Price CSV must include all calendar-year columns {start}–{start+years-1}. No automatic extrapolation.')
    rows=[]
    for i,row in enumerate(r):
        if 'block' in r.fieldnames and float(row['block'])!=i+1:raise ValueError(f'Price block sequence invalid at CSV row {i+2}.')
        rows.append([float(row[c]) for c in columns])
    a=np.array(rows,dtype=float)
    if a.shape[0] not in (8760,35040) or not np.isfinite(a).all(): raise ValueError('Prices must be finite, with 8,760 or 35,040 rows.')
    return a/(1000 if unit=='INR/MWh' else 1)

def market_prices(x,price_text=None):
    if x['price_mode']=='upload':
        if not price_text:raise ValueError('Upload a complete nominal power-price CSV.')
        a=load_prices(price_text,x['cod_year'],x['years'],x['price_unit'])
        from chronology import check
        check(price_text,len(a),x['strict_chronology'])
        return np.minimum(a,x["merchant_price_ceiling"]) if x.get("merchant_price_ceiling",0)>0 else a
    if x['price_mode']!='reference_curve':return None
    raise ValueError('Client edition does not contain a reference price curve. Select annual prices or upload a complete client nominal power-price CSV.')


def validate(raw):
    unknown=set(raw)-set(DEFAULTS)-{'demand_profile'}
    if unknown: raise ValueError('Unknown input fields: '+', '.join(sorted(unknown)))
    x={**DEFAULTS,**raw}
    if x['business_vertical'] not in ('utility','ci','vppa') or type(x['commercial_review_confirmed']) is not bool:raise ValueError('Invalid business vertical or commercial review confirmation.')
    if not isinstance(x['strict_chronology'],bool):raise ValueError('Strict chronology must be true or false.')
    if x['grid_limit_mode'] not in ('legacy','explicit') or x['evaluation_mode'] not in ('screening','credit_review'):raise ValueError('Invalid grid or evaluation mode.')
    if x['grid_limit_mode']=='explicit' and not all(k in raw for k in ('pss_mw','connectivity_mw')):raise ValueError('Enter both PSS and connectivity MW explicitly (zero means closed).')
    if x["battery_plan_mode"]!="legacy":x["replace_year"]=0
    if any(x[k] not in ('net_ac','gross') for k in ('solar_profile_basis','wind_profile_basis')):raise ValueError('Select net AC or gross generation basis.')
    if x['input_mode']!='summary':raise ValueError('Only native inputs are supported.')
    for k,v in DEFAULTS.items():
        if isinstance(v,(int,float)) and not isinstance(v,bool):
            try: x[k]=float(x[k])
            except Exception: raise ValueError(f'Invalid number: {k}')
            if not math.isfinite(x[k]): raise ValueError(f'Non-finite input: {k}')
    for k in ['years','cod_year','resolution','debt_years','moratorium','max_iterations','replace_year','accel_years','refinance_year','tax_holiday']:
        if x[k]!=int(x[k]): raise ValueError(f'{k} must be an integer')
        x[k]=int(x[k])
    if not 1<=x['years']<=25 or x['resolution'] not in (15,60): raise ValueError('Project life must be 1–25 years; resolution 15 or 60 minutes.')
    if not 0<=x['moratorium']<x['debt_years']<=40: raise ValueError('Debt tenor must exceed moratorium and be at most 40 years.')
    if x['debt_pct']>0 and x['debt_years']>x['years']: raise ValueError('Debt tenor cannot exceed project life.')
    for k in ['bid_mw','bess_hours','rte','tolerance']:
        if x[k]<=0: raise ValueError(f'{k} must be positive')
    for k in ['debt_pct','rte','dod','tax','solar_deg','wind_deg','bess_first_deg','bess_deg','aux_pct','book_dep','tax_dep','accel_dep','annual_cuf','initial_soc_pct','solar_gst','wind_gst','bess_gst']:
        if not 0<=x[k]<=100: raise ValueError(f'{k} must be between 0 and 100')
    for k in ['solar_mwp','wind_mw','bess_mwh','solar_cost','wind_cost','bess_cost','grid_cost','other_cost','tariff','penalty','interest','pre_interest','construction_months','solar_om','wind_om','bess_om','lease_per_mwp','fixed_om','insurance_pct','dsra_months','bg_fee','debt_fee','equity_fee','replace_cost','wc_days','charge_mw','discharge_mw','pss_mw','connectivity_mw']:
        if x[k]<0: raise ValueError(f'{k} must be nonnegative')
    if x['storage_strategy'] not in ('maximum_delivery','minimum_first') or x['efficiency_split'] not in ('symmetric','charge_only','discharge_only'): raise ValueError('Invalid battery dispatch or efficiency mode.')
    if x['discount_rate']<=-100 or x['target_irr']<=-100 or x['ppa_escalation']<=-100 or x['price_escalation']<=-100 or x['om_escalation']<=-100 or x['lease_escalation']<=-100 or not 0<=x['replace_decline']<=100: raise ValueError('Invalid discount, escalation or replacement decline rate.')
    if x['dispatch_mode'] not in ('scheduled','as_generated') or x['price_mode'] not in ('flat','annual','upload','reference_curve') or x['debt_style'] not in ('flat','annuity','sculpted') or x['dsra_mode'] not in ('BG','cash','none'): raise ValueError('Invalid calculation mode.')
    if x['merchant_price_ceiling']<0 or x['project_bg_amount_cr']<0 or not 0<=x['project_bg_margin_pct']<=100 or not 0<=x['project_bg_commission_pct']<=100:raise ValueError('Invalid market ceiling or project BG input.')
    for k in ('project_bg_issue_before_cod_months','project_bg_release_after_cod_months'):
        if x[k]!=int(x[k]) or not 0<=x[k]<=120:raise ValueError('Project BG months must be whole numbers from 0 to 120.')
        x[k]=int(x[k])
    if x['project_bg_amount_cr'] and not (x['project_bg_issue_before_cod_months']+x['project_bg_release_after_cod_months']):raise ValueError('Project BG requires a positive exposure period.')
    if x['project_bess_limit_mwh']<0 or (x['project_bess_limit_mwh']>0 and x['bess_mwh']>x['project_bess_limit_mwh']+1e-8):raise ValueError('Initial BESS exceeds the project MWh limit.')
    if x['bess_mwh']==0:x.update(charge_mw=0.,discharge_mw=0.,battery_plan_mode='none',replace_year=0,mmra_bess=False,battery_merchant_enabled=False,augmentation_schedule=[0.]*25)
    if not 1900<=x['cod_year']<=2200 or not 0<=x['replace_year']<=x['years']: raise ValueError('Invalid COD or replacement year.')
    if not 1<=x['max_iterations']<=100000: raise ValueError('Iteration limit must be 1–100,000.')
    for k,n in [('min_profile',24),('max_profile',24),('annual_min',x['years']),('annual_prices',x['years'])]:
        a=np.asarray(x[k],dtype=float)
        if len(a)<n or (k.endswith('profile') and len(a)!=n) or not np.isfinite(a).all(): raise ValueError(f'{k} requires {n} finite values.')
        if k!='annual_prices' and ((a<0).any() or (a>100).any()): raise ValueError(f'{k} requires percentages from 0 to 100.')
        x[k]=a.tolist()
    if any(a>b for a,b in zip(x['min_profile'],x['max_profile'])): raise ValueError('Hourly minimum cannot exceed maximum.')
    if x['target_dscr']<=0 or x['refinance_dscr']<=0:raise ValueError('DSCR targets must be positive.')
    if x['debt_sizing'] not in ('fixed','dscr_cap'):raise ValueError('Invalid debt sizing mode.')
    if x['debt_sizing']=='dscr_cap' and x['debt_style']!='sculpted':raise ValueError('DSCR debt sizing requires DSCR-sculpted repayment.')
    if x['refinance_enabled'] and not 1<=x['refinance_year']<x['debt_years']:raise ValueError('Refinance after at least one year and before maturity.')
    for k in ('refinance_rate','refinance_topup','refinance_fee','prepayment_fee','construction_insurance_pct','tax_holiday','merchant_charge','dsm_charge','transmission_charge','psm_charge'):
        if x[k]<0:raise ValueError(f'{k} must be nonnegative.')
    if x['penalty_mode'] not in ('block','hourly','monthly','annual') or x['annual_profile_mode'] not in ('fixed_hourly','yearly_scale','first_year_only'):raise ValueError('Invalid tender mode.')
    if x['degradation_timing'] not in ('start_year','end_year') or x['power_rating_basis'] not in ('nominal','usable') or x['generation_aux_basis'] not in ('all','none'):raise ValueError('Invalid storage or generation convention.')
    for k,n in [('monthly_cuf',12),('annual_max',x['years'])]:
        a=np.asarray(x[k],dtype=float)
        if len(a)<n or not np.isfinite(a).all() or (a<0).any() or (a>100).any():raise ValueError(f'Invalid {k}.')
        x[k]=a.tolist()
    if not 0<=x['replacement_pct']<=100:raise ValueError('Replacement percentage must be 0–100.')
    if raw.get('demand_profile') is not None:
        a=np.asarray(raw['demand_profile'],dtype=float); n=8760*60//x['resolution']
        if a.shape!=(n,2) or not np.isfinite(a).all() or (a<0).any() or (a[:,0]>a[:,1]).any() or (a[:,1]>x['bid_mw']+1e-8).any():raise ValueError('Demand CSV must contain sequential minimum and maximum MW for every block, 0 <= minimum <= maximum <= bid MW.')
        x['demand_profile']=a.tolist();x['dispatch_mode']='scheduled';x['annual_profile_mode']='fixed_hourly'
    if x['green_enabled'] and not raw.get('tender_rules',{}).get('enabled'):raise ValueError('Configure an enabled tender rule set for green purchases.')
    if x['curve_tail_mode'] not in ('reject','hold','escalate') or x['curve_tail_escalation']<=-100:raise ValueError('Invalid reference curve extension setting.')
    if x['solar_repower_year']:raise ValueError('Solar repowering is not yet implemented; disable it to calculate.')
    x["tender_rules"]=validate_tender(raw.get("tender_rules",DEFAULT_TENDER))
    from land import validate_land
    from network import validate_network
    x=validate_network(x)
    x=validate_project(x)
    x=validate_battery(x)
    from environmental import validate as validate_environmental
    return validate_environmental(validate_risk(validate_land(validate_decision(validate_extra(validate_costs(x))))))


def profile_for(x,text,n):
    if is_storage(x):return np.zeros((n,2),dtype=float)
    text=generation_required(text)
    from chronology import check
    check(text,n,x['strict_chronology'],multi=True)
    return load_profile(text,n)

def energy(x,profile,prices=None,details=True,detail_year=1):
    if details and not 1<=detail_year<=x['years']:raise ValueError('Audit year must be within the operating life.')
    pss_mw,connectivity_mw,contract_export_mw=limits(x)
    x=with_effective_export(x)  # local copy; keep source limits separate in saved assumptions
    n=profile.shape[-2];
    if x['solar_mwp']>0 and not np.any(profile[...,1]>0):raise ValueError('Solar capacity requires a nonzero client solar profile.')
    if x['wind_mw']>0 and not np.any(profile[...,0]>0):raise ValueError('Wind capacity requires a nonzero client wind profile.')
    if profile.ndim==3 and len(profile)!=x['years']:raise ValueError('Multi-year generation must cover every operating year; no implicit repetition.')
    for j,k in enumerate(('wind_profile_basis','solar_profile_basis')):
        if x[k]=='net_ac' and np.any(profile[...,j]>1+1e-7):raise ValueError('Net AC profile exceeds reference nameplate: verify data normalization.')
    dt=x['resolution']/60; steps=int(1/dt); soc=0.; results=[]; sample=None; full=None
    if n!=8760*steps: raise ValueError('Generation row count does not match selected resolution.')
    if x['dispatch_mode']=='as_generated':
        low=np.zeros(n); high=np.full(n,x['bid_mw']*dt)
    else:
        idx=np.arange(n)//steps%24
        low=np.asarray(x['min_profile'])[idx]*x['bid_mw']*dt/100
        high=np.asarray(x['max_profile'])[idx]*x['bid_mw']*dt/100
    if x.get('demand_profile') is not None:
        demand=np.asarray(x['demand_profile']);low=demand[:,0]*dt;high=demand[:,1]*dt
    base_low,base_high=low.copy(),high.copy()
    t=x["tender_rules"]; active=t["enabled"]; month,peak=masks(t,n,steps) if active else (None,None)
    if active and t['daily_hours']:
        # Contracted full demand, not the monthly tolerance, drives dispatch.
        base_low=base_high=np.where(peak,x['bid_mw']*dt,0.)
    from battery import VintagePlan, engineering_limits
    storage_plan=VintagePlan(x)
    from environmental import Ledger
    environment=Ledger(x['environmental_markets']) if x.get('environmental_markets') is not None else None
    for y in range(x['years']):
        low,high=base_low.copy(),base_high.copy()
        if x['dispatch_mode']=='scheduled' and x['annual_profile_mode']=='yearly_scale':
            low=low*x['annual_min'][y]/max(x['annual_min'][0],1e-12);high=high*x['annual_max'][y]/max(x['annual_max'][0],1e-12);low=np.minimum(low,high)
        bp=storage_plan.step(y);resource=profile[y] if profile.ndim==3 else profile;bh=bp['battery_health']/100
        if x.get('project_bess_limit_mwh',0)>0 and bp['battery_nameplate_mwh']>x['project_bess_limit_mwh']+1e-8:raise ValueError(f"Year {y+1}: installed battery nameplate exceeds the project MWh limit. Revise augmentation.")
        cap,charge_mw,discharge_mw,ec,ed=engineering_limits(x,bp)
        dc_budget=storage_plan.throughput_budget();ac_budget=dc_budget*ed
        gen,resource_flows=resource_ledger(x,resource,y,dt)
        original_low=low.copy(); contractual_high=high.copy()
        high=np.minimum(high,x['bid_mw']*dt);low=np.minimum(low,high)
        if export_limited(t):
            high=np.minimum(high,t['export_mw']*dt); low=np.minimum(low,high)
        if y==0: soc=cap*x['initial_soc_pct']/100
        prior_soc=soc; retirement_loss=prior_soc*bp['battery_retired_soc_fraction']; opening=min(prior_soc-retirement_loss,cap); capacity_loss=max(0.,prior_soc-opening)
        if prices is not None:
            p=prices[:,y]
            if len(p)==8760 and n==35040: p=np.repeat(p,4)
            if len(p)==35040 and n==8760: p=p.reshape(-1,4).mean(1) # time-weighted hourly price
        else:
            p=x['annual_prices'][y] if x['price_mode']=='annual' else x['merchant_tariff']*(1+x['price_escalation']/100)**y
        if x.get("merchant_price_ceiling",0)>0:p=np.minimum(p,x["merchant_price_ceiling"])
        dispatch_price=p
        if environment is not None:
            from environmental import dispatch_value
            dispatch_price=dispatch_value(x['environmental_markets'],p,y,steps,n)
        ppa_cap=None
        if x['solar_cuf_cap']:
            # Standalone as-generated solar: take maximum permissible PPA CUF, allocating
            # PPA energy to the lowest merchant opportunity cost blocks if contract permits.
            ppa_cap=x['bid_mw']*8760*x['annual_max'][y]/100
            avail=np.minimum(gen,high);order=np.argsort(np.broadcast_to(p,(n,)),kind='stable') if x['merchant_enabled'] else np.arange(n)
            room=avail[order];allocation=np.maximum(0.,np.minimum(room,ppa_cap-(np.cumsum(room)-room)))
            high=np.zeros(n);high[order]=allocation
        annual_required=max(contractual_high.sum()*x['annual_min'][y]/100 if x['dispatch_mode']=='scheduled' and x['annual_profile_mode']=='fixed_hourly' else original_low.sum() if x['dispatch_mode']=='scheduled' else 0,x['bid_mw']*8760*x['annual_cuf']/100)
        if x['dispatch_mode']=='scheduled' and x['penalty_mode'] in ('block','hourly'):annual_required=max(annual_required,float(original_low.sum())) if x.get('demand_profile') is None else max(float(original_low.sum()),x['bid_mw']*8760*x['annual_cuf']/100)
        imported=np.zeros(n); charge_rates=np.zeros(n); import_bounds=np.zeros(n)
        chosen_policy='priority';market_discharge=np.zeros(n);economic_purchase=None;economic_sale=None
        if is_storage(x) and x['standalone_merchant']:
            from merchant_storage import dispatch as merchant_dispatch
            out,imported,charge_rates,import_bounds,market_discharge=merchant_dispatch(x,n,cap,charge_mw,discharge_mw,ec,ed,dt,opening,p,y,ac_budget)
            economic_sale=market_discharge.copy();soc=float(out[-1,4]);chosen_policy='merchant_storage_window_lp'
        elif is_storage(x):
            from standalone import dispatch as storage_dispatch
            out,imported,charge_rates,import_bounds=storage_dispatch(x,original_low,contractual_high,high,cap,charge_mw,discharge_mw,ec,ed,dt,opening,p,y,ac_budget)
            soc=float(out[-1,4]);chosen_policy='standalone_assured_lp'
        else:
            out,soc=dispatch_blocks(gen,low,high,cap,charge_mw,discharge_mw,ec,ed,dt,opening,x['storage_strategy']=='minimum_first' and x['dispatch_mode']=='scheduled',ac_budget)
        if not is_storage(x) and x['dispatch_policy']!='priority':
            from economic import select_dispatch
            out,market_discharge,economic_purchase,economic_sale,chosen_policy=select_dispatch(x,gen,low,high,original_low,cap,charge_mw,discharge_mw,ec,ed,dt,opening,dispatch_price,month,peak,y,out,ac_budget,annual_required)
            soc=float(out[-1,4])
        g,deliv,short,excess,_,charge,discharge=out[:,:7].sum(axis=0)
        direct=float(out[:,8].sum()); storage_loss=float(out[:,11].sum())
        balance_error=float(g+imported.sum()+prior_soc-deliv-excess-soc-storage_loss-capacity_loss)
        if abs(balance_error)>1e-5*max(1.,g): raise ValueError('Energy balance failed; review input profiles.')
        if x['penalty_mode']=='block':
            short=float(np.maximum(0,original_low-out[:,1]).sum())
        if x['penalty_mode']=='hourly':
            short=float(np.maximum(0,original_low.reshape(-1,steps).sum(1)-out[:,1].reshape(-1,steps).sum(1)).sum())
        elif x['penalty_mode']=='monthly':
            boundaries=np.cumsum([0,31,28,31,30,31,30,31,31,30,31,30,31])*24*steps
            monthly_required=[x['bid_mw']*(b-a)*dt*x['monthly_cuf'][m]/100 for m,(a,b) in enumerate(zip(boundaries[:-1],boundaries[1:]))]; annual_required=sum(monthly_required)
            short=sum(max(0,monthly_required[m]-out[a:b,1].sum()) for m,(a,b) in enumerate(zip(boundaries[:-1],boundaries[1:])))
        elif x['penalty_mode']=='annual':
            annual_required=x['bid_mw']*8760*x['annual_cuf']/100;short=max(0,annual_required-deliv)
        shortfall=max(short,annual_required-deliv,0.) if x['penalty_mode'] in ('hourly','block') else short
        purchased=np.zeros(n); assessments=[]; tech=[]; purchase_cost=0.;buy_rate=np.zeros(n)
        if active:
            buy_rate=np.broadcast_to(np.asarray(p if t['green_price_source']=='market' else t['green_price']*(1+t['green_escalation']/100)**y,dtype=float),(n,)).copy()+t['green_purchase_adder']
            purchased=economic_purchase if economic_purchase is not None else buy_green(t,out[:,1],original_low,x['bid_mw'],dt,buy_rate,month)
            purchase_cost=float(np.sum(purchased*buy_rate))/10000
            # Dispatch audit remains physical renewable-only; commercial delivery includes bilateral purchases.
            delivered=out[:,1]+purchased
            assessments=assess(t,delivered,original_low,x['bid_mw'],dt,month,peak)
            tech=structural(x,t)
            deliv=float(delivered.sum())
            # Legacy annual diagnostics remain available; optimiser uses each hard rule independently.
            shortfall=float(max((a['shortfall_mwh'] for a in assessments),default=0.))
            annual_required=float(max((a['required_mwh'] for a in assessments),default=0.))
            if t['daily_hours']:
                annual_required=float(original_low.sum());shortfall=float(np.maximum(original_low-delivered,0).sum())
        if is_storage(x):
            annual_required=float(original_low.sum());shortfall=float(np.maximum(original_low-out[:,1],0).sum());short=shortfall
        # The realised tariff is volume-weighted, not the input market price.
        # A negligible quantity is treated as zero to avoid numerical noise.
        sell=out[:,3].copy()
        if export_limited(t):sell=np.minimum(sell,np.maximum(0,t['export_mw']*dt-out[:,1]-purchased))
        if active and t['merchant_daily_guard']:
            # Conservative: no merchant sales on either calendar or noon-to-noon shortfall days.
            deficit=np.maximum(original_low-out[:,1]-purchased,0)
            for ids in (np.arange(n)//(24*steps),(np.arange(n)+12*steps)//(24*steps)):
                bad=np.bincount(ids,weights=deficit)>1e-6
                sell[bad[ids]]=0.
            sell[peak]=0.
        sell=np.where(np.asarray(dispatch_price)>x['merchant_charge'],sell,0.)
        if economic_sale is not None:sell=economic_sale
        sell=sell if x['merchant_enabled'] else np.zeros(n)
        audit,metrics=check_blocks(out,resource_flows,original_low,purchased,sell,market_discharge,charge_mw,discharge_mw,ec,ed,dt,t['export_mw'],y+1,pss_mw,connectivity_mw,contract_export_mw,explicit_grid=x['grid_limit_mode']=='explicit',charging_import=imported,charging_rate=charge_rates,import_bound=import_bounds)
        if active:
            if purchased.sum()>original_low.sum()*t['green_purchase_pct']/100+1e-5:raise ValueError('Annual green purchase budget exceeded.')
            if t['green_purchase_mw']>0 and purchased.max()>t['green_purchase_mw']*dt+1e-6:raise ValueError('Green purchase MW limit exceeded.')
        sold=float(sell.sum()) if sell.sum()>1e-9 else 0.0
        merchant=float(np.sum(sell*p)*1000/CR) if sold>0 else 0.0
        realised_tariff=merchant*CR/(sold*1000) if sold>0 else None
        results.append(dict(year=y+1,calendar_year=x['cod_year']+y,generation_mwh=float(g),supplied_mwh=float(deliv),shortfall_mwh=float(shortfall),excess_mwh=float(excess),sold_mwh=sold,realised_excess_tariff=realised_tariff,charge_mwh=float(charge),discharge_mwh=float(discharge),loss_mwh=storage_loss,capacity_loss_mwh=capacity_loss,opening_soc_mwh=float(opening),direct_ppa_mwh=direct,curtailed_mwh=float(excess-sold),usable_capacity_mwh=float(cap),charge_limit_mw=float(charge_mw),discharge_limit_mw=float(discharge_mw),charge_blocks=int(np.count_nonzero(out[:,5]>1e-9)),discharge_blocks=int(np.count_nonzero(out[:,6]>1e-9)),block_shortfall_mwh=float(short),annual_shortfall_mwh=float(max(0.,annual_required-deliv)),energy_balance_error_mwh=balance_error,merchant_revenue=merchant,required_mwh=float(annual_required),battery_health=float(bh*100),closing_soc=float(soc)))
        results[-1].update(metrics)
        results[-1].update(charging_import_mwh=float(imported.sum()),charging_energy_cost=float(np.sum(imported*charge_rates))/10000,charging_realised_tariff=float(np.sum(imported*charge_rates)/imported.sum()) if imported.sum()>1e-9 else None,charging_import_peak_mw=float(imported.max()/dt),charging_source=x['charging_source'] if is_storage(x) else None)
        from monthly_ops import ledger
        results[-1]['monthly_operating_energy']=ledger(x,y,steps,gen,original_low,out[:,1],purchased,sell,imported,p,buy_rate,charge_rates)
        if environment is not None:
            if np.any(imported>1e-8) or np.any(purchased>1e-8):raise ValueError("Environmental provenance requires exclusively renewable charging and no purchased power.")
            env=environment.year(y,sell,p,steps);results[-1].update(env)
            from environmental import FIELDS
            for m,a in zip(results[-1]['monthly_operating_energy'],env['environmental_monthly']):m.update({k:a[k] for k in FIELDS})
        if is_storage(x):
            from standalone import monthly_ledger
            results[-1]['standalone_monthly_energy']=monthly_ledger(original_low,out[:,1],imported,charge_rates,steps)
        results[-1].update(net_solar_cuf_pct=100*metrics['net_solar_mwh']/(8760*x['solar_mwp']) if x['solar_mwp'] else None,net_wind_cuf_pct=100*metrics['net_wind_mwh']/(8760*x['wind_mw']) if x['wind_mw'] else None,resource_to_bus_loss_mwh=float(resource_flows[:,:2].sum()-g))
        results[-1].update(ppa_cuf_pct=float(deliv/(x['bid_mw']*8760)*100),ppa_cap_mwh=ppa_cap)
        results[-1].update(bp,dispatch_policy_used=chosen_policy,battery_merchant_mwh=float(market_discharge.sum()),battery_equivalent_cycles=float(discharge/(ed*cap)) if cap>0 else 0.)
        if discharge>ac_budget+1e-5:raise ValueError('Battery warranty throughput budget exceeded.')
        results[-1]['battery_dc_discharge_budget_mwh']=dc_budget if math.isfinite(dc_budget) else None
        results[-1].update(battery_retirement_soc_loss_mwh=retirement_loss,battery_charge_efficiency_pct=ec*100,battery_discharge_efficiency_pct=ed*100,battery_actual_rte_pct=ec*ed*100,battery_dc_discharge_mwh=float(discharge/ed),battery_reserve_mwh=bp['battery_effective_mwh']*x['battery_soc_reserve_pct']/100)
        results[-1]['battery_nameplate_efc']=float(discharge/(ed*bp['battery_nameplate_mwh'])) if bp['battery_nameplate_mwh']>0 else 0.
        storage_plan.record_throughput(discharge/ed)
        results[-1]['battery_max_cohort_efc_end']=max((v[2] for v in storage_plan.vintages),default=0.)
        results[-1]['battery_efc_retirement_due']=bool(x['battery_retirement_efc'] and results[-1]['battery_max_cohort_efc_end']>=x['battery_retirement_efc']-1e-7)
        if active:results[-1].update(tender_assessments=assessments,tender_technical=tech,tender_pass=all(a['passed'] for a in assessments if a['hard']) and all(a['passed'] for a in tech),green_purchase_mwh=float(purchased.sum()),green_purchase_cost=purchase_cost,green_realised_tariff=purchase_cost*10000/float(purchased.sum()) if purchased.sum()>1e-9 else None,market_mean_tariff=float(np.mean(p)),renewable_delivery_mwh=float(out[:,1].sum()),tender_confirmed=t['confirmed'])
        if y+1==detail_year and details:
            effective_sale=sell if x['merchant_enabled'] else np.zeros(n)
            full=np.column_stack([out,purchased,effective_sale,out[:,1]+purchased,np.broadcast_to(p,(n,)),market_discharge,audit]).tolist(); sample=full[:7*24*steps]
    if active:
        # Conservative lender screening, separate from literal legal default determination.
        previous=False
        for e in results:
            monthly=[r for r in e['tender_assessments'] if r['period']=='monthly' and r['scope']=='peak']
            failures=max((r['failed_periods'] for r in monthly),default=0)
            e['penalty_months']=failures
            e['repeat_shortfall_risk']=bool(previous and failures>0)
            previous=failures>0
            e['tender_screen_pass']=e['tender_pass']
            if t['allow_penalty_screen']:
                soft=[r for r in e['tender_assessments'] if r['period']=='monthly' and r['scope']=='peak']
                other=[r for r in e['tender_assessments'] if r['hard'] and r not in soft]
                e['tender_screen_pass']=all(r['passed'] for r in other) and all(r['passed'] for r in e['tender_technical']) and failures<=t['max_penalty_months'] and all(r['worst_period_shortfall_pct']<=t['max_penalty_deficit_pct']+1e-8 for r in soft) and not e['repeat_shortfall_risk']
    if is_storage(x) and active:
        for e in results:
            e['tender_pass']=bool(e['tender_pass'] and e['shortfall_mwh']<=1e-5)
            e['tender_screen_pass']=bool(e['tender_screen_pass'] and e['shortfall_mwh']<=1e-5)
    return results,sample,full

def irr(cf):
    def npv(r):return sum(v/(1+r)**i for i,v in enumerate(cf))
    # Report only unique roots in a broad, finite range; avoid silently selecting one of multiple IRRs.
    grid=np.concatenate((np.linspace(-.95,0,60),np.geomspace(1.00001,101,150)-1)); roots=[]
    for a,b in zip(grid[:-1],grid[1:]):
        fa,fb=npv(a),npv(b)
        if fa*fb<0:
            root=brentq(npv,a,b)
            if not roots or abs(root-roots[-1])>1e-7:roots.append(root)
        elif fa==0 and (not roots or abs(a-roots[-1])>1e-7):roots.append(a)
    return roots[0]*100 if len(roots)==1 else None

def solve(raw,generation=None,price_text=None,optimise=False):
    x=validate(raw); n=35040 if x['resolution']==15 else 8760
    profile=profile_for(x,generation,n)
    prices=market_prices(x,price_text) if needs_prices(x) else None
    en,sample,full=energy(x,profile,prices)
    if optimise:
        if x.get('environmental_markets') is not None:raise ValueError('Use the environmental markets strike-price workbench for VPPA pricing.')
        from reverse_solver import reverse
        q=reverse(raw,generation,price_text,{'mode':'capacity_fee' if is_storage(x) and x['tariff']==0 else 'tariff'})
        if not q.get('candidate'):
            if q['status']=='tender_infeasible':raise ValueError('Tariff cannot fix a hard tender constraint. Change capacities or dispatch first.')
            raise ValueError(q['message'])
        x=validate(q['selected_inputs']);en,sample,full=energy(x,profile,prices)
    result=financial(x,en)
    from reconciliation import reconcile
    result['reconciliation']=reconcile(x,en,result)
    if is_storage(x):
        result['summary'].update(project_type='standalone_bess',capacity_fee_lakh_mw_month=x['capacity_fee_lakh_mw_month'],lifetime_charging_import_mwh=sum(e['charging_import_mwh'] for e in en),lifetime_charging_cost_cr=sum(e['charging_energy_cost'] for e in en),lifetime_capacity_fee_revenue_cr=sum(e['capacity_fee_revenue'] for e in result['annual']))
    result['summary']['target_npv']=dated_npv(target_flows(x,result),result['cashflow_dates'],x['target_irr']/100) if result['summary']['equity_npv'] is not None else None; result['summary']['target_return_pct']=x['target_irr']; result['summary']['target_dscr']=x['target_dscr']; result['summary']['irr_note']='Dated XIRR shown only if a unique sign-changing root is found in -95% to 10,000%; developer IRR/NPV suppressed if debt remains at maturity.';result['input_mode']=x['input_mode'];result['effective_inputs']={k:v for k,v in x.items() if k!='demand_profile'}; result['dispatch_sample']=sample;result['dispatch_year_one']=full;result['dispatch_columns']=COLUMNS+['green_purchase_mwh','merchant_sale_mwh','total_ppa_delivery_mwh','market_price_inr_per_kwh','battery_merchant_discharge_mwh']+AUDIT_COLUMNS;result['storage_strategy']=x['storage_strategy'];result['resolution']=x['resolution'];result['optimised']=optimise
    result['dispatch_optimisation_note']='Reverse tariff search re-evaluates dispatch at candidate tariffs. Capacity search also re-evaluates dispatch and finance at each trial tariff. Cycling value is a dispatch shadow cost, not a separately invoiced cash expense.' if x['dispatch_policy']!='priority' else 'Priority dispatch.'
    result['profile_diagnostics']={'strict_chronology':x['strict_chronology'],'solar_cuf_pct':float(profile[...,1].mean()*100),'wind_cuf_pct':float(profile[...,0].mean()*100),'solar_above_nameplate_blocks':int((profile[...,1]>1+1e-8).sum()),'wind_above_nameplate_blocks':int((profile[...,0]>1+1e-8).sum()),'resource_note':'Client-provided resource only; hourly comparison averages the uploaded 15-minute factors. Resource factors above 1 are clipped at nameplate after degradation, before availability.','calendar_note':'User-supplied separate 365-day profile per operating year (not leap-year aligned).' if profile.ndim==3 else 'Repeated 365-day representative resource year; not a dated leap-year or multi-weather-year forecast.'}
    import hashlib
    def digest(v):return hashlib.sha256(v.encode('utf-8')).hexdigest() if isinstance(v,str) else None
    result['run_provenance']={'engine_version':'3.0.1','assumptions_sha256':digest(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False)),'generation_sha256':digest(generation) if not is_storage(x) else None,'price_sha256':digest(price_text) if needs_prices(x) and x['price_mode']=='upload' else None,'resolution_minutes':x['resolution'],'dispatch_mode':x['dispatch_policy']}
    from project_bg import attach_bg
    attach_bg(x,result)
    return result
