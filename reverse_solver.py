"""Fixed-capacity reverse financial screening. No workbook dependency."""
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
import math
from engine import validate, load_profile, market_prices, energy, financial, ROOT
from finance3 import component_costs, dated_npv
from cost_register import scaled, breakdown
from decision import target_flows, target_irr, funding_ok

COST_KEYS=('solar_cost','wind_cost','bess_cost','grid_cost','other_cost','land_cost')

def reverse(raw, generation=None, price_text=None, settings=None):
    opts=settings or {}; mode=opts.get('mode','tariff'); x=validate(raw)
    if mode not in ('tariff','capex','capacity_fee'): raise ValueError('Select tariff, standalone capacity fee or CAPEX solver.')
    if mode=='capacity_fee' and not is_storage(x):raise ValueError('Capacity fee solver is for standalone BESS only.')
    original=sum(component_costs(x).values())
    if original<=0: raise ValueError('Enter positive base CAPEX before solving.')
    lo=float(opts.get('lower',0 if mode!='capex' else 10)); hi=float(opts.get('upper',100 if mode!='capex' else 200))
    if not math.isfinite(lo+hi) or not (0<=lo<hi<= (1000 if mode=='capex' else 100)) or (mode=='capex' and lo<=0):
        raise ValueError('Invalid search bounds. CAPEX bounds are percentages of unlocked unit rates (positive, up to 1,000%); tariff bounds are ₹0–100/kWh.')
    n=8760*60//x['resolution']; profile=profile_for(x,generation,n)
    prices=market_prices(x,price_text) if needs_prices(x) else None
    en,_,_=energy(x,profile,prices,details=False)
    def delivery_pass(e,strict=False):
        if x['tender_rules']['enabled']:return all(a.get('tender_pass' if strict else 'tender_screen_pass',False) for a in e)
        return all(a['shortfall_mwh']<=1e-6 for a in e)
    hard=delivery_pass(en,True); screen=delivery_pass(en)
    common=dict(mode=mode,return_basis=x['return_basis'],target_irr=x['target_irr'],entered_tariff=x['tariff'],entered_capacity_fee=x['capacity_fee_lakh_mw_month'],rate_unit='₹ lakh/MW/month' if mode=='capacity_fee' else '₹/kWh' if mode=='tariff' else '% of costs',current_base_capex=original,tender_compliant=hard,tender_screen_pass=screen,lower=lo,upper=hi,method='Bounded grid and boundary refinement; fixed capacity; dispatch re-evaluated at each trial tariff. All financing, tax and distributions recalculated. Not a proof of global feasibility.')
    if not screen and (mode=='capex' or x['dispatch_policy']=='priority' or is_storage(x)):return {**common,'status':'tender_infeasible','message':'Fixed configuration fails the tender economic screen; tariff or CAPEX alone cannot repair delivery. Change dispatch or capacity first.','candidate':None,'evaluations':0}
    cache={}
    def evaluate(v):
        v=float(v)
        if v in cache:return cache[v]
        z=dict(x)
        if mode=='capex':
            z=scaled(x,v)
        elif mode=='capacity_fee':z['capacity_fee_lakh_mw_month']=v
        else:z['tariff']=v
        try:
            trial_energy=energy(z,profile,prices,details=False)[0] if mode=='tariff' and z['dispatch_policy']!='priority' and not is_storage(z) else en
            trial_pass=delivery_pass(trial_energy)
            f=financial(z,trial_energy); s=f['summary'];
            from reconciliation import reconcile
            reconcile(z,trial_energy,f); npv=dated_npv(target_flows(z,f),f['cashflow_dates'],x['target_irr']/100)
            ir=target_irr(z,s); tol=1e-5
            ok=bool(trial_pass and funding_ok(z,s) and s['developer_funding']>1e-7 and ir is not None and ir>=x['target_irr']-tol and npv>=-1e-6)
            rec=dict(value=v,feasible=ok,tender_compliant=delivery_pass(trial_energy,True),lender_min_dscr=s['lender_min_dscr'],tariff=s['tariff'],capacity_fee_lakh_mw_month=z['capacity_fee_lakh_mw_month'],base_capex=s['base_capex'],funded_capex=s['capex'],equity_irr=ir,spv_equity_irr=s['equity_irr'],group_equity_irr=s['group_equity_irr'],funding_screen_pass=s['funding_screen_pass'],additional_equity=s['additional_equity'],target_npv=npv,debt=s['debt'],debt_pct=s['effective_debt_pct'],min_dscr=s['min_dscr'],debt_feasible=s['debt_feasible'],debt_residual=s['debt_residual'],developer_funding=s['developer_funding'],idc=s['idc'],fees=s['fees'])
        except (ValueError, ArithmeticError) as exc:rec=dict(value=v,feasible=False,error=str(exc))
        cache[v]=rec;return rec
    baseline=evaluate(x['capacity_fee_lakh_mw_month'] if mode=='capacity_fee' else x['tariff'] if mode=='tariff' else 100.)
    grid=sorted(set([lo+(hi-lo)*i/8 for i in range(9)]+([baseline['value']] if lo<=baseline['value']<=hi else [])))
    for v in grid:evaluate(v)
    good=[v for v in grid if cache[v]['feasible']]
    if not good:return {**common,'status':'no_feasible','message':'No feasible point found within the selected bounds. Review the target return, funding and search bounds.','candidate':None,'baseline':baseline,'evaluations':len(cache),'trials':list(cache.values())}
    best=min(good) if mode!='capex' else max(good); at_bound=best==(lo if mode!='capex' else hi)
    if not at_bound:
        bad=grid[grid.index(best)+(-1 if mode!='capex' else 1)]
        for _ in range(20):
            if abs(best-bad)< (0.00005 if mode!='capex' else .0005):break
            mid=(best+bad)/2
            if evaluate(mid)['feasible']:best=mid
            else:bad=mid
    rec=cache[best].copy(); selected=dict(raw)
    if mode=='tariff':selected['tariff']=best
    elif mode=='capacity_fee':selected['capacity_fee_lakh_mw_month']=best
    else:
        selected=scaled(x,best)
    selected['target_irr']=x['target_irr'];selected['tariff']=rec['tariff']
    z=validate(selected); parts=component_costs(z); old=component_costs(x)
    rec.update(base_cost_reduction=original-rec['base_capex'],base_cost_reduction_pct=100*(original-rec['base_capex'])/original,irr_gap_pct_points=rec['equity_irr']-x['target_irr'],funded_cost_reduction=(baseline.get('funded_capex')-rec['funded_capex']) if baseline.get('funded_capex') is not None else None)
    exact=abs(rec['irr_gap_pct_points'])<=.01
    status='bound_reached' if at_bound else 'target_matched' if exact else 'feasible_threshold'
    msg='Search bound reached; expand bounds to establish the threshold.' if at_bound else 'Target XIRR matched within 0.01 percentage points.' if exact else 'Feasible boundary found, but XIRR differs from the target. Financing constraints or a discontinuity may bind.'
    return {**common,'tender_compliant':rec['tender_compliant'],'status':status,'message':msg,'candidate':rec,'baseline':baseline,'selected_inputs':selected,'components':[dict(component=k,current_cr=old[k],solved_cr=parts[k]) for k in parts],'unit_costs':[dict(component=r['label'],current=r['rate_cr'],solved=q['rate_cr'],basis=r['basis'],gst_pct=r['gst_pct'],current_gross_cr=r['gross_cr'],solved_gross_cr=q['gross_cr'],negotiable=r['negotiable']) for r,q in zip(breakdown(x),breakdown(z))],'evaluations':len(cache),'trials':list(cache.values())}
