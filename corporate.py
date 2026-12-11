"""Corporate finance workbench. INR crore, MWh, monthly periods. Explicit cash overlays,
not a replacement for the existing annual statutory/accounting finance engine."""
import math
from datetime import date
import numpy as np
from finance3 import monthshift, dated_npv, xirr

EPS=1e-8

def n(v,label='value',lo=0,hi=1e12):
    if isinstance(v,bool):raise ValueError(f'{label}: numeric value required')
    x=float(v)
    if not math.isfinite(x) or not lo<=x<=hi:raise ValueError(f'{label}: outside permitted range')
    return x

def integer(v,label,lo,hi):
    x=n(v,label,lo,hi)
    if x!=int(x):raise ValueError(f'{label}: integer required.')
    return int(x)

def dt(v):
    d=date.fromisoformat(v)
    if d.day!=1:raise ValueError('Monthly dates must use YYYY-MM-01.')
    return d

def timeline(start,months):
    start=dt(start);m=int(n(months,'months',1,600))
    if m!=float(months):raise ValueError('Months must be integer.')
    return [monthshift(start,i) for i in range(m)]

def series(s,key,months,default=0,lo=0):
    a=s.get(key,default)
    if not isinstance(a,list):a=[a]*months
    if len(a)!=months:raise ValueError(f'{key}: expected {months} values')
    return [n(v,key,lo) for v in a]

def bg(s):
    dates=timeline(s['start'],s['months']);m=len(dates);rows=[dict(date=d.isoformat(),outstanding_cr=0.,opening_collateral_cr=0.,collateral_posted_cr=0.,collateral_released_cr=0.,collateral_applied_cr=0.,closing_collateral_cr=0.,commission_cr=0.,invoked_cr=0.,unsecured_invocation_paid_cr=0.) for d in dates]
    names=set();fac=s.get('guarantees',[])
    if len(fac)>200:raise ValueError('Maximum 200 guarantees.')
    for g in fac:
        name=str(g['name']).strip();issue,expiry=dt(g['issue']),dt(g['expiry']);amount=n(g['amount_cr']);margin=n(g.get('margin_pct',0),'margin',0,100)/100;fee=n(g.get('commission_pct',0),'commission',0,100)/100
        if not name or name in names or not dates[0]<=issue<expiry<=monthshift(dates[-1],1):raise ValueError('Unique BG names and issue/expiry within horizon required.')
        names.add(name);inv=dt(g['invocation_date']) if g.get('invocation_date') else None;iv=n(g.get('invocation_cr',0),'invocation',0,amount)
        if iv and (inv is None or not issue<=inv<expiry):raise ValueError('Invocation must be within active guarantee period.')
        bal=0.;out=0.
        for d,r in zip(dates,rows):
            r['opening_collateral_cr']+=bal
            if d==issue:out=amount;bal=amount*margin;r['collateral_posted_cr']+=bal
            if d==inv and iv:
                used=min(bal,iv);bal-=used;out-=iv;r['collateral_applied_cr']+=used;r['invoked_cr']+=iv;r['unsecured_invocation_paid_cr']+=iv-used
            if d==expiry:out=0.;r['collateral_released_cr']+=bal;bal=0.
            r['outstanding_cr']+=out;r['closing_collateral_cr']+=bal;r['commission_cr']+=out*fee/12
    for r in rows:
        r['cash_outflow_cr']=r['commission_cr']+r['collateral_posted_cr']-r['collateral_released_cr']+r['unsecured_invocation_paid_cr']
        r['collateral_check']=r['opening_collateral_cr']+r['collateral_posted_cr']-r['collateral_released_cr']-r['collateral_applied_cr']-r['closing_collateral_cr']
    return dict(rows=rows,peak_bg_cr=max(r['outstanding_cr'] for r in rows),peak_collateral_cr=max(r['closing_collateral_cr'] for r in rows),total_fee_cr=sum(r['commission_cr'] for r in rows),total_invocation_cr=sum(r['invoked_cr'] for r in rows),closing_collateral_cr=rows[-1]['closing_collateral_cr'],method='Month-start issue, invocation and expiry; commission on remaining active amount for month. Collateral applied to invocation is not charged twice; unsecured invocation assumed immediately paid. No interest or BG facility debt.')

