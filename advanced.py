"""Advanced workbench: explicit assumptions, no private data or automatic tender overrides."""
import numpy as np
from datetime import date
from finance3 import monthshift, financial
from engine import validate, profile_for, market_prices, energy
from standalone import needs_prices
from reconciliation import reconcile
from cost_register import scaled
from decision import target_irr


def monthly_bridge(result,x):
    """Annual anchored monthly statements. Actual operating revenue/cost timing, other flows spread evenly.
    Not a new monthly tax/debt/funding solver; negative cash is a diagnostic, not automatically funded.
    """
    prev=result['cod_balance'];cod=date.fromisoformat(x['cod_date']);out=[]
    stocks=['net_ppe','land','lease_prepaid_balance','working_capital','dsra','mmra_balance','deferred_tax_asset','closing_debt','closing_ccd','closing_ncd','ccd_interest_payable','ncd_interest_payable','deferred_tax_liability','share_capital','retained_earnings']
    flow=['om','lease','insurance','bg_fee','other_income','depreciation','interest','ccd_interest','ncd_interest','tax','deferred_tax','refinance_fees_capitalised','principal','replacement_capex','additional_equity','dividend']
    cash=prev['closing_cash']
    for y,r in enumerate(result['annual']):
        months=r['monthly_operating_energy'];settle=r.get('standalone_monthly_settlement',[])
        actual=[]
        for i,m in enumerate(months):
            fee=(settle[i].get('capacity_fee_cr') if settle else None);fee=r['capacity_fee_revenue']/12 if fee is None else fee
            p=(settle[i]['capacity_shortfall_penalty_cr'] if settle else 0)+(r['penalty']-r.get('capacity_shortfall_penalty_cr',0))/12
            rev=m['ppa_energy_revenue_cr']+m['merchant_revenue_cr']+fee+sum(m.get(k,0) for k in ('vppa_receipts_cr','certificate_revenue_cr','other_credit_revenue_cr'));charges=m['green_cost_cr']+m['charging_cost_cr']+m['delivery_and_merchant_fees_cr']+sum(m.get(k,0) for k in ('vppa_payments_cr','certificate_cost_cr','other_credit_cost_cr'));actual.append((rev,charges,p))
        cumulative=0.;start=prev
        for i,(rev,charges,p) in enumerate(actual):
            w=(i+1)/12; delta=rev-charges-p-(r['revenue']-r['charges']-r['penalty'])/12;cumulative+=delta
            a={k:r[k]/12 for k in flow};a.update(year=y+1,month=i+1,date=monthshift(cod,y*12+i+1).isoformat(),revenue=rev,charges=charges,penalty=p,ebitda=r['ebitda']/12+delta,pbt=r['pbt']/12+delta,pat=r['pat']/12+delta,cfo=r['cfo']/12+delta,cfi=r['cfi']/12,cff=r['cff']/12,opening_cash=cash)
            prior_coll=out[-1].get('restricted_vppa_collateral_cr',0.) if out else 0.
            em=r.get('environmental_monthly',[])
            a['restricted_vppa_collateral_cr']=em[i]['vppa_collateral_closing_cr'] if em else 0.
            a['cfi']+=r.get('restricted_vppa_collateral_change_cr',0.)/12-(a['restricted_vppa_collateral_cr']-prior_coll)
            a['closing_cash']=cash+a['cfo']+a['cfi']+a['cff'];cash=a['closing_cash']
            for k in stocks:a[k]=start.get(k,0)+(r[k]-start.get(k,0))*w
            a['retained_earnings']+=cumulative
            a['total_assets']=sum(a[k] for k in stocks[:7])+cash+a['restricted_vppa_collateral_cr']
            a['total_liabilities']=sum(a[k] for k in stocks[7:13]);a['total_equity']=a['share_capital']+a['retained_earnings'];a['balance_sheet_check']=a['total_assets']-a['total_liabilities']-a['total_equity']
            if abs(a['balance_sheet_check'])>1e-5*max(1,abs(a['total_assets'])):raise ValueError('Monthly bridge balance failed.')
            a['indicative_cash_gap']=max(0,-cash);out.append(a)
        if abs(cash-r['closing_cash'])>1e-5*max(1,abs(cash)):raise ValueError('Monthly bridge annual cash reconciliation failed.')
        prev=r
    return {'rows':out,'max_balance_error':max(abs(a['balance_sheet_check']) for a in out),'max_indicative_cash_gap_cr':max(a['indicative_cash_gap'] for a in out),'method':'Actual monthly operating revenue and variable charges; other annual flows and stock movements allocated evenly. Annual finance assumptions preserved; not a monthly debt, tax, working-capital or cash waterfall solver.'}


