"""Client-defined C&I open access energy accounting. No jurisdiction-specific defaults.
All energy is MWh, power MW, cash INR crore; source-slot bank balances are net of banking loss.
Chronological, direct-first dispatch; no borrowing against future deposits.
"""
import csv, io, math
import numpy as np
SLOTS=('Peak 1','Off-peak 1','Peak 2','Off-peak 2')
MATRIX=[[True,True,False,True],[False,True,False,True],[False,True,True,True],[False,True,False,True]]
HOURS=[3]*6+[0]*4+[1]*8+[2]*4+[3]*2
DAYS=[31,28,31,30,31,30,31,31,30,31,30,31]

def num(v,label,lo=0,hi=1e12):
    if isinstance(v,bool):raise ValueError(f'{label}: enter a number.')
    v=float(v)
    if not math.isfinite(v) or not lo<=v<=hi:raise ValueError(f'{label}: expected {lo} to {hi}.')
    return v

def vector(raw,n,label):
    a=np.asarray(raw,dtype=float)
    if a.shape!=(n,) or not np.isfinite(a).all() or np.any(a<0):raise ValueError(f'{label}: requires {n} finite nonnegative values.')
    return a

def demand_values(text):
    rows=list(csv.reader(io.StringIO(text.lstrip('\ufeff'))))
    rows=[r for r in rows if any(c.strip() for c in r)]
    if not rows:raise ValueError('Demand data is empty.')
    if rows[0][0].strip().lower() in ('value','demand','mw','mwh','kwh','kw','block','day','month','hour','index'):
        header=[s.strip().lower() for s in rows.pop(0)]; indexed=len(header)==2 and header[0] in ('block','day','month','hour','index')
        if not indexed and len(header)!=1:raise ValueError('Use value or index,value CSV header.')
    else:indexed=len(rows[0])==2
    vals=[]
    for i,r in enumerate(rows):
        if indexed:
            if len(r)!=2 or float(r[0])!=i+1:raise ValueError('Demand indices must be consecutive and start at 1.')
            vals.append(float(r[1]))
        else:
            if len(r)!=1:raise ValueError('Use a single column or sequential index,value.')
            vals.append(float(r[0]))
    return vals

def expand_demand(values,mode,unit,resolution,shape=None):
    steps=60//resolution;n=8760*steps;dt=1/steps
    count={'typical_day':24,'hourly':8760,'quarter_hour':35040,'daily':365,'monthly':12}.get(mode)
    if count is None:raise ValueError('Invalid demand frequency.')
    a=vector(values,count,'Demand')
    if mode in ('daily','monthly'):
        if unit not in ('MWh','kWh'):raise ValueError('Daily/monthly totals must be MWh or kWh.')
        if unit=='kWh':a=a/1000
        if mode=='monthly':a=np.repeat(a/np.asarray(DAYS),DAYS)
        weights=vector([1]*24 if shape is None else shape,24,'Hourly demand shape')
        if weights.sum()<=0:raise ValueError('Demand shape must have positive total weight.')
        return (a[:,None]*np.repeat(weights/weights.sum()/steps,steps)).ravel()
    native_dt=.25 if mode=='quarter_hour' else 1.
    if unit not in ('MW','kW','MWh','kWh'):raise ValueError('Invalid demand unit.')
    a=a/(1000 if unit in ('kW','kWh') else 1)*(native_dt if unit in ('MW','kW') else 1)
    if mode=='typical_day':a=np.tile(a,365)
    if mode=='quarter_hour' and steps==1:return a.reshape(-1,4).sum(1)
    if mode!='quarter_hour' and steps==4:return np.repeat(a/4,4)
    return a

