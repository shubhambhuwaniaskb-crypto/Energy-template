"""Reviewed merchant renewable attributes and VPPA settlement. Money in INR crore."""
import math
import numpy as np
FIELDS=('vppa_receipts_cr','vppa_payments_cr','certificate_revenue_cr','certificate_cost_cr','other_credit_revenue_cr','other_credit_cost_cr')
def num(v,k,lo=0,hi=float('inf')):
    a=float(v)
    if isinstance(v,bool) or not math.isfinite(a) or not lo<=a<=hi:raise ValueError(f'Invalid {k}')
    return a
def integer(v,k,lo,hi):
    a=num(v,k,lo,hi)
    if a!=int(a):raise ValueError(f'{k}: integer required')
    return int(a)
def fields(q,allowed):
    if not isinstance(q,dict) or set(q)-set(allowed.split()):raise ValueError('Unknown or invalid environmental settings.')
def normalize(raw,years):
    if raw is None:return None
    fields(raw,'rights_confirmed program eligible_pct vppas certificate other_credits vppa_lender_pct certificate_lender_pct other_lender_pct storage_rights_confirmed')
    if raw.get('rights_confirmed') is not True:raise ValueError('Confirm attribute ownership, scheme eligibility and non-overlap before modelling.')
    program=raw.get('program','REC')
    if program not in ('REC','I-REC','none'):raise ValueError('Select one electricity certificate programme.')
    q=dict(rights_confirmed=True,storage_rights_confirmed=raw.get('storage_rights_confirmed') is True,program=program,eligible_pct=num(raw.get('eligible_pct',100),'eligible_pct',0,100),vppas=[],other_credits=[])
    for k in ('vppa_lender_pct','certificate_lender_pct','other_lender_pct'):q[k]=num(raw.get(k,0),k,0,100)
    v=raw.get('vppas',[])
    if not isinstance(v,list) or len(v)>20:raise ValueError('Maximum 20 VPPA counterparties.')
    names=set()
    for a in v:
        fields(a,'name coverage_pct strike escalation_pct start_year end_year period reference fixed_reference reference_escalation_pct floor cap volume_mode fixed_mwh_per_year shortfall_fee_inr_per_mwh receipt_loss_pct collateral_pct default_month recovery_pct attribute_matching fixed_monthly_weights')
        name=str(a.get('name','')).strip()
        if not name or name in names:raise ValueError('Unique nonblank VPPA names required.')
        names.add(name);start=integer(a.get('start_year',1),'start_year',1,years);end=integer(a.get('end_year',years),'end_year',start,years)
        period=a.get('period','block');reference=a.get('reference','market')
        if period not in ('block','monthly','annual') or reference not in ('market','fixed'):raise ValueError('Invalid VPPA settlement frequency or reference.')
        floor=None if a.get('floor') is None else num(a['floor'],'floor',-1000,1000);cap=None if a.get('cap') is None else num(a['cap'],'cap',-1000,1000)
        if floor is not None and cap is not None and floor>cap:raise ValueError('Reference floor exceeds cap.')
        q['vppas'].append(dict(name=name,coverage_pct=num(a.get('coverage_pct',100),'coverage',0,100),strike=num(a.get('strike',4),'strike',0,1000),escalation_pct=num(a.get('escalation_pct',0),'escalation',-99,100),start_year=start,end_year=end,period=period,reference=reference,fixed_reference=num(a.get('fixed_reference',3),'reference',-1000,1000),reference_escalation_pct=num(a.get('reference_escalation_pct',0),'reference escalation',-99,100),floor=floor,cap=cap))
        z=q['vppas'][-1];z.update(volume_mode=a.get('volume_mode','as_generated'),fixed_mwh_per_year=num(a.get('fixed_mwh_per_year',0),'fixed annual MWh'),shortfall_fee_inr_per_mwh=num(a.get('shortfall_fee_inr_per_mwh',0),'attribute shortfall fee'),receipt_loss_pct=num(a.get('receipt_loss_pct',0),'receipt loss',0,100),collateral_pct=num(a.get('collateral_pct',0),'collateral fraction',0,100),default_month=integer(a.get('default_month',0),'default month',0,years*12),recovery_pct=num(a.get('recovery_pct',0),'default recovery',0,100))
        z['attribute_matching']=a.get('attribute_matching','block');weights=a.get('fixed_monthly_weights',[])
        if z['attribute_matching'] not in ('block','monthly','annual'):raise ValueError('Invalid attribute matching period.')
        if not isinstance(weights,list) or (weights and len(weights)!=12):raise ValueError('Enter 12 monthly fixed-volume weights or an empty list.')
        z['fixed_monthly_weights']=[num(w,'monthly weight',0,100) for w in weights]
        if weights and abs(sum(z['fixed_monthly_weights'])-100)>1e-6:raise ValueError('Monthly volume weights must sum to 100%.')
        if z['volume_mode'] not in ('as_generated','fixed') or (z['volume_mode']=='fixed' and z['fixed_mwh_per_year']<=0):raise ValueError('Fixed contract requires positive annual MWh.')
    c=raw.get('certificate',{});fields(c,'allocation_pct price escalation_pct issuance_lag_months expiry_months sale_pct issue_fee trade_fee_pct')
    q['certificate']=dict(allocation_pct=num(c.get('allocation_pct',0),'certificate allocation',0,100),price=num(c.get('price',0),'certificate price INR/unit'),escalation_pct=num(c.get('escalation_pct',0),'certificate escalation',-99,100),issuance_lag_months=integer(c.get('issuance_lag_months',0),'issuance lag',0,120),expiry_months=integer(c.get('expiry_months',0),'expiry',0,600),sale_pct=num(c.get('sale_pct',100),'monthly sale fraction',0,100),issue_fee=num(c.get('issue_fee',0),'issue fee INR/unit'),trade_fee_pct=num(c.get('trade_fee_pct',0),'trade fee',0,100))
    if program=='none' and (v or q['certificate']['allocation_pct']):raise ValueError('Select a certificate programme for VPPA or certificate sales.')
    for y in range(1,years+1):
        if sum(a['coverage_pct'] for a in q['vppas'] if a['start_year']<=y<=a['end_year'])+q['certificate']['allocation_pct']>100+1e-8:raise ValueError(f'Overlapping attribute allocations in year {y}.')
    other=raw.get('other_credits',[])
    if not isinstance(other,list) or len(other)>2:raise ValueError('At most one carbon and one green credit programme.')
    kinds=set()
    for a in other:
        fields(a,'kind independently_verified units_by_year price escalation_pct fee_per_unit')
        kind=a.get('kind');units=a.get('units_by_year')
        if kind not in ('carbon','green') or kind in kinds or a.get('independently_verified') is not True:raise ValueError('Other credits require independently verified units and distinct non-overlapping rights.')
        if not isinstance(units,list) or len(units)!=years:raise ValueError('Enter verified saleable units for each operating year.')
        kinds.add(kind);q['other_credits'].append(dict(kind=kind,independently_verified=True,units_by_year=[num(t,'credit units') for t in units],price=num(a.get('price',0),'credit price INR/unit'),escalation_pct=num(a.get('escalation_pct',0),'credit escalation',-99,100),fee_per_unit=num(a.get('fee_per_unit',0),'credit fees INR/unit')))
    return q
