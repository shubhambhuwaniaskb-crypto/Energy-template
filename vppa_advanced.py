"""Supplementary VPPA commercial screening (INR crore)."""
from copy import deepcopy
from collections import defaultdict
from environmental import num,integer,fields

def liquidity(rows):
    opening=0.; cumulative=0.; peak=0.; output=[]
    for r in rows:
        post=r['vppa_collateral_posted_cr']; release=r['vppa_collateral_released_cr']; close=r['vppa_collateral_closing_cr']
        if abs(opening+post-release-close)>1e-7:raise ValueError('Collateral roll-forward failed.')
        net=r['vppa_receipts_cr']-r['vppa_payments_cr']-post+release; cumulative+=net; peak=max(peak,-cumulative)
        entries=[dict(debit=d,credit=c,amount_cr=a) for d,c,a in [('Cash','VPPA settlement income',r['vppa_receipts_cr']),('VPPA settlement expense','Cash',r['vppa_payments_cr']),('Restricted collateral','Cash',post),('Cash','Restricted collateral',release)] if a>0]
        output.append(dict(year=r['year'],month=r['month'],opening_collateral_cr=opening,posted_cr=post,released_cr=release,closing_collateral_cr=close,net_cash_cr=net,cumulative_cash_cr=cumulative,illustrative_cash_journal=entries));opening=close
    return dict(rows=output,peak_cumulative_vppa_cash_deficit_cr=peak,peak_collateral_cr=max((r['closing_collateral_cr'] for r in output),default=0.),closing_collateral_cr=opening,method='VPPA-only cash ledger; year-end collateral reflected in annual SPV accounts; intra-year cash diagnostic only. Current payable proxy, not MTM margin.')

def mark_to_market(rows,contracts,cfg):
    fields(cfg,'as_of_month discount_rate_pct forward_reference_by_month termination_fee_cr collateral_threshold_cr')
    asof=integer(cfg.get('as_of_month',0),'as of month',0,len(rows));rate=num(cfg.get('discount_rate_pct',10),'discount rate',0,100)/100
    forwards=cfg.get('forward_reference_by_month');remaining=len(rows)-asof
    if not isinstance(forwards,list) or len(forwards)!=remaining:raise ValueError('Provide one forward reference price for each remaining month.')
    forwards=[num(v,'forward price',-1000,1000) for v in forwards];fee=num(cfg.get('termination_fee_cr',0),'termination fee');mapping={c['name']:c for c in contracts};cash=defaultdict(float);out=[];total=0.
    for i,(r,forward) in enumerate(zip(rows[asof:],forwards),start=asof+1):
        for a in r['vppa_contracts']:
            c=mapping[a['name']];ref=forward if c['reference']=='market' else c['fixed_reference']*(1+c['reference_escalation_pct']/100)**(r['year']-c['start_year']);v=a['financial_volume_mwh'];key=c['name']
            if c['period']=='annual':
                if asof%12:raise ValueError('Annual VPPA valuation requires year-end valuation date.')
                cash[(key,'v')]+=v;cash[(key,'weighted')]+=v*ref
                if r['month']!=12:continue
                v=cash.pop((key,'v'));weighted=cash.pop((key,'weighted'));ref=weighted/v if v else 0.
            if c['floor'] is not None:ref=max(ref,c['floor'])
            if c['cap'] is not None:ref=min(ref,c['cap'])
            flow=v*(a['strike']-ref)/10000;pv=flow/(1+rate)**((i-asof)/12);total+=pv
            out.append(dict(month_index=i,name=key,forecast_volume_mwh=v,reference_inr_kwh=ref,settlement_cr=flow,pv_cr=pv))
    # Fixed forward path roll-forward at each month-end, after settlement. No netting across counterparties.
    threshold=num(cfg.get('collateral_threshold_cr',0),'collateral threshold');margin_rows=[];prior={c['name']:0. for c in contracts};base={c['name']:sum(a['pv_cr'] for a in out if a['name']==c['name']) for c in contracts};opening=base.copy();step=(1+rate)**(1/12)
    for i in range(asof,len(rows)+1):
        for c in contracts:
            name=c['name'];flow=sum(a['settlement_cr'] for a in out if a['name']==name and a['month_index']==i);close=sum(a['settlement_cr']/(1+rate)**((a['month_index']-i)/12) for a in out if a['name']==name and a['month_index']>i)
            unwind=0. if i==asof else opening[name]*(step-1);residual=opening[name]+unwind-(flow if i>asof else 0.)-close
            if abs(residual)>1e-6:raise ValueError('Forward value roll-forward failed.')
            target=max(0.,-close-threshold)*c['collateral_pct']/100;post=max(0.,target-prior[name]);release=max(0.,prior[name]-target)
            margin_rows.append(dict(month_index=i,name=name,opening_forward_value_cr=opening[name],discount_unwind_cr=unwind,forecast_settlement_cr=flow,closing_forward_value_cr=close,margin_posted_cr=post,margin_released_cr=release,margin_balance_cr=target,rollforward_error_cr=residual));opening[name]=close;prior[name]=target
    return dict(rows=out,forward_margin_rows=margin_rows,summary=dict(indicative_mtm_cr=total,termination_value_after_fee_cr=total-fee,as_of_month=asof,peak_forecast_margin_cr=max((sum(a['margin_balance_cr'] for a in margin_rows if a['month_index']==i) for i in range(asof,len(rows)+1)),default=0.)),method='Discounted forecast settlement; monthly approximation of block settlement; excludes credit, penalties, collateral interest and optionality; not statutory fair value.')

