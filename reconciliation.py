"""Independent cross-module acceptance checks (INR Cr, MWh)."""
import math
from standalone import capacity_fee, capacity_penalty
from datetime import date

def reconcile(x,en,f):
    errors={}; checks=0
    def check(name,a,b):
        nonlocal checks
        checks+=1; a=float(a);b=float(b);err=abs(a-b)
        if not math.isfinite(a) or not math.isfinite(b):raise ValueError('Non-finite reconciliation: '+name)
        errors[name]=max(errors.get(name,0.),err)
        if err>1e-6+1e-9*max(abs(a),abs(b)):raise ValueError(f'Reconciliation failed: {name}, {a:.10g} != {b:.10g}')
    if len(en)!=len(f['annual']) or len(en)!=x['years']:raise ValueError('Reconciliation failed: annual schedule length.')
    for i,(e,r) in enumerate(zip(en,f['annual'])):
        check('annual energy conservation',e['generation_mwh']+e['opening_soc_mwh']+e.get('green_purchase_mwh',0)+e.get('charging_import_mwh',0),e['supplied_mwh']+e['sold_mwh']+e['curtailed_mwh']+e['loss_mwh']+e['closing_soc'])
        check('annual SOC',e['opening_soc_mwh']+e['charge_mwh']*e['battery_charge_efficiency_pct']/100-e['discharge_mwh']/(e['battery_discharge_efficiency_pct']/100),e['closing_soc'])
        if i:check('interyear SOC',en[i-1]['closing_soc'],e['opening_soc_mwh']+e['capacity_loss_mwh'])
        check('PPA revenue',r['ppa_revenue'],e['supplied_mwh']*r['tariff']/10000+capacity_fee(x,e,i))
        check('capacity fee',r.get('capacity_fee_revenue',0),capacity_fee(x,e,i))
        check('charging cost',e.get('charging_energy_cost',0),e.get('charging_import_mwh',0)*(e.get('charging_realised_tariff') or 0)/10000)
        check('merchant revenue',r['merchant_revenue'],e['merchant_revenue'])
        check('merchant realised price',e['merchant_revenue'],e['sold_mwh']*(e['realised_excess_tariff'] or 0)/10000)
        check('green realised price',e.get('green_purchase_cost',0),e.get('green_purchase_mwh',0)*(e.get('green_realised_tariff') or 0)/10000)
        groups={};pen=0.
        for rule in e.get('tender_assessments',[]):
            val=rule['tariff_mwh']*r['tariff']/10000+rule['fixed_cr']
            if rule['group']:groups[rule['group']]=max(groups.get(rule['group'],0.),val)
            else:pen+=val
        check('penalty',r['penalty'],(pen+sum(groups.values()) if 'tender_assessments' in e else e['shortfall_mwh']*(r['tariff']*x['penalty']+x['dsm_charge'])/10000)+capacity_penalty(x,e,i))
        if 'standalone_monthly_energy' in e:
            m=e['standalone_monthly_energy'];check('monthly delivery',sum(v['delivered_mwh'] for v in m),e['supplied_mwh']);check('monthly charging',sum(v['charging_mwh'] for v in m),e['charging_import_mwh']);check('monthly charging cost',sum(v['charging_cost_cr'] for v in m),e['charging_energy_cost']);check('monthly shortage',sum(v['shortfall_mwh'] for v in m),e['shortfall_mwh'])
        if r.get('monthly_operating_energy'):
            months=r['monthly_operating_energy']
            for key,annual in [('generation_mwh',e['generation_mwh']),('delivered_mwh',e['supplied_mwh']),('merchant_mwh',e['sold_mwh']),('green_purchase_mwh',e.get('green_purchase_mwh',0)),('charging_import_mwh',e.get('charging_import_mwh',0)),('ppa_energy_revenue_cr',r['ppa_energy_revenue']),('merchant_revenue_cr',e['merchant_revenue']),('green_cost_cr',e.get('green_purchase_cost',0)),('charging_cost_cr',e.get('charging_energy_cost',0))]:check('monthly '+key,sum(m[key] for m in months),annual)
        if 'environmental_monthly' in e:
            from environmental import FIELDS
            for k in FIELDS:check('environmental monthly '+k,sum(m[k] for m in e['environmental_monthly']),e[k]);check('environmental finance '+k,r[k],e[k])
            check('environmental revenue',e['environmental_revenue_cr'],e['vppa_receipts_cr']+e['certificate_revenue_cr']+e['other_credit_revenue_cr'])
            check('environmental cost',e['environmental_cost_cr'],e['vppa_payments_cr']+e['certificate_cost_cr']+e['other_credit_cost_cr'])
            old=f['annual'][i-1].get('restricted_vppa_collateral_cr',0.) if i else 0.
            check('VPPA restricted collateral',r['restricted_vppa_collateral_cr'],old+e['vppa_collateral_posted_cr']-e['vppa_collateral_released_cr'])
            check('VPPA collateral change',r['restricted_vppa_collateral_change_cr'],r['restricted_vppa_collateral_cr']-old)
        check('operating charges',r['charges'],(e['sold_mwh']*x['merchant_charge']+e['supplied_mwh']*(x['psm_charge']+x['transmission_charge']))/10000+e.get('green_purchase_cost',0)+e.get('charging_energy_cost',0)+e.get('environmental_cost_cr',0))
        check('EBITDA',r['ebitda'],r['revenue']-r['penalty']-r['om']-r['lease']-r['insurance']-r['bg_fee']-r['charges'])
        check('PAT',r['pat'],r['pbt']-r['total_tax'])
        check('net PPE',r['net_ppe'],(f['annual'][i-1]['net_ppe'] if i else f['cod_balance']['net_ppe'])+r['replacement_capex']-r['depreciation'])
        check('lender CFADS',r['lender_cfads'],r['cfads']-r['merchant_revenue_excluded']-r['unfunded_replacement_deduction']-e.get('environmental_lender_excluded_cr',0))
        if i:
            check('interyear cash',r['opening_cash'],f['annual'][i-1]['closing_cash'])
            check('interyear debt',r['opening_debt'],f['annual'][i-1]['closing_debt'])
        check('gross revenue',r['revenue'],r['ppa_revenue']+r['merchant_revenue']+e.get('environmental_revenue_cr',0))
        check('balance sheet',r['total_assets'],r['total_liabilities']+r['total_equity'])
        check('cash flow',r['closing_cash'],r['opening_cash']+r['cfo']+r['cfi']+r['cff'])
        check('debt rollforward',r['closing_debt'],r['opening_debt']+r['refinance_fees_capitalised']+r['refinance_topup']-r['principal'])
        check('debt service',r['debt_service'],r['principal']+r['interest'])
        if r['debt_service']>1e-9:
            check('DSCR',r['dscr'],r['cfads']/r['debt_service']);check('lender DSCR',r['lender_dscr'],r['lender_cfads']/r['debt_service'])
    for r in f['construction']:
        check('construction sources and uses',r['total_uses'],sum(r[k] for k in ('equity_draw','ccd_draw','ncd_draw','offtaker_equity_draw','debt_draw')))
        check('construction balance sheet',r['total_assets'],r['total_liabilities']+r['total_equity'])
    s=f['summary'];check('funded CAPEX',s['capex'],sum(r['total_uses'] for r in f['construction']))
    dates=[date.fromisoformat(d) for d in f['cashflow_dates']]
    for key,flows in [('equity_irr','equity_cashflows'),('project_irr','project_cashflows'),('group_equity_irr','group_cashflows')]:
        if s.get(key) is not None:
            rate=s[key]/100;terms=[v/(1+rate)**((d-dates[0]).days/365.) for v,d in zip(f[flows],dates)]
            # Independent dated cash flow residual, scale for near-flat cashflows.
            checks+=1; err=abs(sum(terms));errors[key+'_npv_residual_cr']=err
            if err>1e-5+1e-7*sum(map(abs,terms)):raise ValueError('XIRR residual failed: '+key)
    return dict(passed=True,checks=checks,max_absolute_errors=errors,years=len(en))
