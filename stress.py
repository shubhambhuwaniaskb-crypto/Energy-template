"""Deterministic adverse-case tests; not a probabilistic P90 or lender certification."""
from engine import validate,load_profile,market_prices,energy,financial,ROOT
from cost_register import scaled
from decision import target_irr
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
from reconciliation import reconcile
import math
DEFAULT_STRESSES=[('Base',0,0,0,0,0),('Resource downside',-10,-10,0,0,0),('Wind downside',0,-20,0,0,0),('CAPEX overrun',0,0,10,0,0),('Higher borrowing rates',0,0,0,150,0),('Merchant price downside',0,0,0,0,-25),('Combined downside',-10,-10,10,150,-25)]

def run_stress(raw,generation=None,price_text=None,settings=None):
    x=validate(raw);n=8760*60//x['resolution']; profile=profile_for(x,generation,n)
    prices=market_prices(x,price_text) if needs_prices(x) else None
    opts=settings or {}; mode=opts.get('debt_mode','committed'); custom=opts.get('cases');cases=(DEFAULT_STRESSES+[('Charging price +25%',0,0,0,0,0,25,0,0),('Import availability -20%',0,0,0,0,0,0,-20,0),('Capacity fee -10%',0,0,0,0,0,0,0,-10),('Combined storage downside',0,0,10,150,0,25,-20,-10)] if is_storage(x) else DEFAULT_STRESSES) if custom is None else custom
    if mode not in ('fixed_schedule','committed','resize'):raise ValueError('Invalid stress debt mode.')
    baseline_energy,_,_=energy(x,profile,prices,details=False)
    baseline_fin=financial(x,baseline_energy);reconcile(x,baseline_energy,baseline_fin);baseline=baseline_fin['summary']; committed=baseline['debt'] if mode!='resize' else None
    if mode=='fixed_schedule' and x['refinance_enabled']:raise ValueError('Fixed amortisation mode currently requires refinancing disabled.')
    fixed=[a['principal'] for a in baseline_fin['annual']] if mode=='fixed_schedule' else None
    if not isinstance(cases,(list,tuple)) or not 1<=len(cases)<=20:raise ValueError('Enter 1–20 stress scenarios.')
    out=[]
    for case in cases:
        if not isinstance(case,(list,tuple)) or len(case) not in (6,9):raise ValueError('Each scenario requires name, solar %, wind %, CAPEX %, interest bps and market % changes; optional charging cost %, charging availability %, capacity fee %.')
        name=str(case[0])[:80];s,w,c,b,p=map(float,case[1:6]); cc,ca,cf=map(float,case[6:]) if len(case)==9 else (0.,0.,0.)
        if not all(math.isfinite(v) and -100<=v<=300 for v in (cc,ca,cf)) or ca>0:raise ValueError('Invalid standalone stress values.')
        if not all(math.isfinite(v) for v in (s,w,c,b,p)) or not all(-100<=v<=300 for v in (s,w,p)) or not -99<=c<=300 or not -500<=b<=2000:raise ValueError('Stress change outside supported bounds.')
        z=scaled(x,100+c) # all physical costs, including locked rows, should experience overrun
        if x['cost_mode']=='detailed':
            for old,new in zip(x['cost_rows'],z['cost_rows']):new['rate_cr']=old['rate_cr']*(1+c/100)
        for k in ('interest','pre_interest','refinance_rate'):z[k]=max(0.,z[k]+b/100)
        z['merchant_tariff']*=1+p/100;z['annual_prices']=[a*(1+p/100) for a in z['annual_prices']]
        prof=profile.copy();prof[...,0]*=1+w/100;prof[...,1]*=1+s/100
        pr=None if prices is None else prices*(1+p/100)
        if is_storage(z):
            z['charging_rate']*=1+cc/100
            if z['charging_source']=='paid_market':
                if pr is not None:pr=pr*(1+cc/100)
                else:z['merchant_tariff']*=1+cc/100;z['annual_prices']=[a*(1+cc/100) for a in z['annual_prices']]
            z['charging_profile']=[a*(1+ca/100) for a in z['charging_profile']];z['capacity_fee_lakh_mw_month']*=1+cf/100
        try:
            en,_,_=energy(z,prof,pr,details=False);f=financial(z,en,committed_debt=committed,fixed_principal=fixed);reconcile(z,en,f);v=f['summary'];out.append(dict(name=name,solar_change_pct=s,wind_change_pct=w,capex_change_pct=c,interest_change_bps=b,market_change_pct=p,charging_cost_change_pct=cc,charging_availability_change_pct=ca,capacity_fee_change_pct=cf,charging_cost_cr=sum(a.get('charging_energy_cost',0.) for a in en),capacity_fee_cr=sum(a.get('capacity_fee_revenue',0.) for a in f['annual']),capex=v['capex'],debt_cr=v['debt'],debt_residual=v['debt_residual'],debt_pct=v['effective_debt_pct'],min_dscr=v['min_dscr'],lender_min_dscr=v['lender_min_dscr'],llcr=v['llcr'],plcr=v['plcr'],dscr_breaches=v['dscr_breaches'],total_senior_cash_gap=v['total_senior_cash_gap'],years_with_senior_cash_gap=v['years_with_senior_cash_gap'],spv_irr=v['equity_irr'],group_irr=v['group_equity_irr'],selected_irr=target_irr(z,v),additional_equity=v['additional_equity'],senior_cash_gap=max(a['senior_cash_gap'] for a in f['annual']),funding_pass=v['funding_screen_pass'],contract_pass=v['hard_contract_pass'],decision_pass=v['decision_screen_pass'],penalty_cr=sum(a['penalty'] for a in f['annual']),life_shortfall_mwh=sum(a['shortfall_mwh'] for a in en),status='calculated'))
        except (ValueError,ArithmeticError) as e:out.append(dict(name=name,status='calculation failed',error=str(e)))
    return dict(cases=out,debt_mode=mode,baseline_debt_cr=baseline['debt'],method='Deterministic sensitivities at unchanged capacities and tariff. '+('Initial debt and base principal schedule held fixed; stressed interest recalculated. Cash gaps are reported, but assumed sponsor-funded in the accounting schedules; not a default waterfall. ' if mode=='fixed_schedule' else 'Initial senior debt commitment held fixed; sculpted repayments are recalculated, not a fixed amortisation covenant test. ' if mode=='committed' else 'Debt resized under selected policy. ' )+'Market shocks affect purchases and sales. Storage scenarios additionally stress charging cost, import availability and capacity fees. Not a probability distribution or actual P90.',return_basis=x['return_basis'])