def registry_check(rows,records):
    if not isinstance(records,list) or len(records)>100000:raise ValueError('Registry records must be an array of at most 100000 entries.')
    limits={};actual=defaultdict(float);seen=set();out=[]
    for r in rows:
        y,m=r['year'],r['month'];limits[(y,m,'merchant_sale')]=r['certificate_sold_units']
        for a in r['vppa_contracts']:limits[(y,m,'VPPA:'+a['name'])]=a['allocated_mwh']
    for r in records:
        fields(r,'record_id year month purpose units');rid=str(r.get('record_id','')).strip();key=(integer(r.get('year',0),'year',1,100),integer(r.get('month',0),'month',1,12),str(r.get('purpose','')))
        if not rid or rid in seen:raise ValueError('Duplicate or blank registry record ID.')
        if key not in limits:raise ValueError('Registry record has no matching modelled allocation.')
        seen.add(rid);actual[key]+=num(r.get('units',0),'registry units')
    for (y,m,purpose),expected in limits.items():
        observed=actual[(y,m,purpose)];out.append(dict(year=y,month=m,purpose=purpose,model_units=expected,reported_units=observed,variance_units=observed-expected,matched=abs(observed-expected)<=1e-6))
    return dict(rows=out,summary=dict(records=len(records),matched=all(r['matched'] for r in out),unmatched_period_allocations=sum(not r['matched'] for r in out)),method='Offline comparison against modelled allocations; no registry authentication or issuance/retirement; IDs do not prove serial uniqueness.')

def allocation_search(payload,calculate):
    cfg=payload.get('allocation',{});fields(cfg,'candidates objective require_no_attribute_shortfall');candidates=cfg.get('candidates');objective=cfg.get('objective','target_npv')
    if not isinstance(candidates,list) or not 1<=len(candidates)<=32 or objective not in ('target_npv','irr'):raise ValueError('Enter 1–32 candidates and target_npv or irr objective.')
    rows=[];winner=None
    for i,c in enumerate(candidates):
        try:
            fields(c,'name commercial_mode inputs settings dispatch_policy');p=deepcopy(payload);p['mode']='calculate';p['commercial_mode']=c.get('commercial_mode',p.get('commercial_mode','merchant'));p['dispatch_policy']=c.get('dispatch_policy',p.get('dispatch_policy','priority'));overrides=c.get('inputs',{})
            fields(overrides,'bid_mw tariff annual_cuf annual_min annual_max min_profile max_profile dispatch_mode solar_cuf_cap monthly_cuf penalty_mode');p['inputs'].update(overrides);p['settings']=c.get('settings',p['settings']);f=calculate(p);s=f['summary'];short=sum(a.get('vppa_fixed_shortfall_mwh',0) for a in f['annual']);irr=s['return_irr'];qualified=bool(irr is not None and irr>=f['effective_inputs']['target_irr']-1e-6 and s['funding_qualified'] and s['senior_service_without_support'] and (s['lender_min_dscr'] is None or s['lender_min_dscr']>=f['effective_inputs']['target_dscr']-1e-6) and s['contract_screen_pass'] and (not cfg.get('require_no_attribute_shortfall',True) or short<=1e-6));r=dict(index=i+1,name=c.get('name',f'Candidate {i+1}'),irr=irr,target_npv_cr=s['target_npv_cr'],lender_min_dscr=s['lender_min_dscr'],attribute_shortfall_mwh=short,qualified=qualified,physical_ppa_mwh=sum(a['supplied_mwh'] for a in f['annual']),merchant_mwh=sum(a['sold_mwh'] for a in f['annual']),vppa_allocated_mwh=sum(a['vppa_allocated_mwh'] for a in f['annual']))
            score=r['target_npv_cr'] if objective=='target_npv' else irr
            if qualified and score is not None and (winner is None or score>(winner['target_npv_cr'] if objective=='target_npv' else winner['irr'])):winner=r
        except (ValueError,TypeError,KeyError,ArithmeticError,IndexError) as e:r=dict(index=i+1,qualified=False,error=str(e))
        rows.append(r)
    return dict(rows=rows,recommendation=winner,method='Bounded candidates, physical dispatch recalculated per candidate; not global joint optimization.')