PRIORITY=['statutory','opex','wc_debt','senior_interest','senior_principal','dsra','mmra','cash_sweep','subordinated','shareholder','dividend']
MANDATORY=set(PRIORITY[:5])
def waterfall(s):
    dates=timeline(s['start'],s['months']);m=len(dates);order=s.get('priority',PRIORITY)
    if sorted(order)!=sorted(PRIORITY) or order[-1]!='dividend' or any(order.index(k)>order.index('cash_sweep') for k in MANDATORY|{'dsra','mmra'}):raise ValueError('Priority must contain each named bucket once; mandatory payments and reserves before cash sweep, dividend last.')
    receipt=series(s,'receipts_cr',m);other=series(s,'external_funding_cr',m);bgflows=series(s,'bg_cash_outflow_cr',m,lo=-1e12)
    obligations={k:series(s,k+'_cr',m) for k in PRIORITY if k not in ('dividend','cash_sweep','dsra','mmra')}
    dsra=series(s,'dsra_target_cr',m);mmra=series(s,'mmra_target_cr',m);debt=n(s.get('opening_senior_debt_cr',sum(obligations['senior_principal'])));cash=n(s.get('opening_cash_cr',0));reserve=n(s.get('opening_dsra_cr',0));maintenance=n(s.get('opening_mmra_cr',0));mincash=n(s.get('min_cash_cr',0));sweep=n(s.get('cash_sweep_pct',0),'sweep',0,100)/100;div=n(s.get('dividend_pct',100),'dividend',0,100)/100;threshold=n(s.get('dividend_dscr',1.2),'DSCR',0,100);arrears={k:0. for k in obligations};rows=[]
    if sum(obligations['senior_principal'])>debt+EPS:raise ValueError('Scheduled principal exceeds opening senior debt.')
    for i,d in enumerate(dates):
        opening=cash;opening_debt=debt;opening_reserve=reserve;opening_mmra=maintenance;fund=receipt[i]+other[i];cash+=fund;bg_due=max(0,bgflows[i]);bg_refund=max(0,-bgflows[i]);cash+=bg_refund;bg_pay=min(cash,bg_due);cash-=bg_pay
        # BG cash due is a separate senior cash obligation, including any past unpaid amount.
        bg_arrears=(rows[-1]['bg_arrears_cr'] if rows else 0)+bg_due-bg_pay
        extra=min(cash,bg_arrears);cash-=extra;bg_pay+=extra;bg_arrears-=extra
        rel=max(0,reserve-dsra[i]);reserve-=rel;cash+=rel;mr=max(0,maintenance-mmra[i]);maintenance-=mr;cash+=mr
        due={k:arrears[k]+obligations[k][i] for k in obligations};due['senior_principal']=min(debt,due['senior_principal']);paid={k:0. for k in PRIORITY};draw=0.;service=obligations['senior_interest'][i]+min(opening_debt,obligations['senior_principal'][i]);cfads=receipt[i]-obligations['statutory'][i]-obligations['opex'][i]-obligations['wc_debt'][i]-bgflows[i];ratio=cfads/service if service>EPS else None
        for k in order:
            if k in due:
                if k in ('senior_interest','senior_principal'):
                    take=min(reserve,max(0,due[k]-cash));reserve-=take;cash+=take;draw+=take
                p=min(cash,due[k]);paid[k]=p;cash-=p;arrears[k]=due[k]-p
                if k=='senior_principal':debt-=p
            elif k=='dsra':paid[k]=min(cash,max(0,dsra[i]-reserve));cash-=paid[k];reserve+=paid[k]
            elif k=='mmra':paid[k]=min(cash,max(0,mmra[i]-maintenance));cash-=paid[k];maintenance+=paid[k]
            elif k=='cash_sweep':
                if sum(arrears.values())+bg_arrears<=EPS and reserve+EPS>=dsra[i] and maintenance+EPS>=mmra[i]:paid[k]=min(debt,max(0,cash-mincash)*sweep);cash-=paid[k];debt-=paid[k]
            elif k=='dividend':
                if sum(arrears.values())+bg_arrears<=EPS and reserve+EPS>=dsra[i] and maintenance+EPS>=mmra[i] and (ratio is None or ratio>=threshold):paid[k]=max(0,cash-mincash)*div;cash-=paid[k]
        check=opening+fund+bg_refund-bg_pay+rel+mr+draw-sum(paid.values())-cash
        rows.append(dict(date=d.isoformat(),opening_cash_cr=opening,receipts_cr=receipt[i],external_funding_cr=other[i],bg_paid_cr=bg_pay,bg_refund_cr=bg_refund,bg_arrears_cr=bg_arrears,cfads_cr=cfads,dscr=ratio,opening_debt_cr=opening_debt,closing_debt_cr=debt,opening_dsra_cr=opening_reserve,closing_dsra_cr=reserve,dsra_draw_cr=draw,dsra_release_cr=rel,opening_mmra_cr=opening_mmra,closing_mmra_cr=maintenance,mmra_release_cr=mr,closing_cash_cr=cash,mandatory_arrears_cr=sum(arrears[k] for k in MANDATORY)+bg_arrears,total_arrears_cr=sum(arrears.values())+bg_arrears,liquidity_gap_cr=sum(arrears.values())+bg_arrears+max(0,mincash-cash)+max(0,dsra[i]-reserve)+max(0,mmra[i]-maintenance),cash_check=check,**{k+'_paid_cr':v for k,v in paid.items()}))
    return dict(rows=rows,peak_liquidity_gap_cr=max(r['liquidity_gap_cr'] for r in rows),total_dividend_cr=sum(r['dividend_paid_cr'] for r in rows),closing_debt_cr=debt,closing_arrears_cr=rows[-1]['total_arrears_cr'],method='Cash-only monthly waterfall; explicit receipts, obligations, reserve targets and priority; no automatic new borrowing, tax accrual, interest recalculation after sweeps, or statutory financial statement restatement.')

