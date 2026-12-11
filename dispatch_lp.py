"""Fixed capacity, representative year economic LP for one monthly peak demand rule.
No battery-to-market export or grid charging. Perfect foresight, not operational forecast.
All energy variables MWh; objective INR thousands (tariffs INR/kWh).
"""
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix
from tender import assess, masks, penalty
from engine import validate,load_profile,market_prices,energy,ROOT
from grid_limits import effective_limit


def optimise_year(gen,demand,price,buy_price,month,peak,dt,capacity,charge_mw,discharge_mw,ec,ed,opening,terminal,tariff,threshold,multiplier,fixed_rate,green_budget,green_mw,export_mw,merchant_enabled,merchant_charge,guard,cycle_cost=0.01,delivery_fee=0.,discharge_budget=np.inf,explicit_grid=False):
    gen,demand,price,buy_price,month,peak=map(np.asarray,(gen,demand,price,buy_price,month,peak));n=len(gen);i=np.arange(n);m=12;N=7*n+m
    # d,c,b,s,k,q,p: direct PPA, charge, discharge PPA, direct merchant, curtail, SOC, green purchase.
    d,c,b,s,k,q,p=[j*n for j in range(7)];z=7*n
    rows=[];cols=[];vals=[]
    def add(r,col,val):
        r,col=np.broadcast_arrays(r,col);rows.extend(r.ravel());cols.extend(col.ravel());vals.extend(np.broadcast_to(val,r.shape).ravel())
    for j in (d,c,s,k):add(i,i+j,1.)
    add(n+i,q+i,1.);add(n+i,c+i,-ec);add(n+i,b+i,1/ed);add(n+i[1:],q+i[:-1],-1.)
    add(np.array([2*n]),np.array([q+n-1]),1.)
    eq=coo_matrix((vals,(rows,cols)),shape=(2*n+1,N)).tocsr();rhs=np.r_[gen,np.r_[opening,np.zeros(n-1)],terminal]
    rows=[];cols=[];vals=[]
    for j in (d,b,p):add(i,i+j,1.)
    for j in (d,b,p,s):add(n+i,i+j,1.)
    for j in (d,b,p):add(2*n+month,i+j,-1.)
    add(2*n+np.arange(m),z+np.arange(m),-1.);add(np.full(n,2*n+m),p+i,1.)
    add(np.full(n,2*n+m+1),b+i,1.)
    ub=coo_matrix((vals,(rows,cols)),shape=(2*n+m+2,N)).tocsr()
    req=np.bincount(month,weights=demand,minlength=m)*threshold/100
    limit=np.full(n,export_mw*dt) if export_mw>0 or explicit_grid else gen+demand+discharge_mw*dt
    rhsu=np.r_[demand,limit,-req,green_budget,min(discharge_budget,discharge_mw*dt*n)]
    obj=np.zeros(N);obj[d:d+n]=-tariff+delivery_fee;obj[b:b+n]=-tariff+cycle_cost+delivery_fee;obj[c:c+n]=cycle_cost;obj[s:s+n]=-(price-merchant_charge);obj[p:p+n]=buy_price-tariff+delivery_fee;obj[z:]=tariff*multiplier+fixed_rate
    sale_cap=np.minimum(gen,limit)*((price>merchant_charge)&bool(merchant_enabled));sale_cap=sale_cap.copy()
    if guard:sale_cap[peak]=0
    bounds=np.column_stack([np.zeros(N),np.r_[gen,np.full(n,charge_mw*dt),np.minimum(demand,discharge_mw*dt),sale_cap,gen,np.full(n,capacity),np.minimum(demand,green_mw*dt) if green_mw>0 else demand,np.full(m,np.inf)]])
    steps=round(1/dt);ids=[i//(24*steps),(i+12*steps)//(24*steps)]
    # Conservative guard: prohibit sales in all newly discovered deficit days; monotone restrictions.
    for iteration in range(1,9):
        res=linprog(obj,A_ub=ub,b_ub=rhsu,A_eq=eq,b_eq=rhs,bounds=bounds,method='highs',options={'time_limit':60.})
        if not res.success:raise ValueError('Economic dispatch did not solve to optimality: '+res.message)
        direct,charge,discharge,sale,curtail,soc,purchase=res.x[:7*n].reshape(7,n);delivery=direct+discharge+purchase;deficit=np.maximum(demand-delivery,0)
        forbidden=np.zeros(n,dtype=bool)
        if guard:
            for g in ids:forbidden|=(np.bincount(g,weights=deficit)>1e-6)[g]
        if not np.any(sale[forbidden]>1e-7):break
        bounds[s+i[forbidden],1]=0.
        if iteration==7:bounds[s:s+n,1]=0. # fallback conservative, not global optimum
    else:raise ValueError('Merchant guard did not converge.')
    if np.max(np.minimum(charge,discharge))>1e-5:raise ValueError('LP returned simultaneous battery charge/discharge; review prices or cycling cost.')
    losses=charge*(1-ec)+discharge*(1/ed-1)
    err=float(gen.sum()+opening+purchase.sum()-delivery.sum()-sale.sum()-curtail.sum()-losses.sum()-soc[-1])
    if abs(err)>1e-5*max(1,gen.sum()):raise ValueError('LP energy reconciliation failed.')
    return dict(direct=direct,charge=charge,discharge=discharge,sale=sale,curtail=curtail,soc=soc,purchase=purchase,delivery=delivery,losses=losses,balance_error=err,guard_iterations=iteration)


def compare(raw,generation=None,price_text=None):
    x=validate(raw);t=x['tender_rules'];rules=t['rules']
    if not(t['enabled'] and t['daily_hours'] and len(rules)==1 and rules[0]['period']=='monthly' and rules[0]['scope']=='peak' and rules[0]['basis'] in ('demand','scope_capacity') and not x.get('demand_profile') and x['annual_profile_mode']=='fixed_hourly'):
        raise ValueError('Dispatch lab currently supports peak-only contracts with one monthly demand rule (e.g. FDRE-IX/X).')
    if is_storage(x):raise ValueError('Legacy dispatch lab is renewable-only. Use standalone BESS calculation and block audit.')
    n=8760*60//x['resolution'];dt=x['resolution']/60;steps=round(1/dt);profile=profile_for(x,generation,n)
    prices=market_prices(x,price_text) if x['merchant_enabled'] or (t['green_purchase_pct']>0 and t['green_price_source']=='market') else None
    z=dict(x,years=1,dispatch_policy='priority');profile=profile[0] if profile.ndim==3 else profile;base,_,full=energy(z,profile,prices,details=True);a=np.asarray(full);e=base[0];month,peak=masks(t,n,steps);r=rules[0];market=a[:,16];gen=a[:,0];demand=np.where(peak,x['bid_mw']*dt,0.);buy=market if t['green_price_source']=='market' else np.full(n,t['green_price']);buy=buy+t['green_purchase_adder']
    ec=e['battery_charge_efficiency_pct']/100;ed=e['battery_discharge_efficiency_pct']/100
    # Match baseline terminal SOC for fair first-year comparison.
    o=optimise_year(gen,demand,market,buy,month,peak,dt,e['usable_capacity_mwh'],e['charge_limit_mw'],e['discharge_limit_mw'],ec,ed,e['opening_soc_mwh'],e['closing_soc'],x['tariff'],r['threshold_pct'],r['multiplier'],r['fixed_rate'],demand.sum()*t['green_purchase_pct']/100,t['green_purchase_mw'],effective_limit(x),x['merchant_enabled'],x['merchant_charge'],t['merchant_daily_guard'],delivery_fee=x['psm_charge']+x['transmission_charge'],discharge_budget=(e['battery_dc_discharge_budget_mwh']*ed if e['battery_dc_discharge_budget_mwh'] is not None else np.inf),explicit_grid=x.get('grid_limit_mode')=='explicit')
    def metrics(name,deliv,sale,purchase,charge,discharge,loss,closing,err):
        assessments=assess(t,deliv,demand,x['bid_mw'],dt,month,peak);pen=penalty(assessments,x['tariff']);rev=deliv.sum()*x['tariff']/10000;sales=float(sale@market)/10000;cost=float(purchase@buy)/10000;fee=sale.sum()*x['merchant_charge']/10000;cycling=(charge.sum()+discharge.sum())*.01/10000;delivery_fee=deliv.sum()*(x['psm_charge']+x['transmission_charge'])/10000
        return dict(name=name,delivery_mwh=float(deliv.sum()),merchant_mwh=float(sale.sum()),green_purchase_mwh=float(purchase.sum()),charge_mwh=float(charge.sum()),discharge_mwh=float(discharge.sum()),storage_losses_mwh=float(loss.sum()),ppa_revenue_cr=float(rev),merchant_revenue_cr=sales,purchase_cost_cr=cost,merchant_fees_cr=float(fee),delivery_fees_cr=float(delivery_fee),penalty_cr=float(pen),cycling_proxy_cr=float(cycling),dispatch_margin_cr=float(rev+sales-cost-fee-pen-cycling-delivery_fee),failed_months=assessments[0]['failed_periods'],closing_soc_mwh=float(closing),energy_error_mwh=float(err))
    b=metrics('Existing priority dispatch',a[:,15],a[:,14],a[:,13],a[:,5],a[:,6],a[:,11],e['closing_soc'],e['energy_balance_error_mwh']);v=metrics('Economic LP with guard' if t['merchant_daily_guard'] else 'Economic LP',o['delivery'],o['sale'],o['purchase'],o['charge'],o['discharge'],o['losses'],o['soc'][-1],o['balance_error'])
    return dict(cases=[b,v],margin_change_cr=v['dispatch_margin_cr']-b['dispatch_margin_cr'],guard_iterations=o['guard_iterations'],contract_confirmed=t['confirmed'],method='Year 1 only, fixed capacity and tariff; perfect foresight, one monthly penalty rule, same opening and closing SOC. No battery merchant discharge, grid charging or future degradation valuation. Merchant guard adds conservative bans; not global optimum with guard. Green purchases are economically allocated up to the annual limit, not restricted to the prior threshold-first heuristic. Does not change financial or capacity solver. Cycling proxy ₹0.01/kWh for each charge/discharge. Delivery fees included in the objective.',monthly=[dict(month=j+1,demand_mwh=float(demand[month==j].sum()),baseline_mwh=float(a[month==j,15].sum()),optimized_mwh=float(o['delivery'][month==j].sum())) for j in range(12)])
