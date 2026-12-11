"""Full-life integration of bounded fast policies and optional annual LP.
Economic dispatch is solved at the entered tariff.
"""
import numpy as np
from grid_limits import export_limited
from battery import policy
from tender import assess, penalty, buy_green

def select_dispatch(x,gen,low,high,required,cap,cm,dm,ec,ed,dt,opening,price,month,peak,y,base,discharge_budget=np.inf,annual_requirement=None):
    n=len(gen);t=x['tender_rules'];active=t['enabled'];steps=round(1/dt)
    price=np.broadcast_to(price,(n,)).astype(float);net=price-x['merchant_charge'];tariff=x['tariff']*(1+x['ppa_escalation']/100)**y
    buy=np.broadcast_to(price if t['green_price_source']=='market' else t['green_price']*(1+t['green_escalation']/100)**y,(n,))+t['green_purchase_adder']
    export=np.full(n,t['export_mw']*dt) if export_limited(t) else gen+dm*dt+high
    guard=active and t['merchant_daily_guard'];allowed=np.ones(n,dtype=bool)
    if guard:allowed&=~peak
    def commercial(out,md,purchase=None,sale=None,smart=False):
        if purchase is None:
            if not active:purchase=np.zeros(n)
            elif smart and t['green_strategy']=='full_demand' and t['daily_hours'] and any(r['period']=='monthly' and r['scope']=='peak' for r in t['rules']):
                # Protect monthly threshold before spending remaining annual budget on full delivery.
                purchase=buy_green({**t,'green_strategy':'threshold_first'},out[:,1],required,x['bid_mw'],dt,buy,month)
                budget=max(0.,required.sum()*t['green_purchase_pct']/100-purchase.sum())
                deficits=np.maximum(0.,required-out[:,1]);
                if t['green_purchase_mw']>0:deficits=np.minimum(deficits,t['green_purchase_mw']*dt)
                if export_limited(t):deficits=np.minimum(deficits,np.maximum(0.,t['export_mw']*dt-out[:,1]))
                order=np.argsort(buy,kind='stable');room=np.maximum(0.,deficits[order]-purchase[order]);purchase[order]+=np.maximum(0.,np.minimum(room,budget-(np.cumsum(room)-room)))
            else:purchase=buy_green(t,out[:,1],required,x['bid_mw'],dt,buy,month)
        delivery=out[:,1]+purchase;blocked=np.zeros(n,dtype=bool)
        if guard:
            deficit=np.maximum(required-delivery,0)
            for ids in (np.arange(n)//(24*steps),(np.arange(n)+12*steps)//(24*steps)):
                blocked|=(np.bincount(ids,weights=deficit)>1e-6)[ids]
            blocked|=peak
        if sale is None:sale=np.where((net>0)&~blocked&x['merchant_enabled'],np.minimum(out[:,3],np.maximum(0,export-delivery)),0.)
        if active:
            a=assess(t,delivery,required,x['bid_mw'],dt,month,peak);short=sum(r['shortfall_mwh'] for r in a if r['hard']);pen=penalty(a,tariff)
        else:
            if x['penalty_mode']=='monthly':
                ends=np.cumsum([0,31,28,31,30,31,30,31,31,30,31,30,31])*24*steps;short=sum(max(0,x['bid_mw']*(b-a)*dt*x['monthly_cuf'][m]/100-delivery[a:b].sum()) for m,(a,b) in enumerate(zip(ends[:-1],ends[1:])))
            elif x['penalty_mode']=='annual':short=max(0,x['bid_mw']*8760*x['annual_cuf']/100-delivery.sum())
            else:
                deficit=(required-delivery).reshape(-1,steps).sum(1) if x['penalty_mode']=='hourly' else required-delivery
                annual=max(high.sum()*x['annual_min'][y]/100 if x['dispatch_mode']=='scheduled' and x['annual_profile_mode']=='fixed_hourly' else required.sum() if x['dispatch_mode']=='scheduled' else 0.,x['bid_mw']*8760*x['annual_cuf']/100)
                if annual_requirement is not None:annual=annual_requirement
                short=max(np.maximum(deficit,0).sum(),annual-delivery.sum(),0.)
            pen=short*(tariff*x['penalty']+x['dsm_charge'])/10000
        # Terminal inventory is credited conservatively for policy selection only; not cash revenue.
        margin=(delivery.sum()*(tariff-x['psm_charge']-x['transmission_charge'])+np.sum(sale*net)-np.sum(purchase*buy)-x['cycle_value']*(out[:,5].sum()+out[:,6].sum())+out[-1,4]*ed*max(0.,min(float(np.median(price)),tariff)))/10000-pen
        return (float(short),float(margin)),purchase,sale,blocked
    if x['dispatch_policy']=='causal_fast':
        from causal import dispatch
        out,md=dispatch(gen,low,high,net,export,cap,cm,dm,ec,ed,dt,opening,x['cycle_value'],x['merchant_enabled'],x['battery_merchant_enabled'],discharge_budget)
        _,purchase,sale,_=commercial(out,md)
        return out,md,purchase,sale,'causal prior-day forecast'
    zero=np.zeros(n);score,bp,bs,_=commercial(base,zero);best=(base,zero,bp,bs,'priority fallback');bestscore=score
    def consider(out,md,name,p=None,s=None):
        nonlocal best,bestscore
        score,p,s,blocked=commercial(out,md,p,s,smart=True)
        if np.any(md[blocked]>1e-7):return blocked
        if (score[0]<bestscore[0]-1e-6 or (score[0]<=bestscore[0]+1e-6 and score[1]>bestscore[1]+1e-8) or (name=='autonomous annual LP' and abs(score[0]-bestscore[0])<=1e-6 and abs(score[1]-bestscore[1])<=1e-8)):
            best=(out,md,p,s,name);bestscore=score
        return blocked
    consider(base,zero,'priority + green allocation')
    if x['dispatch_policy']=='autonomous_lp':
        from autonomous import optimise
        out,md,p,s,name=optimise(x,gen,low,high,required,cap,cm,dm,ec,ed,dt,opening,price,month,peak,y,float(base[-1,4]),discharge_budget,annual_requirement)
        # Compare only same-terminal feasible schedules; report selected policy.
        consider(out,md,name,p,s)
    elif x['dispatch_policy']=='economic_lp':
        r=t['rules'];eligible=active and t['daily_hours'] and len(r)==1 and r[0]['period']=='monthly' and r[0]['scope']=='peak' and r[0]['basis'] in ('demand','scope_capacity') and not x.get('demand_profile') and x['annual_profile_mode']=='fixed_hourly'
        if not eligible:raise ValueError('Lifetime LP requires one monthly peak contract rule; use fast economic mode for other schedules.')
        from dispatch_lp import optimise_year
        rr=r[0];o=optimise_year(gen,required,price,buy,month,peak,dt,cap,cm,dm,ec,ed,opening,float(base[-1,4]),tariff,rr['threshold_pct'],rr['multiplier'],rr['fixed_rate'],required.sum()*t['green_purchase_pct']/100,t['green_purchase_mw'],t['export_mw'],x['merchant_enabled'],x['merchant_charge'],guard,cycle_cost=x['cycle_value'],delivery_fee=x['psm_charge']+x['transmission_charge'],discharge_budget=discharge_budget,explicit_grid=x.get('grid_limit_mode')=='explicit')
        out=np.column_stack([gen,o['direct']+o['discharge'],np.maximum(0,low-o['direct']-o['discharge']),o['sale']+o['curtail'],o['soc'],o['charge'],o['discharge'],np.r_[opening,o['soc'][:-1]],o['direct'],low,high,o['losses'],np.full(n,cap)])
        consider(out,zero,'annual LP',o['purchase'],o['sale'])
    else:
        # All policies use renewable-only charging. Merchant discharge is opt-in.
        for style in (0,1,2):
            a=allowed.copy() if x['battery_merchant_enabled'] else np.zeros(n,dtype=bool)
            for attempt in range(3):
                out,md=policy(gen,low,high,net,export,cap,cm,dm,ec,ed,dt,opening,x['cycle_value'],x['merchant_enabled'],a,style,discharge_budget)
                blocked=consider(out,md,'economic reserve' if style==0 else f'economic arbitrage {style}')
                if not np.any(md[blocked]>1e-7):break
                a&=~blocked
                if attempt==1:a[:]=False
    return best