def config(raw):
    r=raw or {}; h=r.get('hour_slots',HOURS); m=r.get('matrix',MATRIX)
    if not isinstance(h,list) or len(h)!=24 or any(type(v)!=int or v not in range(4) for v in h) or set(h)!=set(range(4)):raise ValueError('Assign every hour to one of four slots; each slot must occur.')
    if not isinstance(m,list) or len(m)!=4 or any(not isinstance(row,list) or len(row)!=4 or any(type(v)!=bool for v in row) for row in m):raise ValueError('Banking matrix must contain 4×4 true/false entries.')
    period=r.get('period','monthly'); basis=r.get('cap_basis','demand'); expiry=r.get('expiry','lapse')
    if period not in ('daily','weekly','monthly','yearly') or basis not in ('demand','generation') or expiry not in ('lapse','cash'):raise ValueError('Invalid banking period, cap basis or settlement rule.')
    enabled=r.get('enabled',True)
    if type(enabled)!=bool:raise ValueError('Banking enabled must be boolean.')
    # Blank absolute limits mean unlimited. Explicit zero prohibits that activity.
    q=dict(enabled=enabled,hour_slots=h,matrix=m,period=period,cap_basis=basis,expiry=expiry)
    q["direct_allocation"]=r.get("direct_allocation","mandatory")
    if q["direct_allocation"] not in ("mandatory","discretionary"):raise ValueError("Invalid direct allocation rule.")
    q["physical_strategy"]=r.get("physical_strategy","storage_first")
    if q["physical_strategy"] not in ("storage_first","joint"):raise ValueError("Invalid physical storage strategy.")
    q["banking_strategy"]=r.get("banking_strategy","optimal_volume")
    if q["banking_strategy"] not in ("optimal_volume","optimal_savings","greedy"):raise ValueError("Invalid banking strategy.")
    for k,default in [('cap_mwh',None),('balance_cap_mwh',None),('deposit_mw',None),('withdraw_mw',None),('oa_draw_mw',None)]:
        v=r.get(k,default);q[k]=None if v is None or v=='' else num(v,k)
    for k,d,hi in [('cap_pct',100,100),('loss_pct',0,100),('wheeling_loss_pct',0,100),('demand_growth_pct',0,100),('bank_charge',0,1000),('oa_charge',0,1000),('ppa_tariff',4,1000),('surplus_rate',0,1000),('settlement_rate',0,1000)]:q[k]=num(r.get(k,d),k,-99 if k=='demand_growth_pct' else 0,hi)
    q['grid_rates']=vector(r.get('grid_rates',[8]*4),4,'Grid rates').tolist()
    return q

def periods(n,steps,period):
    days=np.arange(n)//(24*steps)
    if period=='daily':return days
    if period=='weekly':return days//7
    if period=='monthly':return np.repeat(np.arange(12),np.asarray(DAYS)*24*steps)
    return np.zeros(n,dtype=int)

FLOW=['generation_mwh','injection_mwh','plant_curtailment_mwh','wheeling_loss_mwh','demand_mwh','direct_mwh','deposit_mwh','bank_loss_mwh','withdraw_mwh','grid_mwh','surplus_mwh','expiry_mwh','opening_bank_mwh','closing_bank_mwh','consumer_baseline_cr','consumer_ppa_cr','consumer_grid_cr','oa_charge_cr','bank_charge_cr','consumer_savings_cr','developer_ppa_revenue_cr','developer_surplus_revenue_cr','developer_settlement_revenue_cr']