def validate(x):
    q=normalize(x.get('environmental_markets'),x['years'])
    if q is not None:
        if x['solar_mwp']+x['wind_mw']<=0 or not x['merchant_enabled']:raise ValueError('Environmental markets require renewable merchant export.')
        if x['bess_mwh'] and (not q['storage_rights_confirmed'] or x['initial_soc_pct']!=0):raise ValueError('Storage attributes require verified storage rights and zero initial SOC; otherwise run without BESS.')
        if x['tender_rules']['enabled'] and x['tender_rules']['green_purchase_pct']>0:raise ValueError('Purchased green energy provenance is not supported.')
        if x['dispatch_policy'] not in ('priority','economic_fast','causal_fast','autonomous_lp'):raise ValueError('Unsupported environmental dispatch policy.')
    x['environmental_markets']=q;return x
def dispatch_value(q,price,y,steps,n):
    """Incremental export value (INR/kWh); ledger always settles actual prices.
    For non-block netting or fixed volume this is a screening proxy, not an exact objective.
    """
    p=np.broadcast_to(np.asarray(price,dtype=float),(n,));value=p.copy();eligible=q['eligible_pct']/100
    months=np.repeat(np.arange(12),np.array([31,28,31,30,31,30,31,31,30,31,30,31])*24*steps)
    for c in q['vppas']:
        if not c['start_year']<=y+1<=c['end_year']:continue
        if c['volume_mode']=='fixed':continue  # fixed settlement is not incremental energy revenue
        age=y+1-c['start_year'];strike=c['strike']*(1+c['escalation_pct']/100)**age
        ref=p if c['reference']=='market' else np.full(n,c['fixed_reference']*(1+c['reference_escalation_pct']/100)**age)
        ref=np.clip(ref,c['floor'] if c['floor'] is not None else -np.inf,c['cap'] if c['cap'] is not None else np.inf)
        diff=strike-ref;receive=np.full(n,1-c['receipt_loss_pct']/100)
        if c['default_month']:receive=np.where(y*12+months+1>=c['default_month'],receive*c['recovery_pct']/100,receive)
        value+=eligible*c['coverage_pct']/100*np.where(diff>0,diff*receive,diff)
    c=q['certificate'];value+=eligible*c['allocation_pct']/100*(c['price']*(1+c['escalation_pct']/100)**y*(1-c['trade_fee_pct']/100)*c['sale_pct']/100-c['issue_fee'])/1000 if c['issuance_lag_months']==0 else 0.
    return value

