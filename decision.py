"""Independent project/sponsor economics and conservative decision screening.
Money is INR crore; EPC margins are a share of ex-GST contract revenue.
"""
from cost_register import breakdown

DECISION_DEFAULTS=dict(epc_enabled=False,epc_scope_pct=100.,epc_margin_pct=10.,epc_tax_pct=25.,epc_cash_release_pct=100.,epc_lender_exclusion_pct=100.,return_basis='spv',sponsor_support_limit_cr=0.,strict_funding_screen=False)

def validate_decision(x):
    for k in ('epc_enabled','strict_funding_screen'):
        if not isinstance(x[k],bool):raise ValueError(f'{k} must be true or false.')
    for k in ('epc_scope_pct','epc_margin_pct','epc_tax_pct','epc_cash_release_pct','epc_lender_exclusion_pct'):
        if not 0<=x[k]<=100:raise ValueError(f'{k} must be 0–100%.')
    if x['epc_margin_pct']>=100:raise ValueError('EPC margin must be below 100%.')
    if x['sponsor_support_limit_cr']<0:raise ValueError('Sponsor support budget cannot be negative.')
    if x['return_basis'] not in ('spv','group'):raise ValueError('Return basis must be spv or group.')
    return x

def epc_cost(x):
    """Only solar, wind, BESS and grid EPC; land and other costs excluded."""
    net={}
    if x['epc_enabled']:
        for r in breakdown(x):
            if r['group'] in ('solar','wind','bess','grid'):
                net[r['group']]=net.get(r['group'],0.)+r['net_cr']*x['epc_scope_pct']/100
    gross=sum(net.values())*x['epc_margin_pct']/100
    return net,gross,gross*x['epc_lender_exclusion_pct']/100

def epc_schedule(x,construction,parts):
    net,margin,excluded=epc_cost(x)
    for row in construction:
        contract=sum(v*row.get('capex_'+k,0.)/parts[k] for k,v in net.items() if parts.get(k,0)>0)
        profit=contract*x['epc_margin_pct']/100; tax=profit*x['epc_tax_pct']/100
        row.update(epc_contract_ex_gst=contract,epc_execution_cost=contract-profit,epc_gross_profit=profit,epc_tax=tax,epc_net_profit=profit-tax,epc_cash_to_developer=(profit-tax)*x['epc_cash_release_pct']/100)
    return excluded

def target_flows(x,f):
    return f['group_cashflows'] if x['return_basis']=='group' else f['equity_cashflows']

def target_irr(x,s):
    return s['group_equity_irr'] if x['return_basis']=='group' else s['equity_irr']

def credit_review_issues(x,s):
    issues=[]
    if x.get('project_bg_amount_cr',0)>0:issues.append('External project BG cash flows shown in separate developer ledger; SPV funding and tariff optimisation exclude this external facility.')
    if x.get('grid_limit_mode')!='explicit' or min(x['pss_mw'],x['connectivity_mw'])<=0:issues.append('Explicit positive PSS and connectivity required.')
    if x.get('business_vertical','utility')=='utility' and (not x['tender_rules']['enabled'] or not x['tender_rules']['confirmed'] or not any(r['hard'] for r in x['tender_rules']['rules']) or s.get('hard_contract_pass') is not True):issues.append('Reviewed tender and all hard contract checks required.')
    if x.get('business_vertical','utility')!='utility' and (not x.get('commercial_review_confirmed') or s.get('hard_contract_pass') is not True):issues.append('Confirm this vertical’s commercial agreement and satisfy its modeled obligations.')
    if not s['funding_screen_pass'] or not s.get('senior_service_without_support',False):issues.append('Funding and senior debt service checks must pass.')
    if x['merchant_enabled'] and x['lender_merchant_recognition_pct']>=100:issues.append('Set lender merchant recognition below 100% for this conservative screen.')
    if x['insurance_basis']!='replacement_cost':issues.append('Use asset-based insurance for credit review.')
    if x['bess_mwh']>0 and x['battery_plan_mode']=='legacy':issues.append('Use an explicit battery lifecycle plan.')
    if x['bess_mwh']>0 and (x['battery_cycle_fade_pct_per_1000']<=0 or x['battery_retirement_efc']<=0):issues.append('Enter OEM cycle ageing and lifetime throughput limits.')
    env=x.get('environmental_markets') or {}
    if any(c.get('collateral_pct',0)>0 for c in env.get('vppas',[])):
        issues.append('VPPA collateral year-end balance is funded in annual SPV accounts; intra-year liquidity and forward-value margin remain unverified, so strict credit qualification is blocked.')
    if x.get('business_vertical')!='ci' and x.get('bess_mwh',0)>0 and x.get('project_type')!='standalone_bess' and x.get('merchant_enabled') and x.get('battery_merchant_enabled') and x.get('dispatch_policy')!='autonomous_lp':
        issues.append('Renewable merchant BESS requires autonomous LP for strict credit review; fast or priority dispatch is screening only.')
    if x.get('bess_mwh',0)>0 and x.get('project_type')!='standalone_bess' and x.get('merchant_enabled') and x.get('battery_merchant_enabled') and x.get('business_vertical')!='ci' and any(p!='autonomous annual LP' for p in s.get('actual_dispatch_policies',[])):issues.append('Actual selected dispatch includes non-LP fallback; autonomous LP credit qualification blocked.')
    if x.get('business_vertical')=='vppa' and (any(c.get('volume_mode')=='fixed' or c.get('period')!='block' for c in env.get('vppas',[])) or env.get('certificate',{}).get('issuance_lag_months',0)>0):issues.append('Environmental dispatch uses a screening approximation for fixed-volume, periodic netting or delayed certificates.')
    return issues