def probability(raw,generation,price_text,settings):
    x=validate(raw);n=8760*60//x['resolution'];p=profile_for(x,generation,n);pr=market_prices(x,price_text) if needs_prices(x) else None
    if x['refinance_enabled']:raise ValueError('Fixed debt probability mode requires refinancing disabled.')
    count=int(settings.get('samples',20));sd=np.array(settings.get('std_pct',[]),dtype=float);corr=np.array(settings.get('correlation',[]),dtype=float)
    if not 5<=count<=100 or sd.shape!=(4,) or not np.isfinite(sd).all() or np.any(sd<0) or np.any(sd>50) or corr.shape!=(4,4) or not np.isfinite(corr).all() or not np.allclose(corr,corr.T) or not np.allclose(np.diag(corr),1) or np.min(np.linalg.eigvalsh(corr))<-1e-9:raise ValueError('Enter 5–100 samples, 4 standard deviations (0–50%) and a positive semidefinite 4×4 correlation matrix.')
    rng=np.random.default_rng(int(settings.get('seed',42)));draw=rng.multivariate_normal(np.zeros(4),corr,size=count)*sd/100;draw=np.clip(draw,-.95,2)
    en=energy(x,p,pr,False)[0];base=financial(x,en);reconcile(x,en,base);debt=base['summary']['debt'];principal=[r['principal'] for r in base['annual']];rows=[]
    for i,(s,w,m,c) in enumerate(draw):
        try:
            z=scaled(x,100*(1+c))
            if x['cost_mode']=='detailed':
                for old,new in zip(x['cost_rows'],z['cost_rows']):new['rate_cr']=old['rate_cr']*(1+c)
            z['merchant_tariff']*=1+m;z['annual_prices']=[a*(1+m) for a in z['annual_prices']];prof=p.copy();prof[...,0]*=1+w;prof[...,1]*=1+s
            for j,k in enumerate(('wind_profile_basis','solar_profile_basis')):
                if z[k]=='net_ac':prof[...,j]=np.minimum(1,prof[...,j])
            e=energy(z,prof,None if pr is None else pr*(1+m),False)[0];f=financial(z,e,committed_debt=debt,fixed_principal=principal);reconcile(z,e,f);v=f['summary'];rows.append(dict(sample=i+1,solar_shock_pct=s*100,wind_shock_pct=w*100,market_shock_pct=m*100,capex_shock_pct=c*100,irr=target_irr(z,v),generation_mwh=sum(a['generation_mwh'] for a in e),min_dscr=v['min_dscr'],additional_equity_cr=v['additional_equity'],contract_pass=v['hard_contract_pass'],status='calculated'))
        except (ValueError,ArithmeticError) as exc:rows.append(dict(sample=i+1,status='failed',error=str(exc)))
    valid=[r for r in rows if r['status']=='calculated'];irrs=[r['irr'] for r in valid if r['irr'] is not None];gens=[r['generation_mwh'] for r in valid]
    def q(a,p):return float(np.percentile(a,p)) if a else None
    return dict(rows=rows,samples=count,calculated=len(valid),defined_irr=len(irrs),p50_irr=q(irrs,50),p90_exceedance_irr=q(irrs,10),p50_generation_mwh=q(gens,50),p90_exceedance_generation_mwh=q(gens,10),target_irr_success_fraction=sum(v>=x['target_irr'] for v in irrs)/count,dscr_breach_fraction=sum(r['min_dscr'] is not None and r['min_dscr']<x['target_dscr']-1e-6 for r in valid)/count,unresolved_fraction=(count-len(valid))/count,undefined_irr_fraction=(len(valid)-len(irrs))/count,baseline_debt_cr=debt,method='User-assumed correlated Gaussian lifetime level shocks; clipped at -95%/+200%, fixed base debt/principal. Quantiles conditional on calculated/defined samples; not independently validated resource P90 or stochastic dispatch.')


def lifecycle(raw,generation,price_text,settings):
    from capacity import recommend
    strategies=settings.get('strategies',[{'battery_plan_mode':'none'},{'battery_plan_mode':'annual','augmentation_target_pct':90,'augmentation_interval':1},{'battery_plan_mode':'periodic','augmentation_target_pct':90,'augmentation_interval':3}]);cfg=settings.get('capacity',{})
    if not isinstance(strategies,list) or not 1<=len(strategies)<=6:raise ValueError('Enter 1–6 augmentation strategies.')
    if raw.get('standalone_merchant'):raise ValueError('Merchant-only projects need a different objective; use fixed-design calculation.')
    rows=[];winner=None;objective=cfg.get('objective','min_capex')
    for i,s in enumerate(strategies):
        if set(s)-{'battery_plan_mode','augmentation_target_pct','augmentation_interval','augmentation_start','augmentation_schedule','replace_year'}:raise ValueError('Only battery strategy fields may vary.')
        try:
            q=recommend({**raw,**s},generation,price_text,cfg);r=q['recommendation'];rows.append(dict(strategy=i+1,settings=s,feasible=r is not None,recommendation=r,evaluated=q['evaluated']))
            if r:
                key=(r['capex'] if objective=='min_capex' else r['capacity_fee_lakh_mw_month'] if objective=='min_capacity_fee' else r['tariff'],r['capex'])
                if winner is None or key<winner[0]:winner=(key,q['selected_inputs'],r)
        except (ValueError,ArithmeticError) as exc:rows.append(dict(strategy=i+1,settings=s,feasible=False,error=str(exc)))
    return dict(rows=rows,recommendation=winner[2] if winner else None,selected_inputs=winner[1] if winner else None,method='Nested bounded capacity and tariff optimisation across explicitly enumerated lifetime augmentation strategies. No global optimality proof.')