def contract(s):
    dates=timeline(s['start'],s['months']);m=len(dates);delivery=series(s,'delivered_mwh',m);availability=series(s,'available_mwh',m);minimum=series(s,'minimum_offtake_mwh',m);tariff=n(s['tariff']);esc=n(s.get('escalation_pct',0),'escalation',-99,100)/100;top=n(s.get('take_or_pay_pct',100),'TOP',0,100)/100;pen=n(s.get('shortfall_penalty_per_kwh',0));lag=integer(s.get('payment_lag_months',0),'payment lag',0,60);recovery=n(s.get('collection_pct',100),'collection',0,100)/100;term=dt(s['termination_date']) if s.get('termination_date') else None;comp=n(s.get('termination_compensation_cr',0));rep=n(s.get('replacement_tariff',0));delay=integer(s.get('replacement_delay_months',0),'replacement delay',0,60);rows=[];receipts=[0.]*(m+lag);ar=0.
    for i,d in enumerate(dates):
        if delivery[i]>availability[i]+EPS:raise ValueError('Delivery exceeds available energy.')
        active=term is None or d<term;replacement=term is not None and d>=monthshift(term,delay);price=tariff*(1+esc)**(i//12) if active else (rep if replacement else 0.)
        if not active and not replacement and delivery[i]>EPS:raise ValueError('Delivery during contract vacancy.')
        extra=max(0,min(availability[i],minimum[i])-delivery[i])*top if active else 0.;short=max(0,minimum[i]-availability[i]) if active else 0.;energy=delivery[i]*price/10000;toprev=extra*price/10000;deduct=short*pen/10000;compensation=comp if d==term else 0.;net=energy+toprev+compensation-deduct;invoice=max(0,net);payable=max(0,-net);writeoff=invoice*(1-recovery);receipts[i+lag]+=invoice*recovery;col=receipts[i];opening=ar;ar+=invoice-writeoff-col
        rows.append(dict(date=d.isoformat(),tariff=price,delivered_mwh=delivery[i],take_or_pay_mwh=extra,developer_shortfall_mwh=short,energy_revenue_cr=energy,take_or_pay_revenue_cr=toprev,penalty_cr=deduct,termination_compensation_cr=compensation,net_contract_revenue_cr=net,invoice_cr=invoice,penalty_cash_payable_cr=payable,assumed_writeoff_cr=writeoff,collections_cr=col,closing_receivables_cr=ar,receivable_check=opening+invoice-writeoff-col-ar))
    return dict(rows=rows,total_net_revenue_cr=sum(r['net_contract_revenue_cr'] for r in rows),closing_receivables_cr=ar,collections_after_horizon_cr=sum(receipts[m:]),method='Monthly commercial overlay; minimum offtake limited to available energy, supplier shortfall penalty separate. Collection haircut recognised as immediate assumed write-off. Penalty excess paid in same month. Not automatically booked into annual SPV accounts.')

def valuation(s):
    dates=timeline(s['start'],s['months']);m=len(dates);fcf=series(s,'unlevered_fcf_cr',m,lo=-1e12);ecf=series(s,'buyer_equity_cf_cr',m,lo=-1e12);wacc=n(s['discount_pct'],'discount',0,100)/100;target=n(s['target_equity_irr_pct'],'target',0,100)/100;terminal=n(s.get('terminal_ev_cr',0));exit_eq=n(s.get('terminal_equity_cr',0));t0=dates[0];end=[monthshift(t0,i+1) for i in range(m)];ev=dated_npv([0]+fcf[:-1]+[fcf[-1]+terminal],[t0.isoformat()]+[d.isoformat() for d in end],wacc);bridge=ev-n(s.get('senior_debt_cr',0))-n(s.get('shareholder_debt_cr',0))+n(s.get('available_cash_cr',0))+n(s.get('wc_adjustment_cr',0),'WC adjustment',-1e12)-n(s.get('contingent_liabilities_cr',0));fees=n(s.get('transaction_cost_cr',0));maxprice=dated_npv([0]+ecf[:-1]+[ecf[-1]+exit_eq],[t0.isoformat()]+[d.isoformat() for d in end],target)-fees;price=n(s.get('offer_price_cr',max(0,maxprice)));flows=[-price-fees]+ecf[:-1]+[ecf[-1]+exit_eq];return dict(enterprise_value_cr=ev,equity_bridge_cr=bridge,max_equity_purchase_price_cr=maxprice,offer_price_cr=price,buyer_xirr_pct=xirr(flows,[t0.isoformat()]+[d.isoformat() for d in end]),buyer_target_npv_cr=dated_npv(flows,[t0.isoformat()]+[d.isoformat() for d in end],target),rows=[dict(date=d.isoformat(),unlevered_fcf_cr=f,buyer_equity_cf_cr=e) for d,f,e in zip(end,fcf,ecf)],method='Dated DCF and buyer equity price ceiling; unlevered and equity flows independently provided, post-tax if intended. Terminal values and transaction costs user inputs; no automatic tax or acquisition accounting.')

def schedule(balance,rate,tenor):
    r=rate/1200;payment=balance*r/(1-(1+r)**-tenor) if r else balance/tenor;out=[]
    for i in range(tenor):
        interest=balance*r;principal=balance if i==tenor-1 else min(balance,max(0,payment-interest));balance-=principal;out.append((interest,principal,balance))
    return out

def refinance(s):
    dates=timeline(s['start'],s['months']);m=len(dates);cfads=series(s,'cfads_cr',m,lo=-1e12);bal=n(s['debt_cr']);rate=n(s['existing_rate_pct'],'rate',0,100);tenor=integer(s['existing_tenor_months'],'tenor',1,m);disc=n(s.get('discount_pct',12),'discount',0,100)/100;min_ds=n(s.get('min_dscr',1.2),'DSCR',0,100);baseline=schedule(bal,rate,tenor);base=[sum(baseline[i][:2]) if i<tenor else 0. for i in range(m)];rows=[];best=None
    if len(s.get('candidates',[]))>100:raise ValueError('Maximum 100 refinancing candidates.')
    for i,c in enumerate(s.get('candidates',[])):
        at=integer(c['month'],'month',1,tenor);newtenor=integer(c['tenor_months'],'new tenor',1,m-at+1);newrate=n(c['rate_pct'],'rate',0,100);openbal=bal if at==1 else baseline[at-2][2];fee=openbal*n(c.get('fee_pct',0),'fee',0,100)/100;topup=n(c.get('topup_cr',0));financed=bool(c.get('finance_fee',False));newbal=openbal+topup+(fee if financed else 0);new=schedule(newbal,newrate,newtenor);service=base[:at-1]+[a+b for a,b,_ in new];service+=[0.]*(m-len(service));flow=[a-b for a,b in zip(base,service)];flow[at-1]+=topup-(0 if financed else fee);ratios=[cfads[j]/v for j,v in enumerate(service) if v>EPS];gain=dated_npv([0]+flow,[dates[0].isoformat()]+[monthshift(dates[0],j+1).isoformat() for j in range(m)],disc);row=dict(candidate=i+1,month=at,rate_pct=newrate,tenor_months=newtenor,fee_cr=fee,topup_cr=topup,npv_gain_cr=gain,min_dscr=min(ratios) if ratios else None,qualified=bool(ratios) and min(ratios)>=min_ds and gain>EPS,monthly_service_cr=service);rows.append(row)
        if row['qualified'] and (best is None or gain>best['npv_gain_cr']):best=row
    return dict(rows=rows,recommendation=best,baseline_monthly_service_cr=base,method='Discrete refinance candidates, monthly annuity, same horizon, borrower incremental debt cash NPV, pre-tax; no automatic annual engine rewrite or covenant consent. Top-up and cash fee recognised at refinance-month end.')

def portfolio(s):
    dates=timeline(s['start'],s['months']);m=len(dates);projects=s['projects'];names=[str(p['name']) for p in projects]
    if not 1<=len(projects)<=50 or len(set(names))!=len(names):raise ValueError('1–50 uniquely named entities required.')
    data={p['name']:{k:series(p,k,m) for k in ('external_receipts_cr','external_payments_cr','external_funding_cr','external_distributions_cr','debt_balance_cr','bg_outstanding_cr')} for p in projects};cash={p['name']:n(p.get('opening_cash_cr',0)) for p in projects};trans={k:[0.]*m for k in names}
    for t in s.get('transfers',[]):
        a,b=t['from'],t['to'];i=integer(t['month'],'month',1,m)-1;v=n(t['amount_cr']);
        if a==b or a not in cash or b not in cash:raise ValueError('Invalid internal transfer counterparties.')
        trans[a][i]-=v;trans[b][i]+=v
    rows=[];entities=[]
    for i,d in enumerate(dates):
        op=sum(cash.values());receipt=pay=fund=dist=debt=guarantee=0.
        for name in names:
            v=data[name];o=cash[name];r,p,f,e,db,bg=(v[k][i] for k in ('external_receipts_cr','external_payments_cr','external_funding_cr','external_distributions_cr','debt_balance_cr','bg_outstanding_cr'));cash[name]+=r-p+f-e+trans[name][i];receipt+=r;pay+=p;fund+=f;dist+=e;debt+=db;guarantee+=bg;entities.append(dict(date=d.isoformat(),entity=name,opening_cash_cr=o,internal_net_transfer_cr=trans[name][i],closing_cash_cr=cash[name],funding_gap_cr=max(0,-cash[name])))
        close=sum(cash.values());rows.append(dict(date=d.isoformat(),external_receipts_cr=receipt,external_payments_cr=pay,external_funding_cr=fund,external_distributions_cr=dist,closing_cash_cr=close,entity_funding_gap_cr=sum(max(0,-c) for c in cash.values()),net_group_funding_gap_cr=max(0,-close),external_debt_cr=debt,bg_outstanding_cr=guarantee,consolidation_check=op+receipt-pay+fund-dist-close))
    return dict(rows=rows,entities=entities,peak_entity_funding_gap_cr=max(r['entity_funding_gap_cr'] for r in rows),method='Cash consolidation of explicitly external items; paired internal transfers eliminated. Entity deficits shown separately from group cash. Not consolidated statutory P&L/BS; debt/BG inputs must exclude internal obligations and duplicate guarantees.')

def probability(s):
    base=s['waterfall'];m=len(timeline(base['start'],base['months']));count=integer(s.get('samples',200),'samples',10,2000);sd=np.array(s.get('std_pct',[10,10,10,10]),float);corr=np.array(s.get('correlation',np.eye(4).tolist()),float);rho=n(s.get('persistence',.5),'persistence',0,.99)
    if sd.shape!=(4,) or not np.isfinite(sd).all() or np.any(sd<0) or np.any(sd>100) or corr.shape!=(4,4) or not np.isfinite(corr).all() or not np.allclose(corr,corr.T) or not np.allclose(np.diag(corr),1) or np.linalg.eigvalsh(corr).min()<-1e-9:raise ValueError('Four nonnegative standard deviations (0–100%) and valid PSD correlation required.')
    rng=np.random.default_rng(int(s.get('seed',42)));rows=[];keys=['receipts_cr','opex_cr','senior_interest_cr','bg_cash_outflow_cr'];orig=[np.array(series(base,k,m,lo=-1e12 if k==keys[-1] else 0)) for k in keys]
    for j in range(count):
        shocks=rng.multivariate_normal(np.zeros(4),corr,size=m);z=shocks.copy()
        for i in range(1,m):z[i]=rho*z[i-1]+math.sqrt(1-rho*rho)*shocks[i]
        mul=np.maximum(0,1+z*sd/100);b={**base,**{k:(v*mul[:,i]).tolist() for i,(k,v) in enumerate(zip(keys,orig))}};q=waterfall(b);ds=[r['dscr'] for r in q['rows'] if r['dscr'] is not None];rows.append(dict(sample=j+1,peak_gap_cr=q['peak_liquidity_gap_cr'],dividend_cr=q['total_dividend_cr'],min_dscr=min(ds) if ds else None,closing_arrears_cr=q['closing_arrears_cr']))
    def pct(k,p):
        a=[r[k] for r in rows if r[k] is not None];return float(np.percentile(a,p)) if a else None
    return dict(rows=rows,samples=count,p50_dividend_cr=pct('dividend_cr',50),p90_exceedance_dividend_cr=pct('dividend_cr',10),p90_liquidity_requirement_cr=pct('peak_gap_cr',90),p90_exceedance_min_dscr=pct('min_dscr',10),probability_cash_gap=sum(r['peak_gap_cr']>EPS for r in rows)/count,probability_dscr_breach=sum(r['min_dscr'] is not None and r['min_dscr']<base.get('dividend_dscr',1.2) for r in rows)/count,method='Correlated Gaussian monthly shocks to cash receipts, OPEX, senior interest and BG cash flow, AR(1) persistence; fixed scheduled principal. Conditional user assumptions, not resource P90 or full energy redispatch.')

TOOLS={'bg':bg,'waterfall':waterfall,'contract':contract,'valuation':valuation,'refinance':refinance,'portfolio':portfolio,'risk':probability}
def run(payload):
    mode=payload['mode']
    if mode not in TOOLS:raise ValueError('Unknown corporate workbench tool.')
    return TOOLS[mode](payload['settings'])

def linked(s):
    """Connect explicitly modelled contracts and guarantee cash flows to monthly waterfall."""
    base=dict(s['waterfall']);bgs=s.get('bg');contracts=s.get('contracts',[]);m=len(timeline(base['start'],base['months']));out={};receipts=np.array(series(base,'receipts_cr',m));stat=np.array(series(base,'statutory_cr',m));bgcash=np.array(series(base,'bg_cash_outflow_cr',m,lo=-1e12))
    if len(contracts)>50:raise ValueError('Maximum 50 contracts.')
    if bgs is not None:
        q=bg({**bgs,'start':base['start'],'months':m});bgcash+=np.array([r['cash_outflow_cr'] for r in q['rows']]);out['bg']=q
    results=[]
    for c in contracts:
        q=contract({**c,'start':base['start'],'months':m});receipts+=np.array([r['collections_cr'] for r in q['rows']]);stat+=np.array([r['penalty_cash_payable_cr'] for r in q['rows']]);results.append(q)
    effective={**base,'receipts_cr':receipts.tolist(),'statutory_cr':stat.tolist(),'bg_cash_outflow_cr':bgcash.tolist()};out.update(contracts=results,waterfall=waterfall(effective),effective_waterfall_inputs=effective,method='Linked incremental cash schedule. Base receipts and costs must exclude contracts and BG amounts supplied here; no automatic restatement of existing annual SPV accounts.')
    return out
TOOLS['linked']=linked