class Ledger:
    def __init__(self,q):self.q=q;self.pending=[];self.inventory=[];self.collateral={}
    def year(self,y,sale,price,steps):
        q=self.q;c=q['certificate'];sale=np.asarray(sale,dtype=float);p=np.broadcast_to(np.asarray(price,dtype=float),sale.shape);eligible=sale*q['eligible_pct']/100
        ends=np.cumsum([0,31,28,31,30,31,30,31,31,30,31,30,31])*24*steps
        rows=[dict(month=m+1,**dict.fromkeys(FIELDS,0.),vppa_allocated_mwh=0.,certificate_allocated_mwh=0.,eligible_merchant_mwh=float(eligible[a:b].sum()),vppa_contracts=[],vppa_fixed_shortfall_mwh=0.,vppa_attribute_penalty_cr=0.,vppa_uncollected_cr=0.,vppa_collateral_posted_cr=0.,vppa_collateral_released_cr=0.,vppa_collateral_closing_cr=0.) for m,(a,b) in enumerate(zip(ends[:-1],ends[1:]))]
        for contract in q['vppas']:
            if not contract['start_year']<=y+1<=contract['end_year']:continue
            age=y+1-contract['start_year'];strike=contract['strike']*(1+contract['escalation_pct']/100)**age;vol=eligible*contract['coverage_pct']/100
            # Fixed financial volume is flat across time blocks; attributes are separately capped by allocation.
            fixed=contract['volume_mode']=='fixed'
            cash_vol=np.full_like(eligible,contract['fixed_mwh_per_year']/len(eligible)) if fixed else vol
            if fixed and contract['fixed_monthly_weights']:
                for m,(a,b) in enumerate(zip(ends[:-1],ends[1:])):cash_vol[a:b]=contract['fixed_mwh_per_year']*contract['fixed_monthly_weights'][m]/100/(b-a)
            if fixed:
                match=contract['attribute_matching']
                if match=='block':vol=np.minimum(vol,cash_vol)
                elif match=='monthly':
                    for a,b in zip(ends[:-1],ends[1:]):
                        room=vol[a:b].copy();vol[a:b]=np.maximum(0.,np.minimum(room,cash_vol[a:b].sum()-(np.cumsum(room)-room)))
                else:
                    room=vol.copy();vol=np.maximum(0.,np.minimum(room,cash_vol.sum()-(np.cumsum(room)-room)))
            ref=p if contract['reference']=='market' else np.full_like(p,contract['fixed_reference']*(1+contract['reference_escalation_pct']/100)**age)
            def clip(z):return np.clip(z,contract['floor'] if contract['floor'] is not None else -np.inf,contract['cap'] if contract['cap'] is not None else np.inf)
            def periodic(v,r):
                total=float(v.sum());return total*(strike-float(clip(np.dot(v,r)/total)))/10000 if total else 0.
            annual=periodic(cash_vol,ref) if contract['period']=='annual' else 0.
            for m,(a,b) in enumerate(zip(ends[:-1],ends[1:])):
                v=float(vol[a:b].sum());r=rows[m];r['vppa_allocated_mwh']+=v
                if contract['period']=='annual':flows=np.array([annual if m==11 else 0.])
                elif contract['period']=='monthly':flows=np.array([periodic(cash_vol[a:b],ref[a:b])])
                else:flows=cash_vol[a:b]*(strike-clip(ref[a:b]))/10000
                positive=float(np.maximum(flows,0).sum());negative=float(np.maximum(-flows,0).sum())
                obligation=float(cash_vol[a:b].sum());short=max(0.,obligation-v) if fixed else 0.
                if fixed and contract['attribute_matching']=='annual':short=max(0.,float(cash_vol.sum()-vol.sum())) if m==11 else 0.
                fee=short*contract['shortfall_fee_inr_per_mwh']/1e7;loss_pct=contract['receipt_loss_pct'];
                if contract['default_month'] and y*12+m+1>=contract['default_month']:loss_pct=100-(100-loss_pct)*contract['recovery_pct']/100
                loss=positive*loss_pct/100;received=positive-loss
                # Cash collateral is based on current settlement payable, held until next reset; release at contract expiry.
                old=self.collateral.get(contract['name'],0.);target=negative*contract['collateral_pct']/100
                if y+1==contract['end_year'] and m==11:target=0.
                post=max(0.,target-old);release=max(0.,old-target);self.collateral[contract['name']]=target
                r['vppa_receipts_cr']+=received;r['vppa_payments_cr']+=negative+fee;r['vppa_fixed_shortfall_mwh']+=short;r['vppa_attribute_penalty_cr']+=fee;r['vppa_uncollected_cr']+=loss;r['vppa_collateral_posted_cr']+=post;r['vppa_collateral_released_cr']+=release;r['vppa_collateral_closing_cr']+=target
                r['vppa_contracts'].append(dict(name=contract['name'],allocated_mwh=v,financial_volume_mwh=obligation,attribute_shortfall_mwh=short,strike=strike,gross_receipts_cr=positive,receipts_cr=received,payments_cr=negative,attribute_penalty_cr=fee,uncollected_cr=loss,collateral_posted_cr=post,collateral_released_cr=release,collateral_closing_cr=target))
        for m,r in enumerate(rows):
            idx=y*12+m;op=sum(v for _,v in self.pending);oi=sum(v for _,v in self.inventory);allocated=r['eligible_merchant_mwh']*c['allocation_pct']/100;r['certificate_allocated_mwh']=allocated
            if r['vppa_allocated_mwh']+allocated>r['eligible_merchant_mwh']+1e-6:raise ValueError('Attribute volume reconciliation failed.')
            if allocated:self.pending.append((idx+c['issuance_lag_months'],allocated))
            issued=sum(v for t,v in self.pending if t<=idx);self.pending=[(t,v) for t,v in self.pending if t>idx]
            if issued:self.inventory.append((idx,issued))
            expired=sum(v for t,v in self.inventory if c['expiry_months'] and idx-t>=c['expiry_months']);self.inventory=[(t,v) for t,v in self.inventory if not c['expiry_months'] or idx-t<c['expiry_months']]
            sold=sum(v for _,v in self.inventory)*c['sale_pct']/100;remaining=sold;new=[]
            for t,v in self.inventory:
                take=min(v,remaining);remaining-=take
                if v-take>1e-10:new.append((t,v-take))
            self.inventory=new;closing=sum(v for _,v in self.inventory);pending=sum(v for _,v in self.pending)
            if abs(op+allocated-issued-pending)>1e-6 or abs(oi+issued-sold-expired-closing)>1e-6:raise ValueError('Certificate inventory reconciliation failed.')
            revenue=sold*c['price']*(1+c['escalation_pct']/100)**y/1e7
            r.update(certificate_revenue_cr=revenue,certificate_cost_cr=issued*c['issue_fee']/1e7+revenue*c['trade_fee_pct']/100,certificate_opening_units=oi,certificate_issued_units=issued,certificate_sold_units=sold,certificate_expired_units=expired,certificate_closing_units=closing,certificate_pending_opening_units=op,certificate_pending_units=pending,unallocated_eligible_mwh=max(0,r['eligible_merchant_mwh']-r['vppa_allocated_mwh']-allocated),other_credits=[])
            for a in q['other_credits']:
                u=a['units_by_year'][y]/12;rev=u*a['price']*(1+a['escalation_pct']/100)**y/1e7;cost=u*a['fee_per_unit']/1e7;r['other_credit_revenue_cr']+=rev;r['other_credit_cost_cr']+=cost;r['other_credits'].append(dict(kind=a['kind'],units=u,revenue_cr=rev,cost_cr=cost))
        totals={k:sum(r[k] for r in rows) for k in (*FIELDS,'vppa_allocated_mwh','certificate_allocated_mwh','eligible_merchant_mwh','certificate_issued_units','certificate_sold_units','certificate_expired_units','vppa_fixed_shortfall_mwh','vppa_attribute_penalty_cr','vppa_uncollected_cr','vppa_collateral_posted_cr','vppa_collateral_released_cr')}
        totals.update(vppa_collateral_closing_cr=rows[-1]['vppa_collateral_closing_cr'],certificate_closing_units=rows[-1]['certificate_closing_units'],certificate_pending_units=rows[-1]['certificate_pending_units'],environmental_monthly=rows)
        totals['environmental_revenue_cr']=sum(totals[k] for k in ('vppa_receipts_cr','certificate_revenue_cr','other_credit_revenue_cr'));totals['environmental_cost_cr']=sum(totals[k] for k in ('vppa_payments_cr','certificate_cost_cr','other_credit_cost_cr'))
        totals['environmental_lender_excluded_cr']=sum(totals[k]*(1-q[pct]/100) for k,pct in [('vppa_receipts_cr','vppa_lender_pct'),('certificate_revenue_cr','certificate_lender_pct'),('other_credit_revenue_cr','other_lender_pct')]);return totals

