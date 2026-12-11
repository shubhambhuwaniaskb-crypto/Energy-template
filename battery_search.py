"""Bounded whole-project search over BESS MW, MWh and vintage policies.
Solar/wind stay fixed. Full lifetime dispatch and integrated finance are evaluated.
"""
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
from reconciliation import reconcile
import math
from itertools import product
import numpy as np
from engine import validate,energy,market_prices,load_profile,ROOT
from finance3 import financial,dated_npv
from decision import target_irr,target_flows,funding_ok

def optimise(raw,generation=None,price_text=None,settings=None):
    x=validate(raw);s=settings or {};budget=int(s.get('evaluations',18));bid=x['bid_mw'];mwh=x['bess_mwh'];mw=max(x['charge_mw'],x['discharge_mw'],mwh/x['bess_hours'] if not(x['charge_mw'] and x['discharge_mw']) else 0.)
    if not 8<=budget<=60:raise ValueError('Use 8–60 battery evaluations.')
    if x['dispatch_policy'] in ('economic_lp','autonomous_lp'):raise ValueError('Use fast economic or priority dispatch for capacity screening; validate finalists with annual LP.')
    def bounds(key,default):
        pair=s.get(key,default)
        if not isinstance(pair,(tuple,list)) or len(pair)!=2:raise ValueError(f'{key} requires min/max.')
        lo,hi=map(float,pair)
        if not math.isfinite(lo+hi) or not 0<=lo<=hi<=100000:raise ValueError(f'Invalid {key} bounds.')
        return lo,hi
    eb=bounds('mwh',[max(0,mwh*.75),max(mwh*1.25,bid*4)]);pb=bounds('mw',[max(0,mw*.75),max(mw*1.25,bid)])
    targets=s.get('targets',[85,95,100]);intervals=s.get('intervals',[1,3]);
    if not isinstance(targets,list) or not targets or len(targets)>5 or any(not math.isfinite(float(v)) or not 0<=float(v)<=150 for v in targets):raise ValueError('Enter 1–5 augmentation targets between 0 and 150%.')
    if not isinstance(intervals,list) or not intervals or len(intervals)>5 or any(float(v)!=int(v) or not 1<=int(v)<=25 for v in intervals):raise ValueError('Enter 1–5 integer augmentation intervals between 1 and 25.')
    targets=list(dict.fromkeys(map(float,targets)));intervals=list(dict.fromkeys(map(int,intervals)))
    profile=profile_for(x,generation,8760*60//x['resolution']);prices=market_prices(x,price_text) if needs_prices(x) else None
    duration_min=float(s.get('min_bess_hours',1.));duration_max=float(s.get('max_bess_hours',12.))
    if not 0<duration_min<=duration_max<=168:raise ValueError('Invalid storage duration limits.')
    trials=[];seen=set();selected={};errors=[]
    def evaluate(e,p,mode,target=100.,interval=1,baseline=False):
        if len(seen)>=budget:return
        if not baseline and ((e<=0 and p>0) or (p<=0 and e>0) or (e>0 and p>0 and not duration_min<=e/p<=duration_max)):return
        key=(round(e,5),round(p,5),mode,float(target),int(interval),baseline)
        if key in seen:return
        seen.add(key)
        r=dict(raw)
        if not baseline:r.update(bess_mwh=e,charge_mw=p,discharge_mw=p,bess_hours=e/p if p>0 and e>0 else x['bess_hours'],battery_plan_mode=mode,augmentation_target_pct=target,augmentation_interval=interval,augmentation_start=2)
        if not baseline and e==0:r.update(battery_plan_mode='none',augmentation_schedule=[0.]*25,replace_year=0,mmra_bess=False)
        geometry_ok=eb[0]<=e<=eb[1] and pb[0]<=p<=pb[1] and ((e==p==0) or (e>0 and p>0 and duration_min<=e/p<=duration_max))
        try:
            z=validate(r);en,_,_=energy(z,profile,prices,False);f=financial(z,en);reconcile(z,en,f);a=f['summary'];irr=target_irr(z,a);npv=dated_npv(target_flows(z,f),f['cashflow_dates'],z['target_irr']/100) if irr is not None else None
            if z['tender_rules']['enabled']:hard=all(v['tender_pass'] for v in en);failed=sum(not v['tender_pass'] for v in en);short=sum(sum(k['shortfall_mwh'] for k in v['tender_assessments'] if k['hard']) for v in en)
            else:short=sum(v['shortfall_mwh'] for v in en);hard=short<=1e-6;failed=sum(v['shortfall_mwh']>1e-6 for v in en)
            if hard:short=0.
            finance=bool(funding_ok(z,a) and a['min_dscr'] is not None and a['min_dscr']>=z['target_dscr']-1e-6) if a['debt']>1e-7 else bool(funding_ok(z,a))
            row=dict(id=len(trials),baseline=baseline,bess_mwh=e,bess_mw=p,plan=mode,target_pct=target,interval=interval,irr=irr,project_irr=a['project_irr'],target_npv=npv,capex=a['capex'],debt=a['debt'],min_dscr=a['min_dscr'],additional_equity=a['additional_equity'],hard_pass=hard,failed_years=failed,shortfall_mwh=short,finance_pass=finance,geometry_ok=geometry_ok,target_pass=bool(geometry_ok and hard and finance and irr is not None and irr>=z['target_irr']-1e-5 and npv is not None and npv>=-1e-6),augmentation_mwh=sum(v['battery_augmentation_mwh'] for v in en),augmentation_cr=sum(v['battery_augmentation_capex'] for v in en),replacement_cr=sum(v['bess_replacement'] for v in f['annual']),merchant_cr=sum(v['merchant_revenue'] for v in en),green_cost_cr=sum(v.get('green_purchase_cost',0) for v in en),penalty_cr=sum(v['penalty'] for v in f['annual']))
            trials.append(row);selected[row['id']]=r
        except (ValueError,ArithmeticError,OverflowError) as exc:errors.append(str(exc))
    def rank(r):return (not r['target_pass'],not r['geometry_ok'],not r['hard_pass'],r['failed_years'],r['shortfall_mwh'],not r['finance_pass'],-(r['irr'] if r['irr'] is not None else -1000),r['capex'])
    evaluate(mwh,mw,x['battery_plan_mode'],x['augmentation_target_pct'],x['augmentation_interval'],True)
    ec=max(eb[0],min(eb[1],mwh));pc=max(pb[0],min(pb[1],mw));
    if eb[0]==0 and pb[0]==0:evaluate(0.,0.,'none')
    # First compare strategies at current scale, then vary MW/MWh around the best.
    evaluate(ec,pc,'none')
    for interval,target in product(intervals,targets):evaluate(ec,pc,'annual' if interval==1 else 'periodic',target,interval)
    if trials:
        best=min(trials,key=rank);mode=best['plan'];target=best['target_pct'];interval=best['interval']
        # Ensure legacy baseline's settings are preserved through raw when it wins.
        for e,p in [(eb[0],pc),(eb[1],pc),(ec,pb[0]),(ec,pb[1]),(eb[0],pb[0]),(eb[0],pb[1]),(eb[1],pb[0]),(eb[1],pb[1])]:evaluate(e,p,mode,target,interval)
    if trials:
        best=min(trials,key=rank);e=best['bess_mwh'];p=best['bess_mw'];mode=best['plan'];target=best['target_pct'];interval=best['interval']
        for ee,pp in [(max(eb[0],e-(eb[1]-eb[0])/4),p),(min(eb[1],e+(eb[1]-eb[0])/4),p),(e,max(pb[0],p-(pb[1]-pb[0])/4)),(e,min(pb[1],p+(pb[1]-pb[0])/4))]:evaluate(ee,pp,mode,target,interval)
        for tt in targets:evaluate(e,p,'annual',tt,1)
    if not trials:raise ValueError('No valid battery scenarios: '+'; '.join(dict.fromkeys(errors[:4])))
    trials.sort(key=rank);best=trials[0];return dict(best=best,recommendation=best if best['target_pass'] else None,candidates=trials,selected_inputs=selected[best['id']],evaluated=len(trials),attempted=len(seen),errors=list(dict.fromkeys(errors[:5])),target_irr=x['target_irr'],tariff=x['tariff'],method='Fixed-tariff bounded search: strict contract delivery first, funding/DSCR second, selected XIRR third. No guarantee of a global optimum. MW and MWh vary independently; new candidate AC charge/discharge ratings are symmetric. Annual/periodic targets are tested, not individually optimized annual decisions.')
