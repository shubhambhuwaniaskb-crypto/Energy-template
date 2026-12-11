"""Bounded C&I design/tariff selection and separate consumer banking accounts.
Fixed generation/export allocation; no statutory captive certification.
"""
import math
from ci_banking import num

def optimise(payload):
    from ci_banking import run
    opt=payload.get('optimisation',{});candidates=opt.get('candidates',[])
    if not isinstance(candidates,list) or not 1<=len(candidates)<=16:raise ValueError('Enter 1–16 explicit candidate designs/tariffs.')
    objective=opt.get('objective','min_tariff')
    if objective not in ('min_tariff','max_savings','min_capex'):raise ValueError('Invalid C&I objective.')
    minimum=num(opt.get('min_lifetime_savings_cr',0),'Minimum lifetime consumer savings',-1e9,1e9)
    raw=payload['inputs'];target=float(raw.get('target_irr',14));dscr=float(raw.get('target_dscr',1.3));rows=[];best=None;best_score=None
    for i,c in enumerate(candidates):
        if not isinstance(c,dict) or set(c)-{'solar_mwp','wind_mw','bess_mwh','charge_mw','discharge_mw','ppa_tariff'}:raise ValueError('Candidate may change only solar/wind MW, BESS MW/MWh and PPA tariff.')
        vals={k:num(v,k) for k,v in c.items()};inputs={**raw,**{k:v for k,v in vals.items() if k!='ppa_tariff'}};settings={**payload.get('settings',{})}
        if 'ppa_tariff' in vals:settings['ppa_tariff']=vals['ppa_tariff']
        if inputs.get('bess_mwh',0)==0:inputs.update(charge_mw=0,discharge_mw=0,battery_plan_mode='none',replace_year=0,mmra_bess=False)
        row={'candidate':i+1,**{k:inputs.get(k) for k in ('solar_mwp','wind_mw','bess_mwh','charge_mw','discharge_mw')},'tariff':settings.get('ppa_tariff',4)}
        try:
            result=run({**payload,'inputs':inputs,'settings':settings,'include_finance':True,'include_blocks':False,'year':1});s=result['finance']['summary'];saving=sum(a['consumer_savings_cr'] for a in result['annual']);irr=s['equity_irr'];ld=s.get('lender_min_dscr');qualified=irr is not None and irr+1e-7>=target and saving>=minimum-1e-7 and bool(s['debt_feasible']) and (s.get('debt',0)<=1e-7 or (ld is not None and ld>=dscr-1e-7)) and s.get('additional_equity',0)<=1e-7
            qualified=qualified and bool(s.get('senior_service_without_support',False)) and (s.get('evaluation_mode')!='credit_review' or bool(s.get('credit_review_pass',False))) and (not inputs.get('lender_require_reviewed_contract',False) or (inputs.get('commercial_review_confirmed',False) and s.get('hard_contract_pass') is True))
            row.update(credit_review_pass=s.get('credit_review_pass'),lifetime_savings_cr=saving,equity_irr=irr,lender_min_dscr=ld,capex_cr=s['capex'],debt_cr=s['debt'],qualified=qualified)
            score={'min_tariff':(row['tariff'],-saving,s['capex']),'max_savings':(-saving,row['tariff'],s['capex']),'min_capex':(s['capex'],row['tariff'],-saving)}[objective]
            if qualified and (best_score is None or score<best_score):best_score=score;best=row.copy()
        except (ValueError,ArithmeticError) as e:row.update(qualified=False,error=str(e))
        rows.append(row)
    return {'rows':rows,'recommendation':best,'objective':objective,'target_irr':target,'target_dscr':dscr,'min_lifetime_savings_cr':minimum,'method':'Full lifetime banking and SPV finance for each submitted discrete candidate; no global optimum or interpolated tariff claim.'}

def captive_test(consumers,ownership_target,consumption_target,eligible_generation):
    ownership_target=num(ownership_target,'Required ownership %',0,100);consumption_target=num(consumption_target,'Required consumption %',0,100);eligible_generation=num(eligible_generation,'Eligible generation denominator MWh');ownership=sum(num(v['ownership_pct'],'Ownership %',0,100) for v in consumers)
    if ownership>100+1e-8:raise ValueError('Consumer ownership exceeds 100%.')
    delivered=sum(num(v['eligible_consumption_mwh'],'Eligible consumption MWh') for v in consumers)
    ratio=100*delivered/eligible_generation if eligible_generation else None
    return dict(ownership_pct=ownership,consumption_pct=ratio,ownership_target_pct=ownership_target,consumption_target_pct=consumption_target,threshold_pass=ownership>=ownership_target and ratio is not None and ratio>=consumption_target,note='Arithmetic threshold screen only; not a statutory captive compliance determination. Verify ownership definitions, eligible generation and consumption, proportionality, timing and applicable rules separately.')

def multi(payload):
    from ci_banking import run
    cs=payload.get('consumers',[]);raw=payload['inputs']
    if not isinstance(cs,list) or not 1<=len(cs)<=8:raise ValueError('Enter 1–8 consumers.')
    if raw.get('bess_mwh',0)>0:raise ValueError('Multiple-consumer mode currently requires zero shared physical BESS.')
    if sum(num(c['generation_share_pct'],'Generation share',0,100) for c in cs)>100+1e-8:raise ValueError('Consumer generation allocation exceeds 100%.')
    if abs(sum(float(c['generation_share_pct']) for c in cs)-100)>1e-8:raise ValueError('Allocate exactly 100% of generation across consumers.')
    names=[str(c.get('name','')).strip() for c in cs]
    if any(not n for n in names) or len(set(names))!=len(names):raise ValueError('Enter unique consumer names.')
    rows=[];results=[]
    for c,name in zip(cs,names):
        share=num(c['generation_share_pct'],'Generation share',1e-8,100)/100
        # Fixed proportional generation and grid ratings avoid duplicate injection.
        x={**raw,**{k:float(raw[k])*share for k in ('solar_mwp','wind_mw','pss_mw','connectivity_mw')}}
        if x.get('radial_network'):raise ValueError('Multiple-consumer mode currently requires common single-bus configuration.')
        q={**payload.get('settings',{}),**c.get('settings',{})};r=run({**payload,'inputs':x,'settings':q,'demand':c['demand'],'include_finance':False,'include_blocks':False})
        results.append({'name':name,'generation_share_pct':share*100,'annual':r['annual'],'summary':r['summary']});rows.append({'name':name,'generation_share_pct':share*100,**{k:r['summary'][k] for k in ('demand_mwh','renewable_delivery_mwh','grid_mwh','consumer_savings_cr','developer_gross_revenue_cr')}})
    keys=('generation_mwh','injection_mwh','demand_mwh','renewable_delivery_mwh','grid_mwh','consumer_savings_cr','developer_gross_revenue_cr','deposit_mwh','withdraw_mwh','bank_loss_mwh','expiry_mwh');annual=[{'year':y+1,**{k:sum(r['annual'][y][k] for r in results) for k in keys}} for y in range(len(results[0]['annual']))]
    return dict(rows=rows,consumers=results,annual=annual,method='Fixed proportional allocation with independent banking accounts. No shared battery or shared-bank transfer. Developer financial consolidation and legal captive validation are not performed.')