def funding_ok(x,s):
    if x.get('evaluation_mode')=='credit_review' and credit_review_issues(x,s):return False
    return s['debt_feasible'] and (not x['strict_funding_screen'] or s['funding_screen_pass']) and (not x.get('lender_require_reviewed_contract',False) or ((x['tender_rules']['enabled'] and x['tender_rules']['confirmed'] if x.get('business_vertical','utility')=='utility' else x.get('commercial_review_confirmed')) and s.get('hard_contract_pass') is True))

def screening(x,s,rows):
    support=sum(r['additional_equity'] for r in rows)
    terminal=rows[-1]['closing_ccd']+rows[-1]['closing_ncd']+rows[-1]['ccd_interest_payable']+rows[-1]['ncd_interest_payable']
    cash_gap=max((r.get('cash_need_before_support',0.) for r in rows),default=0.)
    s.update(terminal_sponsor_obligations=terminal,peak_annual_support=cash_gap,sponsor_support_budget=x['sponsor_support_limit_cr'],funding_screen_pass=bool(s['debt_feasible'] and support<=x['sponsor_support_limit_cr']+1e-6 and terminal<=1e-6),senior_service_without_support=not any(r.get('senior_cash_gap',0.)>1e-6 for r in rows),contract_screen_pass=all(r.get('tender_screen_pass',True) for r in rows),hard_contract_pass=all(r.get('tender_pass',True) for r in rows) if x['tender_rules']['enabled'] else None)
    s['actual_dispatch_policies']=[r.get('dispatch_policy_used','not recorded') for r in rows]
    vertical=x.get('business_vertical','utility')
    reviewed=x['tender_rules']['confirmed'] if vertical=='utility' else x.get('commercial_review_confirmed',False)
    if vertical=='ci':s['hard_contract_pass']=True  # modeled banking rules reconciled; commercial agreement review remains separate
    if vertical=='vppa':s['hard_contract_pass']=all(r.get('vppa_fixed_shortfall_mwh',0.)<=1e-6 for r in rows)
    s['business_vertical']=vertical
    s['financial_statement_basis']='Annual SPV accounts; monthly operating bridge only'
    s['vppa_collateral_in_spv_funding']=True
    s['vppa_collateral_funding_basis']='Annual closing restricted cash; actual monthly collateral movements in liquidity bridge, not independently funded monthly.'
    s['supplementary_vppa_peak_posted_collateral_cr']=max((m.get('vppa_collateral_closing_cr',0.) for r in rows for m in r.get('environmental_monthly',[])),default=0.)
    s['credit_review_issues']=credit_review_issues(x,s)
    s['credit_review_pass']=not s['credit_review_issues']
    s['evaluation_mode']=x.get('evaluation_mode','screening')
    s['decision_screen_pass']=bool(s['funding_screen_pass'] and s['senior_service_without_support'] and s['hard_contract_pass'] is True and reviewed and target_irr(x,s) is not None and target_irr(x,s)>=x['target_irr']-1e-5 and s['developer_funding']>1e-6 and (x.get('evaluation_mode')!='credit_review' or s['credit_review_pass']))