def workbench(payload):
    """Use current project data without mutating the Utility workspace."""
    from copy import deepcopy
    from engine import validate,energy,profile_for,market_prices
    from finance3 import financial,dated_npv
    from reconciliation import reconcile
    from decision import target_irr,target_flows,funding_ok
    from advanced import monthly_bridge,probability
    raw=deepcopy(payload['inputs']);raw['environmental_markets']=payload['settings'];raw['merchant_enabled']=True
    if raw['environmental_markets'] is None:raise ValueError('Environmental settings are required.')
    if float(raw.get('bess_mwh',240))!=0 and not raw['environmental_markets'].get('storage_rights_confirmed'):raise ValueError('Confirm renewable storage attribute rights or run without BESS.')
    raw['dispatch_policy']=payload.get('dispatch_policy','priority')
    model=payload.get('commercial_mode','merchant')
    if model=='merchant':
        from vertical import normalize as normalize_vertical
        raw=normalize_vertical(raw,'vppa')
        raw.update(dispatch_mode='scheduled',min_profile=[0]*24,max_profile=[0]*24,annual_cuf=0,monthly_cuf=[0]*12,tariff=0,solar_cuf_cap=False,annual_profile_mode='fixed_hourly',penalty_mode='annual',green_enabled=False,tender_rules={'enabled':False},demand_profile=None)
    elif model!='mixed':raise ValueError('Select merchant-only or mixed physical PPA + merchant.')
    x=validate(raw);generation=payload.get('generation_csv');price_text=payload.get('price_csv')
    n=8760*60//x['resolution'];profile=profile_for(x,generation,n);prices=market_prices(x,price_text)
    mode=payload.get('mode','calculate')
    if mode=='risk':return probability(x,generation,price_text,payload.get('risk',{}))
    def calculate(z):
        en=energy(z,profile,prices,False)[0];f=financial(z,en);f['reconciliation']=reconcile(z,en,f)
        s=f['summary'];s.update(vppa_receipts_cr=sum(e['vppa_receipts_cr'] for e in en),vppa_payments_cr=sum(e['vppa_payments_cr'] for e in en),certificate_revenue_cr=sum(e['certificate_revenue_cr'] for e in en),other_credit_revenue_cr=sum(e['other_credit_revenue_cr'] for e in en),environmental_cost_cr=sum(e['environmental_cost_cr'] for e in en),environmental_revenue_cr=sum(e['environmental_revenue_cr'] for e in en),closing_certificate_inventory_units=en[-1]['certificate_closing_units'],closing_pending_units=en[-1]['certificate_pending_units'],vppa_fixed_shortfall_mwh=sum(e['vppa_fixed_shortfall_mwh'] for e in en),vppa_uncollected_cr=sum(e['vppa_uncollected_cr'] for e in en),target_npv_cr=dated_npv(target_flows(z,f),f['cashflow_dates'],z['target_irr']/100),return_irr=target_irr(z,s),funding_qualified=funding_ok(z,s))
        return f
    if mode in ('calculate','mtm','registry'):
        f=calculate(x);f['monthly_financial_bridge']=monthly_bridge(f,x);f['effective_inputs']=x
        import hashlib,json
        def digest(value):return hashlib.sha256(value.encode('utf-8')).hexdigest() if isinstance(value,str) else None
        f['run_provenance']={'engine_version':'3.0.1','assumptions_sha256':digest(json.dumps(x,sort_keys=True,separators=(',',':'),allow_nan=False)),'generation_sha256':digest(generation),'price_sha256':digest(price_text) if x['price_mode']=='upload' else None}
        f['rows']=[dict(year=e['year'],**r) for e in f['annual'] for r in e['environmental_monthly']]
        from vppa_advanced import liquidity, mark_to_market, registry_check
        f['vppa_liquidity']=liquidity(f['rows'])
        if mode=='mtm':return mark_to_market(f['rows'],x['environmental_markets']['vppas'],payload.get('valuation',{}))
        if mode=='registry':return registry_check(f['rows'],payload.get('registry_records',[]))
        return f
    if mode=='allocation':
        from vppa_advanced import allocation_search
        return allocation_search(payload,workbench)
    if mode!='strike':raise ValueError('Unknown environmental workbench mode.')
    cfg=payload.get('solver',{});contracts=x['environmental_markets']['vppas'];idx=integer(cfg.get('contract',1),'contract',1,len(contracts))-1
    low=num(cfg.get('lower',0),'lower strike',0,1000);high=num(cfg.get('upper',12),'upper strike',low,1000);count=integer(cfg.get('evaluations',21),'evaluations',3,61)
    candidates=[];winner=None
    def trial(strike):
        nonlocal winner
        z=deepcopy(x);z['environmental_markets']['vppas'][idx]['strike']=float(strike)
        try:
            f=calculate(z);s=f['summary'];irr=s['return_irr'];qualified=bool(irr is not None and irr>=z['target_irr']-1e-6 and s['funding_qualified'] and s['senior_service_without_support'] and (s['lender_min_dscr'] is None or s['lender_min_dscr']>=z['target_dscr']-1e-6) and s['contract_screen_pass'] and s['vppa_fixed_shortfall_mwh']<=1e-6)
            r=dict(strike=float(strike),equity_irr=irr,lender_min_dscr=s['lender_min_dscr'],target_npv_cr=s['target_npv_cr'],qualified=qualified)
            if qualified and (winner is None or strike<winner['strike']):winner=r
        except (ValueError,ArithmeticError) as e:r=dict(strike=float(strike),qualified=False,error=str(e))
        candidates.append(r);return r
    grid=np.linspace(low,high,count)
    for strike in grid:trial(strike)
    if winner is not None and winner['strike']>low:
        a=max(low,winner['strike']-(high-low)/(count-1));b=winner['strike']
        for _ in range(9):
            mid=(a+b)/2
            if trial(mid)['qualified']:b=mid
            else:a=mid
    return dict(rows=candidates,recommendation=winner,method='Bounded strike grid + local refinement; fixed physical allocation; not a global optimum or credit approval.')