def account(gen,demand,resolution,export_mw,raw,detail=True,plan_override=None):
    q=config(raw);steps=60//resolution;dt=1/steps;n=8760*steps
    gen=vector(gen,n,'Available generation');demand=vector(demand,n,'Consumer demand');export_mw=num(export_mw,'Export MW')
    slot=np.asarray(q['hour_slots'])[np.arange(n)//steps%24];pid=periods(n,steps,q['period']);month=periods(n,steps,'monthly')
    inj=np.minimum(gen,export_mw*dt);after=inj*(1-q['wheeling_loss_pct']/100)
    basis=demand if q['cap_basis']=='demand' else after
    caps=np.bincount(pid,weights=basis)*q['cap_pct']/100
    if q['cap_mwh'] is not None:caps=np.minimum(caps,q['cap_mwh'])
    def lim(k,mw=False):return float('inf') if q[k] is None else q[k]*(dt if mw else 1)
    balance=np.zeros(4);added=0.;out=np.zeros((n,len(FLOW)));slots_out=np.zeros((n,12)); maxerr=0.; used=0.; matrix=np.asarray(q['matrix'],dtype=bool)
    eligible=[[int(j) for j in sorted(np.flatnonzero(matrix[:,s]),key=lambda j:(sum(matrix[j]),j!=s,j))] for s in range(4)]
    settlements=[]
    plan=plan_override
    optional=None
    if q["direct_allocation"]=="discretionary":
        if plan_override is not None or q["banking_strategy"]!="optimal_savings":raise ValueError("Discretionary banking requires savings optimisation without physical storage.")
        from ci_discretionary import plan as discretionary_plan
        optional=discretionary_plan(after,demand,slot,pid,caps,q,dt);plan=optional[:,1:]
    if plan is None and q["banking_strategy"]!="greedy":
        from ci_optimise import plan_banking
        plan=plan_banking(after,demand,slot,pid,caps,q,dt)
    for i in range(n):
        s=int(slot[i]);p=int(pid[i]);opening=float(balance.sum());draw_limit=lim('oa_draw_mw',True)
        direct=float(optional[i,0]) if optional is not None else min(after[i],demand[i],draw_limit);need=min(demand[i]-direct,draw_limit-direct,lim('withdraw_mw',True));withdraw=0.
        by_source=np.zeros(4)
        if plan is not None:
            by_source=np.minimum(balance,plan[i,1:]);balance-=by_source;withdraw=float(by_source.sum())
        elif q['enabled']:
            for j in eligible[s]:
                use=min(balance[j],need);balance[j]-=use;need-=use;withdraw+=use;by_source[j]=use
        surplus=max(0.,after[i]-direct);dep=0.;loss=0.
        # Never simultaneously deposit and withdraw: excess in the same block is not eligible for a second draw.
        if q['enabled'] and withdraw<=1e-10:
            retention=1-q['loss_pct']/100
            room=max(0.,lim('balance_cap_mwh')-float(balance.sum()))
            dep=min(surplus,lim('deposit_mw',True),max(0.,caps[p]-added),room/retention if retention>0 else float('inf')) if retention>0 else 0.
            if plan is not None:dep=min(dep,plan[i,0])
            loss=dep*q['loss_pct']/100;balance[s]+=dep-loss;added+=dep
        if (plan_override is not None or optional is not None) and (abs(dep-plan[i,0])>1e-6 or np.max(np.abs(by_source-plan[i,1:]))>1e-6):raise ValueError(f'Joint banking plan mismatch at block {i+1}.')
        surplus-=dep;grid=max(0.,demand[i]-direct-withdraw);expiry=0.;end=i==n-1 or pid[i+1]!=p
        before_expiry=balance.copy();expired=np.zeros(4)
        if end:
            expired=balance.copy();expiry=float(expired.sum());settlements.append({'period':p+1,'end_block':i+1,'deposit_cap_mwh':float(caps[p]),'gross_deposit_mwh':added,'expired_mwh':expiry,'settlement_revenue_cr':expiry*q['settlement_rate']/10000 if q['expiry']=='cash' else 0.,**{f'expired_slot_{j+1}_mwh':float(expired[j]) for j in range(4)}});balance[:]=0;added=0.
        close=float(balance.sum());delivered=direct+withdraw;baseline=demand[i]*q['grid_rates'][s]/10000;ppa=delivered*q['ppa_tariff']/10000;grid_cost=grid*q['grid_rates'][s]/10000;oa=delivered*q['oa_charge']/10000;bc=dep*q['bank_charge']/10000
        out[i]=[gen[i],inj[i],gen[i]-inj[i],inj[i]-after[i],demand[i],direct,dep,loss,withdraw,grid,surplus,expiry,opening,close,baseline,ppa,grid_cost,oa,bc,baseline-ppa-grid_cost-oa-bc,ppa,surplus*q['surplus_rate']/10000,expiry*q['settlement_rate']/10000 if q['expiry']=='cash' else 0.]
        slots_out[i]=np.r_[by_source,balance,expired]
        err=max(abs(gen[i]-(gen[i]-inj[i])-(inj[i]-after[i])-direct-dep-surplus),abs(opening+dep-loss-withdraw-expiry-close),abs(demand[i]-direct-withdraw-grid));maxerr=max(maxerr,err)
        tol=1e-7+1e-9*max(gen[i],demand[i],opening,1.)
        if err>tol or min(balance)<-tol or added>caps[p]+tol or np.any(by_source[~matrix[:,s]]>tol) or inj[i]>export_mw*dt+tol or before_expiry.sum()>lim('balance_cap_mwh')+tol or dep>lim('deposit_mw',True)+tol or withdraw>lim('withdraw_mw',True)+tol or delivered>draw_limit+tol:raise ValueError(f'C&I reconciliation failed at block {i+1}.')
    def aggregate(idx):
        z=out[idx];v={k:float(z[:,j].sum()) for j,k in enumerate(FLOW) if k not in ('opening_bank_mwh','closing_bank_mwh')};v.update(opening_bank_mwh=float(z[0,12]),closing_bank_mwh=float(z[-1,13]),renewable_delivery_mwh=v['direct_mwh']+v['withdraw_mwh'],consumer_total_cost_cr=v['consumer_ppa_cr']+v['consumer_grid_cr']+v['oa_charge_cr']+v['bank_charge_cr'],developer_gross_revenue_cr=v['developer_ppa_revenue_cr']+v['developer_surplus_revenue_cr']+v['developer_settlement_revenue_cr']);v['renewable_share_pct']=100*v['renewable_delivery_mwh']/v['demand_mwh'] if v['demand_mwh'] else None;return v
    summary=aggregate(slice(None));summary.update(max_block_error_mwh=maxerr,max_export_mw=float(inj.max()/dt),blocks=n,bank_deposit_limit_total_mwh=float(caps.sum()) if q['enabled'] else 0.)
    monthly=[dict(month=j+1,**aggregate(month==j)) for j in range(12)]
    by_slot=[dict(slot=SLOTS[j],demand_mwh=float(demand[slot==j].sum()),deposit_mwh=float(out[slot==j,6].sum()),withdraw_mwh=float(out[slot==j,8].sum()),grid_mwh=float(out[slot==j,9].sum())) for j in range(4)]
    transfers=[[float(slots_out[slot==j,i].sum()) for j in range(4)] for i in range(4)]
    result={'summary':summary,'monthly':monthly,'settlements':settlements,'slots':by_slot,'withdrawal_matrix_mwh':transfers,'settings':q}
    if detail:result['blocks']=[dict(block=i+1,day=i//(24*steps)+1,hour=i//steps%24,minute=(i%steps)*resolution,slot=SLOTS[slot[i]],period=int(pid[i])+1,**dict(zip(FLOW,out[i].tolist())),**{f'withdraw_from_slot_{j+1}_mwh':float(slots_out[i,j]) for j in range(4)},**{f'closing_slot_{j+1}_mwh':float(slots_out[i,4+j]) for j in range(4)}) for i in range(n)]
    return result

def run(payload):
    from engine import validate,profile_for
    from generation import resource_ledger
    from grid_limits import effective_limit
    from vertical import normalize as normalize_vertical
    raw=normalize_vertical(payload['inputs'],'ci');finance_enabled=payload.get('include_finance',False);x=validate(raw if finance_enabled else {**raw,'debt_pct':0,'refinance_enabled':False});settings=config(payload.get('settings'))
    if x['solar_mwp']+x['wind_mw']<=0:raise ValueError('C&I requires renewable generation.')
    if settings['direct_allocation']=='discretionary' and x['bess_mwh']>0:raise ValueError('Discretionary direct allocation with physical BESS is not validated; choose mandatory direct adjustment.')
    if x['initial_soc_pct'] and x['bess_mwh']:raise ValueError('C&I starts with empty physical storage; initial energy must not be created for free.')
    if x['grid_limit_mode']!='explicit':raise ValueError('Select explicit PSS and connectivity ratings for C&I.')
    if x['tender_rules']['enabled']:raise ValueError('Disable government tender rules for C&I banking; use custom renewable or vanilla/hybrid inputs.')
    n=8760*60//x['resolution'];p=profile_for(x,payload.get('generation_csv'),n)
    if p.ndim==3 and len(p)!=x['years']:raise ValueError('Multi-year profile must cover project life.')
    for j,k in enumerate(('wind','solar')):
        capacity=x['wind_mw' if k=='wind' else 'solar_mwp']
        if capacity>0 and not np.any(p[...,j]>0):raise ValueError(f'Upload nonzero {k} resource.')
        if x[k+'_profile_basis']=='net_ac' and np.any(p[...,j]>1+1e-7):raise ValueError(f'{k} net AC profile exceeds reference nameplate.')
    d=payload['demand'];vals=demand_values(d['csv']) if d.get('csv') else d['values'];base=expand_demand(vals,d['mode'],d['unit'],x['resolution'],d.get('shape'))
    year=int(num(payload.get('year',1),'Operating year',1,x['years']));annual=[];selected=None
    from battery import VintagePlan,engineering_limits,policy
    vintage=VintagePlan(x);soc=0.;dt=x['resolution']/60;export=effective_limit(x)
    for y in range(x['years']):
        gen,_=resource_ledger(x,p[y] if p.ndim==3 else p,y,x['resolution']/60)
        demand=base*(1+settings['demand_growth_pct']/100)**y
        raw_gen=float(gen.sum());battery={};joint_plan=None
        if x['bess_mwh']>0:
            bp=vintage.step(y);cap,cm,dm,ec,ed=engineering_limits(x,bp);prior=soc;opening=min(prior*(1-bp['battery_retired_soc_fraction']),cap)
            retention=1-settings['wheeling_loss_pct']/100;draw=settings['oa_draw_mw'];high=np.minimum(demand,(draw*dt if draw is not None else np.inf));high=np.minimum(high/retention,export*dt) if retention>0 else np.zeros(n)
            if settings['physical_strategy']=='joint':
                if settings['banking_strategy']=='greedy':raise ValueError('Joint storage requires optimal banking strategy.')
                from ci_joint import dispatch
                o,joint_plan=dispatch(gen,demand,x['resolution'],export,settings,cap,cm,dm,ec,ed,opening,vintage.throughput_budget()*ed,x['cycle_value'])
            else:o,_=policy(gen,high,high,np.zeros(n),np.full(n,export*dt),cap,cm,dm,ec,ed,dt,opening,0.,False,np.zeros(n,dtype=np.bool_),0,vintage.throughput_budget()*ed)
            soc=float(o[-1,4]);charge=float(o[:,5].sum());dis=float(o[:,6].sum());loss=float(o[:,11].sum());bus=o[:,1]+o[:,3];
            err=np.max(np.abs(gen+o[:,7]-bus-o[:,4]-o[:,11]));
            if err>1e-6 or np.any(o[:,5]>cm*dt+1e-7) or np.any(o[:,6]>dm*dt+1e-7) or np.any((o[:,5]>1e-8)&(o[:,6]>1e-8)) or np.max(np.abs(o[:,7]+o[:,5]*ec-o[:,6]/ed-o[:,4]))>1e-6 or np.max(np.abs(o[1:,7]-o[:-1,4]))>1e-6 or np.any(o[:,4]<-1e-7) or np.any(o[:,4]>cap+1e-7) or dis/ed>vintage.throughput_budget()+1e-6:raise ValueError('Physical battery block reconciliation failed.')
            vintage.record_throughput(dis/ed)
            battery=dict(**bp,opening_soc_mwh=opening,closing_soc=soc,capacity_loss_mwh=prior-opening,charge_mwh=charge,discharge_mwh=dis,loss_mwh=loss,battery_charge_efficiency_pct=ec*100,battery_discharge_efficiency_pct=ed*100,max_block_error_mwh=float(err));gen=bus
        r=account(gen,demand,x['resolution'],export,settings,detail=y==year-1 and payload.get('include_blocks',False),plan_override=joint_plan)
        if battery:
            r['summary'].update(raw_generation_mwh=raw_gen,battery=battery,battery_charge_mwh=charge,battery_discharge_mwh=dis,battery_loss_mwh=loss,battery_augmentation_capex_cr=bp['battery_augmentation_capex'])
            for i,row in enumerate(r.get('blocks',[])):row.update(raw_generation_mwh=float(o[i,0]),physical_charge_mwh=float(o[i,5]),physical_discharge_mwh=float(o[i,6]),physical_opening_soc_mwh=float(o[i,7]),physical_closing_soc_mwh=float(o[i,4]),physical_storage_loss_mwh=float(o[i,11]))
        annual.append({'year':y+1,**r['summary']})
        if y==year-1:selected=r
    result={'annual':annual,'selected_year':year,**selected,'method':f'Chronological {settings["direct_allocation"]} direct allocation; banking strategy {settings["banking_strategy"]}; settlement resets all balances; full-period demand and generation known in optimal modes.'}

    if finance_enabled:
        from ci_finance import calculate
        result['finance']=calculate(x,annual,settings)
    result['physical_storage_method']=('Joint settlement-period physical storage and banking LP, direct-first, physical SOC carried; perfect foresight within settlement, not a global multi-year optimum.' if settings['physical_strategy']=='joint' else 'Renewable-only physical storage first, then optimal grid banking; not a joint dispatch optimum.') if x['bess_mwh'] else 'No physical storage.'
    return result
