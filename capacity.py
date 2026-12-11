"""Bounded deterministic capacity search; every evaluated candidate uses life-of-project dispatch and finance."""
from itertools import product
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
import math
from engine import validate, load_profile, load_prices, market_prices, energy, financial, solve, ROOT
import numpy as np
from scipy.stats import qmc
from finance3 import dated_npv
from decision import target_flows, target_irr, funding_ok


def recommend(raw,generation=None,price_text=None,settings=None):
    settings=settings or {}; base=validate(raw); bid=base['bid_mw']; n=8760*60//base['resolution']
    profile=profile_for(base,generation,n)
    prices=market_prices(base,price_text) if needs_prices(base) else None
    keys=['solar_mwp','wind_mw','bess_mwh','bess_hours']
    defaults=[(0,max(bid*5,base['solar_mwp'])),(0,max(bid*3,base['wind_mw'])),(0,max(bid*12,base['bess_mwh'])),(base['bess_hours'],base['bess_hours'])]
    independent='bess_mw' in settings
    nominal_mw=base['discharge_mw'] or base['bess_mwh']/base['bess_hours']
    if independent:keys[-1]='bess_mw';defaults[-1]=(0,max(bid*2,nominal_mw))
    bounds=[];adjustments=[]
    for k,default in zip(keys,defaults):
        pair=settings.get(k,default)
        if not isinstance(pair,(list,tuple)) or len(pair)!=2:raise ValueError(f'{k} requires min and max.')
        lo,hi=map(float,pair)
        if not math.isfinite(lo+hi) or lo<0 or lo>hi or hi>100000 or (k=='bess_hours' and lo<=0):raise ValueError(f'Invalid {k} bounds.')
        if k in ('solar_mwp','wind_mw') and not np.any(profile[...,1 if k=='solar_mwp' else 0]>0):
            if lo>0:raise ValueError(f'{k} lower bound requires client generation data.')
            if hi>0:adjustments.append(f'{k} upper bound reduced to zero because no nonzero profile was provided.')
            hi=0.
        if (base['project_type']=='solar' and k in ('wind_mw','bess_mwh','bess_mw')) or (base['project_type']=='wind' and k in ('solar_mwp','bess_mwh','bess_mw')) or (base['project_type']=='hybrid' and k in ('bess_mwh','bess_mw')) or (is_storage(base) and k in ('solar_mwp','wind_mw')):
            if lo>0:raise ValueError(f'{k} must be zero for selected project type.')
            lo=hi=0.
        if k=='bess_mwh' and base.get('project_bess_limit_mwh',0)>0:
            if lo>base['project_bess_limit_mwh']:raise ValueError('BESS lower bound exceeds project storage limit.')
            if hi>base['project_bess_limit_mwh']:adjustments.append('BESS upper bound reduced to project storage limit.')
            hi=min(hi,base['project_bess_limit_mwh'])
        bounds.append((lo,hi))
    allowed=float(settings.get('shortfall_pct',0)); max_tariff=float(settings.get('max_tariff',20)); objective=settings.get('objective','min_capex'); budget=int(settings.get('evaluations',45)); min_debt=float(settings.get('min_debt_pct',0))
    if not 0<=allowed<=100 or not 0<max_tariff<=100 or not 8<=budget<=100 or not 0<=min_debt<=100 or objective not in ('min_capex','min_tariff','min_capacity_fee'):raise ValueError('Invalid optimisation settings.')
    if objective=='min_capacity_fee' and not is_storage(base):raise ValueError('Capacity fee optimisation requires standalone BESS.')
    rate_key='capacity_fee_lakh_mw_month' if objective=='min_capacity_fee' else 'tariff'
    if base['dispatch_mode']=='as_generated' and base['annual_cuf']==0 and not any(base['monthly_cuf']):raise ValueError('Set a nonzero demand / minimum CUF before optimising as-generated projects.')
    finalist_count=int(settings.get('finalist_count',0))
    if not 0<=finalist_count<=3:raise ValueError('Use 0–3 detailed LP finalists.')
    if finalist_count and base['dispatch_policy'] not in ('priority','economic_fast'):raise ValueError('Use fast or priority screening before detailed LP finalists.')
    duration_min=float(settings.get('min_bess_hours',1.));duration_max=float(settings.get('max_bess_hours',12.))
    if not 0<duration_min<=duration_max<=168:raise ValueError('Invalid storage duration limits.')
    records=[];cache={}; raw_candidates={}; failures=[]; rejected=set();history=[]
    def evaluate(point):
        p=tuple(round(float(v),6) for v in point)
        if p in cache or p in rejected or len(cache)>=budget:return
        if (p[0]+p[1]<=0 and not is_storage(base)) or (is_storage(base) and p[2]<=0) or (independent and (p[2]>0)!=(p[3]>0)):
            rejected.add(p);return
        r=dict(raw); r.update(dict(zip(keys,p)))
        if independent:
            r.pop('bess_mw');r.update(charge_mw=p[3],discharge_mw=p[3],bess_hours=p[2]/p[3] if p[2]>0 and p[3]>0 else base['bess_hours'])
        if p[2]==0:r.update(charge_mw=0.,discharge_mw=0.,battery_plan_mode='none',augmentation_schedule=[0.]*25,replace_year=0,mmra_bess=False)
        else:
            power=max(r.get('charge_mw',base['charge_mw']) or p[2]/r['bess_hours'],r.get('discharge_mw',base['discharge_mw']) or p[2]/r['bess_hours'])
            if not duration_min-1e-8<=p[2]/power<=duration_max+1e-8:
                rejected.add(p);return
        cache[p]=None
        # Capacity optimiser assumes symmetric power sized by duration unless explicit client MW overrides.
        try:
            x=validate(r); trials={}; energy_cache=None
            trial_errors={}
            def compute(t):
                nonlocal energy_cache
                t=float(t)
                if t in trials:return trials[t]
                z=dict(x,**{rate_key:t})
                if energy_cache is None or (x['dispatch_policy']!='priority' and not is_storage(x)):
                    e=energy(z,profile,prices,details=False)[0]
                    if x['dispatch_policy']=='priority' or is_storage(x):energy_cache=e
                else:e=energy_cache
                if max(a['required_mwh'] for a in e)<=1e-9:raise ValueError('Demand is zero; enter a minimum delivery schedule or CUF.')
                sh=max((100*a['shortfall_mwh']/a['required_mwh'] if a['required_mwh']>1e-9 else (100. if a['shortfall_mwh']>1e-7 else 0.)) for a in e)
                if z['tender_rules']['enabled']:
                    sh=max((a['worst_period_shortfall_pct'] for ee in e for a in ee['tender_assessments'] if a['hard']),default=0.)
                    demand_ok=all(ee['tender_screen_pass'] for ee in e)
                else:demand_ok=sh<=allowed+1e-7
                f=financial(z,e); ss=f['summary']; npv=dated_npv(target_flows(z,f),f['cashflow_dates'],z['target_irr']/100)
                ok=bool(demand_ok and funding_ok(z,ss) and ss['developer_funding']>1e-7 and ss['effective_debt_pct']>=min_debt-1e-6 and target_irr(z,ss) is not None and target_irr(z,ss)>=z['target_irr']-1e-6 and npv>=-1e-6)
                from reconciliation import reconcile
                reconcile(z,e,f)
                trials[t]=(ok,e,f,ss,npv,sh,demand_ok)
                return trials[t]
            def trial(t):
                t=float(t)
                if t in trial_errors:return None
                try:return compute(t)
                except (ValueError,ArithmeticError,OverflowError) as exc:
                    trial_errors[t]=str(exc);return None
            tariff=x[rate_key]
            if objective=='min_capex' and trial(tariff) is None:raise ValueError(trial_errors[tariff])
            if objective in ('min_tariff','min_capacity_fee'):
                # Coarse grid does not assume global monotonicity; refine the first observed feasible boundary.
                grid=sorted(set([max_tariff*i/8 for i in range(9)]+([tariff] if 0<=tariff<=max_tariff else [])))
                for v in grid:trial(v)
                good=[v for v in grid if v in trials and trials[v][0]]
                if good:
                    tariff=min(good); j=grid.index(tariff)
                    if j:
                        lo=grid[j-1];hi=tariff
                        for _ in range(16):
                            if hi-lo<=.0001:break
                            mid=(hi+lo)/2
                            if trial(mid) is not None and trials[mid][0]:hi=mid
                            else:lo=mid
                        tariff=hi
                else:
                    if not trials:raise ValueError('Every tariff trial failed: '+('; '.join(dict.fromkeys(trial_errors.values()))[:300]))
                    tariff=min(trials,key=lambda v:(not trials[v][6],trials[v][5],max(0,-trials[v][4])))
            ok,en,f,s,npv,short,demand_ok=trials[tariff]
            from reconciliation import reconcile
            audit=reconcile(dict(x,**{rate_key:tariff}),en,f)
            rec={**dict(zip(keys,p)), 'bess_hours':x['bess_hours'],'charge_mw':x['charge_mw'] or p[2]/x['bess_hours'], 'discharge_mw':x['discharge_mw'] or p[2]/x['bess_hours'], 'tariff':tariff if rate_key=='tariff' else x['tariff'],'capacity_fee_lakh_mw_month':tariff if rate_key!='tariff' else x['capacity_fee_lakh_mw_month'],'tariff_trials':len(trials),'tariff_trial_errors':len(trial_errors),'reconciliation_pass':audit['passed'],'lender_min_dscr':s['lender_min_dscr'],'equity_irr':target_irr(x,s),'spv_equity_irr':s['equity_irr'],'group_equity_irr':s['group_equity_irr'],'funding_screen_pass':s['funding_screen_pass'],'additional_equity':s['additional_equity'],'offtaker_irr':s['offtaker_irr'],'offtaker_equity':s['offtaker_equity'],'developer_funding':s['developer_funding'],'capex':s['capex'],'min_dscr':s['min_dscr'],'debt_pct':s['effective_debt_pct'],'debt_residual':s['debt_residual'],'worst_shortfall_pct':short,'supplied_mwh':en[0]['supplied_mwh'],'target_npv':npv,'feasible':ok,'demand_ok':demand_ok,'tender_compliant':all(e.get('tender_pass',False) for e in en) if x['tender_rules']['enabled'] else all(e['shortfall_mwh']<=1e-6 for e in en),'debt_feasible':s['debt_feasible'],'life_penalty_cr':sum(a['penalty'] for a in f['annual']),'life_green_cost_cr':sum(a.get('green_purchase_cost',0) for a in f['annual']),'penalty_months':sum(a.get('penalty_months',0) for a in en)}
            records.append(rec);cache[p]=rec;raw_candidates[p]=r
            feasible_records=[a for a in records if a['feasible']];history.append({'evaluation':len(cache),'best_feasible_objective':min((a[rate_key] if objective!='min_capex' else a['capex'] for a in feasible_records),default=None)})
        except (ValueError,ArithmeticError,OverflowError) as e:failures.append(str(e))
    def score(r):
        if r['feasible']:return (0,r[rate_key] if objective!='min_capex' else r['capex'],r['capex'])
        return (1,max(0,r['worst_shortfall_pct']-allowed), 0 if r['debt_feasible'] else 1, max(0,base['target_irr']-(r['equity_irr'] if r['equity_irr'] is not None else -1000)),r['capex'])
    evaluate([min(hi,max(lo,(nominal_mw if k=='bess_mw' else base[k]))) for k,(lo,hi) in zip(keys,bounds)])
    # Deterministic space-filling search; reserve budget for local refinement.
    coarse=max(4,budget*2//3); lower=np.array([a for a,b in bounds]); upper=np.array([b for a,b in bounds]); span=upper-lower
    center=(lower+upper)/2
    # Mandatory commercially relevant boundary cases before interior sampling.
    # No-storage is a separate technology choice, not a measure-zero Sobol point.
    if bounds[2][0]==0 and (not independent or bounds[3][0]==0):
        for a,b in [(min(upper[0],max(lower[0],base['solar_mwp'])),min(upper[1],max(lower[1],base['wind_mw']))),(lower[0],upper[1]),(upper[0],lower[1]),(lower[0],lower[1]),(upper[0],upper[1])]:
            evaluate([a,b,0.,0. if independent else center[3]])
    evaluate(center)
    evaluate(lower);evaluate(upper)
    for j in range(len(keys)):
        for side in (lower,upper):
            if len(cache)>=coarse:break
            p=center.copy();p[j]=side[j];evaluate(p)
    points=qmc.Sobol(d=len(keys),scramble=True,seed=19).random_base2(m=8)
    for unit in points:
        if len(cache)>=coarse:break
        evaluate(lower+unit*span)
    for scale in (4,8,16):
        if not records:break
        best=min(records,key=score); center=[best[k] for k in keys]
        for j,(lo,hi) in enumerate(bounds):
            for sign in (-1,1):
                p=center.copy();p[j]=min(hi,max(lo,p[j]+sign*(hi-lo)/scale));evaluate(p)
    if not records:raise ValueError('No valid candidates. '+('; '.join(dict.fromkeys(failures[:3])) or 'Review capacity bounds and demand.'))
    records.sort(key=score); best=next((r for r in records if r['feasible']),None); chosen=best or records[0]
    p=tuple(chosen[k] for k in keys); selected=raw_candidates[p]; selected[rate_key]=chosen[rate_key]
    result={'recommendation':best,'closest_candidate':chosen,'candidates':records,'evaluated':len(records),'attempted':len(cache),'failed':len(failures),'failure_examples':list(dict.fromkeys(failures))[:3],'selected_inputs':selected,'objective':objective,'rate_unit':'₹ lakh/MW/month' if objective=='min_capacity_fee' else '₹/kWh','shortfall_limit_pct':allowed,'target_irr':base['target_irr'],'target_dscr':base['target_dscr'],'minimum_debt_pct':min_debt,'method':'Deterministic Sobol space-filling and coordinate refinement; full operating-life chronological simulation. Best evaluated feasible case, not proof of global optimum. Tariff grid and local boundary refinement recalculate dispatch, contract checks and financing at each trial tariff (priority dispatch is tariff-independent).','bound_adjustments':adjustments,'duration_bounds_hours':[duration_min,duration_max],'invalid_geometry_rejected':len(rejected),'convergence_history':history,'global_optimality_proven':False,'power_note':('Independent symmetric PCS MW and MWh bounds.' if independent else 'Duration search retains explicit MW overrides.')+' '+ ' '.join(adjustments)}

    if finalist_count:
        finalists=[];diagnostics=[]
        for row in [v for v in records if v['feasible']][:finalist_count]:
            point=tuple(row[k] for k in keys); r={**raw_candidates[point],'dispatch_policy':'autonomous_lp',rate_key:row[rate_key]}
            fixed={**settings,'finalist_count':0,'evaluations':8,**{k:[row[k],row[k]] for k in keys}}
            try:
                detailed=recommend(r,generation,price_text,fixed); diagnostics.append({'screening':row,'detailed':detailed['recommendation'],'closest':detailed['closest_candidate']})
                if detailed['recommendation'] is not None:finalists.append((detailed['recommendation'],detailed['selected_inputs']))
            except (ValueError,ArithmeticError,OverflowError) as exc:diagnostics.append({'screening':row,'error':str(exc)})
        result['screening_recommendation']=best;result['finalist_results']=diagnostics
        if finalists:
            best,selected=min(finalists,key=lambda v:score(v[0]));result.update(recommendation=best,closest_candidate=best,selected_inputs=selected)
        else:result['recommendation']=None
        result['method']+=' Detailed finalist stage: up to three feasible screening candidates re-evaluated with autonomous LP/MILP and tariff search; only successfully replayed candidates can be recommended.'
        result['finalist_count']=len(diagnostics)
    return result
