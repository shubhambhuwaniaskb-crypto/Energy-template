from standalone import capacity_fee, settlement
from land import schedule as land_schedule
from tender import penalty as tender_penalty
from cost_register import totals, breakdown
from decision import epc_cost, epc_schedule, screening, target_flows, target_irr
"""Monthly construction and integrated operating-year finance. All monetary values INR crore.
Cash-flow signs: positive inflow to SPV; sponsor flows from investor perspective.
"""
from datetime import date, timedelta
import calendar, math, json
import numpy as np
from scipy.optimize import brentq

from native_defaults import FINANCE as NEW_DEFAULTS

def monthshift(d,m):
    y,k=divmod(d.year*12+d.month-1+m,12);k+=1
    return date(y,k,min(d.day,calendar.monthrange(y,k)[1]))

def validate_extra(x):
    if x['offtaker_mode'] not in ('none','fixed_cr','lakh_per_mwp','equity_pool_pct','nondebt_pct'):raise ValueError('Invalid offtaker funding mode.')
    for k in ('offtaker_interest_enabled','offtaker_dividend_enabled'):
        if not isinstance(x[k],bool):raise ValueError(f'{k} must be true or false.')
    if not 0<=x['offtaker_interest_rate']<=100:raise ValueError('Offtaker preferred return rate must be 0–100%.')
    if x['offtaker_dividend_mode'] not in ('paid_in','fixed_pct'):raise ValueError('Invalid offtaker distribution mode.')
    if x['offtaker_amount']<0 or not 0<=x['offtaker_dividend_pct']<=100:raise ValueError('Offtaker amount must be nonnegative and dividend share 0–100%.')
    if x['offtaker_mode'] in ('equity_pool_pct','nondebt_pct') and x['offtaker_amount']>100:raise ValueError('Offtaker funding percentage cannot exceed 100%.')

    for k in ['construction_months','debt_available_month','ccd_interest_start','ccd_payment_start','ccd_conversion_year','ncd_maturity','mmra_bess_start','mmra_inverter_start','inverter_year','offtaker_interest_start']:
        v=float(x[k]);
        if not v.is_integer() or v<0:raise ValueError(f'{k} must be a nonnegative integer.')
        x[k]=int(v)
    if not 1<=x['construction_months']<=120 or not 1<=x['debt_available_month']<=x['construction_months']:raise ValueError('Construction must be 1–120 months; debt availability must be within construction.')
    for k in ['ccd_share','ncd_share','sponsor_interest_deductible_pct','interest_deduction_ebitda_pct']:
        if not 0<=x[k]<=100:raise ValueError(f'{k} must be 0–100%.')
    if x['ccd_share']+x['ncd_share']>100:raise ValueError('CCD and NCD shares of sponsor funds cannot exceed 100%.')
    if x['offtaker_mode']=='equity_pool_pct' and x['offtaker_amount']>0 and x['ncd_share']==100:raise ValueError('A positive offtaker equity-pool percentage requires developer funding other than 100% NCDs.')
    for k in ['ccd_rate','ncd_rate','ccd_fee','ncd_fee','ccd_pre_rate','ncd_pre_rate','mmra_rate','inverter_cost','land_cost']:
        if x[k]<0:raise ValueError(f'{k} cannot be negative.')
    for k in ['ccd_interest_start','ccd_payment_start','ccd_conversion_year','ncd_maturity','mmra_bess_start','mmra_inverter_start','offtaker_interest_start']:
        if not 1<=x[k]<=100:raise ValueError(f'{k} must be 1–100.')
    if x['ccd_share'] and x['ccd_payment_start']<x['ccd_interest_start']:raise ValueError('CCD payment start cannot precede interest start.')
    if x['ncd_share'] and x['ncd_maturity']>x['years']:raise ValueError('NCD maturity cannot exceed operating life.')
    if x['funding_timing'] not in ('start','mid','end'):raise ValueError('Invalid draw timing.')
    if x['funding_order'] not in ('sponsor_first','proportionate','equity_ccd_debt') or x['construction_profile'] not in ('uniform','s_curve','custom') or x['distribution_policy'] not in ('cash_sweep','retained_profit','retain'):raise ValueError('Invalid funding, construction or distribution mode.')
    if x['cod_date']:
        try:d=date.fromisoformat(x['cod_date'])
        except ValueError:raise ValueError('COD must be YYYY-MM-DD.')
        if d.year!=x['cod_year']:raise ValueError('COD date must match the first operating calendar year.')
    else:d=date(x['cod_year'],1,1)
    x['cod_date']=d.isoformat()
    m=x['construction_months']
    def weights(a):
        a=np.asarray(a,dtype=float)
        if a.shape!=(m,) or not np.isfinite(a).all() or (a<0).any() or a.sum()<=0:raise ValueError(f'Phasing requires {m} nonnegative monthly weights with a positive total.')
        return (a/a.sum()).tolist()
    if x['construction_profile']=='custom':weights(x['construction_weights'])
    if x['component_phasing']:
        try:p=json.loads(x['component_phasing']) if isinstance(x['component_phasing'],str) else x['component_phasing']
        except Exception:raise ValueError('Component phasing must be a JSON object of component names and monthly weights.')
        if not isinstance(p,dict):raise ValueError('Component phasing must be an object.')
        for k,a in p.items():weights(a)
    for k in ['mmra_bess','mmra_inverter']:
        if x[k]:
            y=x['replace_year'] if k.endswith('bess') else x['inverter_year']
            if not 1<=y<=x['years'] or x[k+'_start']>=y:raise ValueError(f'{k}: reserve start must precede a replacement within project life.')
    return x

def dated_npv(cf,dates,rate):
    t0=date.fromisoformat(dates[0]); t=np.array([(date.fromisoformat(d)-t0).days/365 for d in dates]);return float(np.dot(cf,(1+rate)**(-t)))

def xirr(cf,dates):
    if not min(cf)<0<max(cf):return None
    t0=date.fromisoformat(dates[0]);t=np.array([(date.fromisoformat(d)-t0).days/365 for d in dates]);a=np.asarray(cf)
    def f(r):return float(np.dot(a,(1+r)**(-t)))
    grid=np.r_[np.linspace(-.95,0,45),np.geomspace(1.000001,101,100)-1]; vals=np.array([f(r) for r in grid]); roots=[]
    for j in range(len(grid)-1):
        if vals[j]==0:roots.append(grid[j])
        elif vals[j]*vals[j+1]<0:roots.append(brentq(f,grid[j],grid[j+1]))
    roots=[r for j,r in enumerate(roots) if j==0 or abs(r-roots[j-1])>1e-7]
    return float(roots[0]*100) if len(roots)==1 else None

def component_costs(x):
    return totals(x)

def build_construction(x,share,base,committed_debt=None):
    m=x['construction_months'];cod=date.fromisoformat(x['cod_date']);tol=max(x['tolerance'],1e-9)
    weights=np.ones(m) if x['construction_profile']=='uniform' else np.sin(np.pi*(np.arange(m)+.5)/m) if x['construction_profile']=='s_curve' else np.array(x['construction_weights'],float)
    weights=weights/weights.sum(); parts=component_costs(x)
    custom=json.loads(x['component_phasing']) if isinstance(x['component_phasing'],str) and x['component_phasing'] else (x['component_phasing'] or {})
    if set(custom)-set(parts):raise ValueError('Unknown component phasing: '+', '.join(set(custom)-set(parts)))
    phased={k:float(v)*(np.asarray(custom[k],float)/sum(custom[k]) if k in custom else weights) for k,v in parts.items()}
    if x.get('land_mode')=='detailed':
        ls=land_schedule(x)
        for k,arr in [('land_pre_cod',ls['pre_cod_monthly']),('land_prepaid',ls['advance_monthly'])]:
            if k in custom:raise ValueError('Lease cash timing is controlled by the land module, not custom CAPEX phasing.')
            if k in phased:phased[k]=np.array(arr)
    spends=sum(phased.values(),np.zeros(m))
    # fixed point on total funding; per-month local fixed point on financing fees and IDC.
    excluded=epc_cost(x)[2]
    total=base; draw_fraction={'start':1.,'mid':.5,'end':0.}[x['funding_timing']]
    def commitments(total):
        senior=share*max(0.,total-excluded) if committed_debt is None else min(total,committed_debt);nondebt=total-senior;mode=x['offtaker_mode'];amount=x['offtaker_amount']
        off=0. if mode=='none' else amount if mode=='fixed_cr' else amount*x['solar_mwp']/100 if mode=='lakh_per_mwp' else nondebt*amount/100
        if mode=='equity_pool_pct':
            # Offtaker share of pure equity + CCD, excluding NCD. NCD is still
            # a percentage of remaining developer funds, so solve simultaneously:
            # off = p * (nondebt - ncd_share * (nondebt - off)).
            p=amount/100; n=x['ncd_share']/100
            off=nondebt*p*(1-n)/(1-p*n) if p else 0.
        # During fixed-point iteration base CAPEX excludes fees/IDC. Allow provisional cap, verify at convergence.
        off=min(off,nondebt);sp=nondebt-off
        return np.array([sp*(1-(x['ccd_share']+x['ncd_share'])/100),sp*x['ccd_share']/100,sp*x['ncd_share']/100,off,senior])
    rates=np.array([0,x['ccd_pre_rate'],x['ncd_pre_rate'],0,x['pre_interest']])/1200;fee_rates=np.array([x['equity_fee'],x['ccd_fee'],x['ncd_fee'],x['equity_fee'],x['debt_fee']])/100
    for it in range(1,min(x['max_iterations'],1000)+1):
        caps=commitments(total); balances=np.zeros(5); rows=[];cwip=0.
        def allocate(need,j):
            remaining=np.maximum(0,caps-balances); eligible=j+1>=x['debt_available_month'];a=np.zeros(5)
            if x['funding_order']=='equity_ccd_debt':
                for k in (0,3,1,2,4):
                    if k==4 and not eligible:continue
                    a[k]=min(need,remaining[k]);need-=a[k]
            elif x['funding_order']=='sponsor_first' or not eligible:
                sponsor=remaining[:4].sum();take=min(need,sponsor)
                if sponsor>0:a[:4]=remaining[:4]/sponsor*take
                need-=take
                if eligible:a[4]=need;need=0
            else:
                # Allocate in remaining commitment proportions; final iteration meets totals.
                if remaining.sum()>0:a=need*remaining/remaining.sum();need=0
            # permit provisional overrun during outer fixed point; final allocation verified.
            if need>tol:
                if eligible:a[4]+=need
                else:
                    sp=caps[:4].sum();a[:4]+=need*(caps[:4]/sp if sp>0 else np.array([1,0,0,0]))
            return a
        for j,spend in enumerate(spends):
            insurance=total*x['construction_insurance_pct']/1200;need=float(spend)+insurance+float(balances@rates)
            for _ in range(150):
                draws=allocate(need,j); interest=(balances+draws*draw_fraction)*rates; fees=draws*fee_rates; new=float(spend)+insurance+float(interest.sum()+fees.sum())
                if abs(new-need)<tol/10:break
                need=new
            else:raise ValueError('Monthly funding calculation did not converge.')
            balances+=draws;cwip+=new;period_start=monthshift(cod,j-m);period_end=monthshift(cod,j-m+1)-timedelta(days=1);ds=(period_start if x['funding_timing']=='start' else period_end if x['funding_timing']=='end' else period_start+(period_end-period_start)//2).isoformat()
            rows.append(dict(month=j+1,months_before_cod=m-j,date=ds,period_start=period_start.isoformat(),period_end=period_end.isoformat(),base_capex=float(spend),insurance=insurance,idc=float(interest[4]),ccd_pre_interest=float(interest[1]),ncd_pre_interest=float(interest[2]),fees=float(fees.sum()),total_uses=new,equity_draw=float(draws[0]),ccd_draw=float(draws[1]),ncd_draw=float(draws[2]),offtaker_equity_draw=float(draws[3]),debt_draw=float(draws[4]),closing_equity=float(balances[0]),closing_ccd=float(balances[1]),closing_ncd=float(balances[2]),closing_offtaker_equity=float(balances[3]),closing_debt=float(balances[4]),cwip=cwip,funding_check=float(draws.sum()-new),**{f'capex_{k}':float(v[j]) for k,v in phased.items()}))
        actual=cwip
        if abs(actual-total)<tol:
            if committed_debt is not None and committed_debt>actual+tol:raise ValueError('Committed debt exceeds stressed project cost.')
            if np.max(abs(balances-commitments(actual)))>max(tol*5,1e-5):raise ValueError('Funding commitments incompatible with construction timing / debt availability. Advance financial close or increase early sponsor funds.')
            requested=x['offtaker_amount']*(x['solar_mwp']/100 if x['offtaker_mode']=='lakh_per_mwp' else 1)
            if x['offtaker_mode'] in ('fixed_cr','lakh_per_mwp') and requested>actual-(share*max(0.,actual-excluded) if committed_debt is None else committed_debt)+max(tol*5,1e-5):raise ValueError('Funding commitments incompatible: offtaker contribution exceeds total non-debt funding. Reduce senior debt or offtaker contribution.')
            break
        total=actual
        if not math.isfinite(total) or total>1e12:raise ValueError('Construction funding diverged.')
    else:raise ValueError('Construction funding did not converge.')
    return rows,actual,balances,it

def financial(x,en,tariff=None,committed_debt=None,fixed_principal=None):
    if fixed_principal is not None:
        if committed_debt is None or x['refinance_enabled']:raise ValueError('Fixed repayment stress requires committed debt and no refinancing.')
        if len(fixed_principal)!=len(en) or any(not np.isfinite(v) or v<0 for v in fixed_principal):raise ValueError('Invalid fixed principal schedule.')
    tariff=x['tariff'] if tariff is None else tariff
    base=sum(component_costs(x).values()); n=len(en);tol=max(x['tolerance'],1e-9);tenor=x['debt_years'];cod=date.fromisoformat(x['cod_date'])
    ls=land_schedule(x); detailed_land=ls['mode']=='detailed'; prepaid0=ls['prepaid'];land=component_costs(x).get('land',0.) if x['cost_mode']=='detailed' or detailed_land else x['land_cost'];
    if land>base+tol:raise ValueError('Non-depreciable land cost exceeds base CAPEX.')
    def case(share):
        construction,capex,balances,it=build_construction(x,share,base,committed_debt);eq0,ccd0,ncd0,off0,debt=map(float,balances);sponsor=eq0+ccd0+ncd0; reqs=np.zeros(n)
        def annuity(b,r,t):return b/t if r==0 else b*r/(1-(1+r)**(-t))
        bcost=x['bess_mwh']*x['replace_cost']*(1-x['replace_decline']/100)**max(0,x['replace_year']-1)*x['replacement_pct']/100 if x['replace_year'] else 0.
        # same convention as annual replacement (year 1 = current price)
        for dit in range(1,min(x['max_iterations'],1000)+1):
            opening=debt;reserve=0.;book=capex-land-prepaid0;tax_wdv=book;unlev_wdv=base-land-prepaid0;prepaid=prepaid0;tax_loss=ploss=no_sponsor_loss=wc=cash=retained=dtl=0.;equity=eq0+off0;ccd=ccd0;ncd=ncd0;ccd_due=ncd_due=0.;mm_b=mm_i=collateral=0.;rows=[];refi_base=0.;refi_term=0;dsc=[];dep_basis=book;unlev_dep_basis=unlev_wdv
            for i,e in enumerate(en):
                y=i+1;ppa_price=tariff*(1+x['ppa_escalation']/100)**i;availability_fee=capacity_fee(x,e,i);energy_revenue=e['supplied_mwh']*ppa_price/10000;ppa=energy_revenue+availability_fee;penalty=e['shortfall_mwh']*(ppa_price*x['penalty']+x['dsm_charge'])/10000;rev=ppa+e['merchant_revenue']+e.get('environmental_revenue_cr',0.);penalty=tender_penalty(e['tender_assessments'],ppa_price) if 'tender_assessments' in e else penalty
                storage_monthly,_,capacity_penalty=settlement(x,e,i);penalty+=capacity_penalty
                monthly_operating=[{**m,'ppa_energy_revenue_cr':m['delivered_mwh']*ppa_price/10000} for m in e.get('monthly_operating_energy',[])]
                if 'om_components' in x:om=sum(cost*(1+esc)**max(0,y-max(1,start)) for cost,esc,free,start in x['om_components'] if y>free)
                else:om=(x['solar_mwp']*x['solar_om']+x['wind_mw']*x['wind_om']+(x['bess_mwh']*x['bess_om'] if y>x['bess_free_years'] else 0)+x['fixed_om'])*(1+x['om_escalation']/100)**i
                if y>x['bess_free_years'] and x.get('battery_plan_mode','legacy')!='legacy':om+=max(0.,e.get('battery_nameplate_mwh',x['bess_mwh'])-x['bess_mwh'])*x['bess_om']*(1+x['om_escalation']/100)**i
                if detailed_land:lease=ls['annual'][i]['lease_expense']
                elif 'lease_components' in x:lease=sum(cost*(1+esc)**max(0,y-max(1,start)+1) for cost,esc,start in x['lease_components'])
                else:lease=x['solar_mwp']*x['lease_per_mwp']*(1+x['lease_escalation']/100)**i
                release=ls['annual'][i]['prepaid_release'] if detailed_land else 0.;newprepaid=max(0.,prepaid-release)
                insurance=(max(0,rev) if x.get('insurance_basis','revenue')=='revenue' else max(0,base-land-prepaid0+sum(r['replacement_capex'] for r in rows)))*x['insurance_pct']/100;charges=(e['sold_mwh']*x['merchant_charge']+e['supplied_mwh']*(x['psm_charge']+x['transmission_charge']))/10000
                refi_active=x['refinance_enabled'] and i>=x['refinance_year'];refi_fee=topup=0.
                if x['refinance_enabled'] and i==x['refinance_year'] and opening>tol:
                    refi_fee=opening*(x['refinance_fee']+x['prepayment_fee'])/100;topup=debt*x['refinance_topup']/100;refi_base=opening+refi_fee+topup;refi_term=tenor-max(i,x['moratorium'])
                rate=(x['refinance_rate'] if refi_active else x['interest'])/100;target=x['refinance_dscr'] if refi_active else x['target_dscr'];balance=opening+refi_fee+topup;interest=balance*rate
                req=float(reqs[i]);bgfee=req*x['bg_fee']/100 if x['dsra_mode']=='BG' else 0.;newreserve=req if x['dsra_mode']=='cash' else 0.;dr=newreserve-reserve
                augmentation=e.get('battery_augmentation_capex',0.);rb=(bcost if x['replace_year']==y else 0.)+augmentation;ri=x['inverter_cost'] if x['inverter_year']==y else 0.;replacement=rb+ri
                def mmra(op,enabled,start,yr,cost,replace):
                    if not enabled:return 0.,0.,0.,0.
                    income=op*x['mmra_rate']/100;contrib=0.
                    if start<=y<yr:
                        left=yr-y;r=x['mmra_rate']/100
                        # end-of-year deposits; earn interest until start of replacement year
                        future=op*(1+r)**(left+1);factor=left if r==0 else (1+r)*((1+r)**left-1)/r;contrib=max(0.,(cost-future)/factor)
                    available=op+income+contrib;draw=min(available,replace) if y==yr else 0.
                    if y==yr or y==n:draw=available # release surplus to unrestricted cash
                    return contrib,income,draw,available-draw
                mb,ib,db,nb=mmra(mm_b,x['mmra_bess'],x['mmra_bess_start'],x['replace_year'],bcost,rb);mi,ii,di,ni=mmra(mm_i,x['mmra_inverter'],x['mmra_inverter_start'],x['inverter_year'],x['inverter_cost'],ri);mm_income=ib+ii;mm_contrib=mb+mi;mm_draw=db+di;mm_change=nb+ni-mm_b-mm_i
                # Capitalised replacement assets; straight line with individual asset cohorts.
                if i==0:cohorts=[[book,book]]
                if replacement:cohorts.append([replacement,replacement])
                dep=0.
                for asset in cohorts:
                    d=min(asset[1],asset[0]*x['book_dep']/100);asset[1]-=d;dep+=d
                book=sum(a[1] for a in cohorts);tax_wdv+=replacement;unlev_wdv+=replacement;td=tax_wdv*(x['accel_dep'] if y<=x['accel_years'] else x['tax_dep'])/100;utd=unlev_wdv*(x['accel_dep'] if y<=x['accel_years'] else x['tax_dep'])/100;tax_wdv-=td;unlev_wdv-=utd
                ccd_open=ccd;ncd_open=ncd;ci=ccd*x['ccd_rate']/100 if y>=x['ccd_interest_start'] else 0.;nci=ncd*x['ncd_rate']/100;ccd_due+=ci;ncd_due+=nci
                charges+=e.get('green_purchase_cost',0.)+e.get('charging_energy_cost',0.)+e.get('environmental_cost_cr',0.);ebitda=rev-penalty-om-lease-insurance-bgfee-charges;other_income=mm_income;pbt=ebitda+other_income-dep-interest-ci-nci-refi_fee
                eligible=(ci+nci)*x['sponsor_interest_deductible_pct']/100
                if x['interest_deduction_ebitda_pct']>0:eligible=min(eligible,max(0,ebitda*x['interest_deduction_ebitda_pct']/100-interest))
                taxable=ebitda+other_income-interest-eligible-td-refi_fee;used=min(tax_loss,max(0,taxable));tax_loss=tax_loss-used+max(0,-taxable);tax=max(0,taxable-used)*x['tax']/100 if y>x['tax_holiday'] else 0.
                without=taxable+eligible;without_used=min(no_sponsor_loss,max(0,without));no_sponsor_loss=no_sponsor_loss-without_used+max(0,-without);tax_without_sponsor=max(0,without-without_used)*x['tax']/100 if y>x['tax_holiday'] else 0.
                pt=ebitda+bgfee-utd;pu=min(ploss,max(0,pt));ploss=ploss-pu+max(0,-pt);ptax=max(0,pt-pu)*x['tax']/100 if y>x['tax_holiday'] else 0.
                newdtl=(book-tax_wdv)*x['tax']/100 if x['deferred_tax'] else 0.;dtax=newdtl-dtl;pat=pbt-tax-dtax
                newcollateral=e.get('vppa_collateral_closing_cr',0.);dcollateral=newcollateral-collateral
                newwc=max(0,rev)*x['wc_days']/365 if y<n else 0.;dwc=newwc-wc;cfads_base=ebitda-tax-dwc+release-dcollateral;cfads=cfads_base-mm_contrib if x['mmra_cfads'] else cfads_base;cfads-=augmentation if x.get('augmentation_cfads',True) else 0.;merchant_excluded=max(0.,e['merchant_revenue'])*(1-x.get('lender_merchant_recognition_pct',100.)/100)
                unfunded_replacement=max(0.,replacement-mm_draw-(augmentation if x.get('augmentation_cfads',True) else 0.)) if x.get('lender_deduct_unfunded_replacement',False) else 0.
                lender_cfads=cfads-merchant_excluded-unfunded_replacement-e.get('environmental_lender_excluded_cr',0.)
                capacity=max(0.,lender_cfads/target)
                principal=0.
                if x['moratorium']<y<=tenor and balance>tol:
                    if x['debt_style']=='sculpted':principal=min(balance,max(0.,capacity-interest))
                    else:
                        basis,term=(refi_base,refi_term) if refi_active and refi_base>0 else (debt,tenor-x['moratorium']);principal=min(balance,basis/term if x['debt_style']=='flat' else max(0.,annuity(basis,rate,term)-interest))
                    if y==tenor and (x['debt_style']!='sculpted' or x['balloon_payment']):principal=balance
                    if balance-principal<=tol:principal=balance
                if fixed_principal is not None:principal=min(balance,float(fixed_principal[i]))
                closing=max(0.,balance-principal);service=principal+interest;dscr=cfads/service if service>1e-9 else None
                if dscr is not None:dsc.append(dscr)
                # CFO: senior interest in financing; interest income earned inside reserve, then reserve changes in CFI.
                cfo=ebitda+other_income-tax-dwc+release;cfi=-replacement-dr-mm_change-dcollateral;senior_cff=topup-principal-interest # noncash refinance fee added to debt; expensed in P&L
                # Mandatory senior / asset cash needs supported by additional common equity; sponsor notes subordinated.
                senior_cash_gap=max(0.,service-max(0.,cash+cfo+cfi));pre=cash+cfo+cfi+senior_cff;redemption=ncd if y==x['ncd_maturity'] else 0.;support=max(0.,redemption-pre);available=max(0.,pre+support-redemption);ncd_paid=min(ncd_due,available);available-=ncd_paid;ncd_due-=ncd_paid;ccd_paid=min(ccd_due,available) if y>=x['ccd_payment_start'] else 0.;available-=ccd_paid;ccd_due-=ccd_paid
                ncd-=redemption;conversion=ccd if y==x['ccd_conversion_year'] else 0.;ccd-=conversion;equity+=support+conversion;retained+=pat
                # Offtaker remains pure equity: optional interest-like preferred return is a
                # noncumulative shareholder distribution, not a tax-deductible coupon.
                # Senior debt, reserves and developer notes take priority. No operating support
                # is raised solely to pay the optional return.
                off_target=off0*x['offtaker_interest_rate']/100 if x['offtaker_interest_enabled'] and y>=x['offtaker_interest_start'] else 0.
                pref_cap=min(available,max(0,retained)) if x['distribution_policy']=='retained_profit' else available
                off_pref=min(off_target,pref_cap);available-=off_pref
                ordinary=available if x['distribution_policy']=='cash_sweep' else min(available,max(0,retained-off_pref)) if x['distribution_policy']=='retained_profit' else 0.
                if y==n and x['terminal_cash_release']:ordinary=available
                off_share=(x['offtaker_dividend_pct']/100 if x['offtaker_dividend_mode']=='fixed_pct' else off0/equity if equity>tol else 0.) if off0>tol and x['offtaker_dividend_enabled'] else 0.
                off_div=ordinary*off_share;sponsor_div=ordinary-off_div;div=ordinary+off_pref
                retained-=div;cff=senior_cff+support-redemption-ncd_paid-ccd_paid-div;net=cfo+cfi+cff;newcash=cash+net;assets=book+land+newprepaid+newwc+newreserve+nb+ni+newcollateral+newcash+max(0,-newdtl);liab=closing+ccd+ncd+ccd_due+ncd_due+max(0,newdtl);networth=equity+retained;check=assets-liab-networth
                equity_cf=sponsor_div+ccd_paid+ncd_paid+redemption-support;project_cf=ebitda+bgfee-ptax-dwc-replacement+release-dcollateral
                rows.append({**e,'restricted_vppa_collateral_cr':newcollateral,'restricted_vppa_collateral_change_cr':dcollateral,'date':monthshift(cod,12*y).isoformat(),'tariff':ppa_price,'ppa_revenue':ppa,'ppa_energy_revenue':energy_revenue,'capacity_fee_revenue':availability_fee,'capacity_shortfall_penalty_cr':capacity_penalty,'standalone_monthly_settlement':storage_monthly,'monthly_operating_energy':monthly_operating,'revenue':rev,'penalty':penalty,'om':om,'lease':lease,'lease_cash_paid':lease-release,'lease_prepaid_release':release,'lease_prepaid_balance':newprepaid,'insurance':insurance,'charges':charges,'bg_fee':bgfee,'ebitda':ebitda,'other_income':other_income,'depreciation':dep,'tax_depreciation':td,'interest':interest,'ccd_interest':ci,'ncd_interest':nci,'deductible_sponsor_interest':eligible,'pbt':pbt,'tax':tax,'deferred_tax':dtax,'total_tax':tax+dtax,'pat':pat,'taxable_profit':taxable,'tax_loss':tax_loss,'tax_without_sponsor_deduction':tax_without_sponsor,'sponsor_interest_tax_saving':tax_without_sponsor-tax,'project_tax':ptax,'opening_debt':opening,'refinance_fees_capitalised':refi_fee,'refinance_topup':topup,'principal':principal,'closing_debt':closing,'debt_service':service,'dsra':newreserve,'dsra_requirement':req,'dsra_change':dr,'working_capital':newwc,'working_capital_change':dwc,'replacement_capex':replacement,'bess_replacement':rb,'inverter_replacement':ri,'net_ppe':book,'land':land,'cfads':cfads,'cfads_before_mmra':cfads_base,'dscr':dscr,'dscr_target':target,'debt_service_capacity':capacity,'lender_cfads':lender_cfads,'merchant_revenue_excluded':merchant_excluded,'unfunded_replacement_deduction':unfunded_replacement,'lender_dscr':lender_cfads/service if service>1e-9 else None,'lender_dscr_breach':service>1e-9 and lender_cfads/service<target-1e-6,'interest_cover_shortfall':max(0.,interest-capacity),'dscr_breach':dscr is not None and dscr<target-1e-6,'equity_cf':equity_cf,'offtaker_cf':off_div+off_pref,'combined_equity_cf':equity_cf+off_div+off_pref,'offtaker_dividend':off_div,'offtaker_interest_target':off_target,'offtaker_interest_paid':off_pref,'offtaker_interest_shortfall':off_target-off_pref,'ordinary_dividend':ordinary,'developer_dividend':sponsor_div,'offtaker_dividend_share_pct':off_share*100,'offtaker_share_capital':off0,'developer_share_capital':equity-off0,'project_cf':project_cf,'opening_ccd':ccd_open,'closing_ccd':ccd,'ccd_conversion':conversion,'ccd_interest_paid':ccd_paid,'ccd_interest_payable':ccd_due,'opening_ncd':ncd_open,'closing_ncd':ncd,'ncd_redemption':redemption,'ncd_interest_paid':ncd_paid,'ncd_interest_payable':ncd_due,'mmra_bess_open':mm_b,'mmra_bess_contribution':mb,'mmra_bess_interest':ib,'mmra_bess_draw':db,'mmra_bess_balance':nb,'mmra_inverter_open':mm_i,'mmra_inverter_contribution':mi,'mmra_inverter_interest':ii,'mmra_inverter_draw':di,'mmra_inverter_balance':ni,'mmra_contribution':mm_contrib,'mmra_interest':mm_income,'mmra_draw':mm_draw,'mmra_balance':nb+ni,'opening_cash':cash,'closing_cash':newcash,'cfo':cfo,'cfi':cfi,'cff':cff,'net_cash_change':net,'additional_equity':support,'cash_need_before_support':support,'senior_cash_gap':senior_cash_gap,'dividend':div,'share_capital':equity,'retained_earnings':retained,'deferred_tax_asset':max(0,-newdtl),'deferred_tax_liability':max(0,newdtl),'total_assets':assets,'total_liabilities':liab,'total_equity':networth,'balance_sheet_check':check,'cashflow_check':newcash-cash-net})
                collateral=newcollateral;prepaid=newprepaid;opening=closing;reserve=newreserve;wc=newwc;cash=newcash;dtl=newdtl;mm_b=nb;mm_i=ni
            newreq=np.array([rows[i+1]['debt_service']*x['dsra_months']/12 if i+1<min(n,tenor) and x['dsra_mode']!='none' else 0. for i in range(n)])
            if float(np.max(abs(newreq-reqs)))<=tol:break
            reqs=(reqs+newreq)/2 if x['dsra_mode']=='BG' else newreq
        else:raise ValueError('Debt / DSRA calculation did not converge.')
        residual=rows[min(tenor,n)-1]['closing_debt'] if debt>tol else 0.;breaches=sum(r['dscr_breach'] for r in rows);lender_breaches=sum(r['lender_dscr_breach'] for r in rows);feasible=residual<=max(tol*2,1e-7) and not breaches and not lender_breaches
        dates=[r['date'] for r in construction]+[r['date'] for r in rows];ecf=[-r['equity_draw']-r['ccd_draw']-r['ncd_draw']+r['ccd_pre_interest']+r['ncd_pre_interest'] for r in construction]+[r['equity_cf'] for r in rows];ocf=[-r['offtaker_equity_draw'] for r in construction]+[r['offtaker_cf'] for r in rows];combined=[a+b for a,b in zip(ecf,ocf)];pcf=[-r['base_capex']-r['insurance'] for r in construction]+[r['project_cf'] for r in rows];cum=sum(ecf[:len(construction)])
        for r in rows:cum+=r['equity_cf'];r['cumulative_equity_cf']=cum
        bsmax=max(abs(r['balance_sheet_check']) for r in rows);fundmax=max(abs(r['funding_check']) for r in construction)
        if bsmax>max(1e-5,tol*100):raise ValueError(f'Balance sheet failed to reconcile: {bsmax:.6f} Cr')
        summary=dict(tariff=tariff,capex=capex,base_capex=base,idc=sum(r['idc'] for r in construction),fees=sum(r['fees'] for r in construction),construction_insurance=sum(r['insurance'] for r in construction),debt=debt,equity=sponsor+off0,developer_funding=sponsor,common_equity=eq0+off0,developer_common_equity=eq0,equity_pool=eq0+ccd0+off0,developer_equity_including_ccd=eq0+ccd0,offtaker_equity_pool_pct=100*off0/(eq0+ccd0+off0) if eq0+ccd0+off0>tol else None,offtaker_equity=off0,offtaker_interest_paid=sum(r['offtaker_interest_paid'] for r in rows),offtaker_interest_shortfall=sum(r['offtaker_interest_shortfall'] for r in rows),offtaker_dividends_paid=sum(r['offtaker_dividend'] for r in rows),offtaker_irr=xirr(ocf,dates) if off0>tol and residual<=max(tol*2,1e-7) else None,offtaker_npv=dated_npv(ocf,dates,x['discount_rate']/100) if off0>tol and residual<=max(tol*2,1e-7) else None,combined_equity_irr=xirr(combined,dates) if residual<=max(tol*2,1e-7) else None,ccd=ccd0,ncd=ncd0,effective_debt_pct=100*debt/capex if capex else 0.,equity_irr=xirr(ecf,dates) if residual<=max(tol*2,1e-7) else None,project_irr=xirr(pcf,dates),min_dscr=min(dsc) if dsc else None,average_dscr=float(np.mean(dsc)) if dsc else None,equity_npv=dated_npv(ecf,dates,x['discount_rate']/100) if residual<=max(tol*2,1e-7) else None,project_npv=dated_npv(pcf,dates,x['discount_rate']/100),target_npv=dated_npv(ecf,dates,x['target_irr']/100),supplied_mwh=en[0]['supplied_mwh'],shortfall_mwh=en[0]['shortfall_mwh'],iterations=it,debt_iterations=dit,debt_residual=residual,dscr_breaches=breaches,debt_feasible=feasible,converged=True,life_revenue=sum(r['revenue'] for r in rows),balance_sheet_max_error=bsmax,funding_max_error=fundmax,construction_start=monthshift(cod,-x['construction_months']).isoformat(),cod=x['cod_date'],ccd_residual=rows[-1]['closing_ccd'],sponsor_interest_unpaid=rows[-1]['ccd_interest_payable']+rows[-1]['ncd_interest_payable'],additional_equity=sum(r['additional_equity'] for r in rows),mmra_total=sum(r['mmra_contribution'] for r in rows),sponsor_interest_tax_saving=sum(r['sponsor_interest_tax_saving'] for r in rows))
        # Complete monthly construction statements; expenses/interest are capitalised rather than expensed.
        cumulative_land=0.;cumulative_prepaid=0.;opening_cash=0.
        for c in construction:
            acquisition=c.get('capex_land',0.) if x['cost_mode']=='detailed' or detailed_land else (land*c['base_capex']/base if base else 0.);cumulative_land+=acquisition;cumulative_prepaid+=c.get('capex_land_prepaid',0.);fund=c['equity_draw']+c['ccd_draw']+c['ncd_draw']+c['offtaker_equity_draw']+c['debt_draw'];net=fund-c['total_uses'];closing_cash=opening_cash+net
            c.update(land_acquisition=acquisition,land_balance=cumulative_land,lease_prepaid_balance=cumulative_prepaid,construction_in_progress=c['cwip']-cumulative_land-cumulative_prepaid,cfo=0.,cfi=-c['total_uses'],cff=fund,net_cash_change=net,opening_cash=opening_cash,closing_cash=closing_cash,share_capital=c['closing_equity']+c['closing_offtaker_equity'],total_assets=c['cwip']+closing_cash,total_liabilities=c['closing_debt']+c['closing_ccd']+c['closing_ncd'],total_equity=c['closing_equity']+c['closing_offtaker_equity'],balance_sheet_check=c['cwip']+closing_cash-c['closing_debt']-c['closing_ccd']-c['closing_ncd']-c['closing_equity']-c['closing_offtaker_equity']);opening_cash=closing_cash
        cod_balance=dict(date=x['cod_date'],net_ppe=capex-land-prepaid0,land=land,lease_prepaid_balance=prepaid0,closing_cash=0.,closing_debt=debt,closing_ccd=ccd0,closing_ncd=ncd0,share_capital=eq0+off0,developer_share_capital=eq0,offtaker_share_capital=off0,retained_earnings=0.,total_equity=eq0+off0,total_liabilities=debt+ccd0+ncd0,total_assets=capex,balance_sheet_check=capex-debt-ccd0-ncd0-eq0-off0)
        excluded=epc_schedule(x,construction,component_costs(x)); recovered=sum(c['epc_cash_to_developer'] for c in construction)
        group=[a+b['epc_cash_to_developer'] for a,b in zip(ecf,construction)]+ecf[len(construction):]
        cum=0.; peak=0.
        for c,a in zip(construction,group):
            cum+=a;peak=max(peak,-cum);c.update(group_developer_cashflow=a,cumulative_group_developer_cashflow=cum)
        summary.update(epc_contract_ex_gst=sum(c['epc_contract_ex_gst'] for c in construction),epc_execution_cost=sum(c['epc_execution_cost'] for c in construction),epc_gross_profit=sum(c['epc_gross_profit'] for c in construction),epc_tax=sum(c['epc_tax'] for c in construction),epc_net_profit=sum(c['epc_net_profit'] for c in construction),epc_cash_recovered=recovered,epc_lender_excluded_margin=excluded,lender_eligible_project_cost=capex-excluded,net_developer_capital_exposure=sponsor-recovered,peak_group_construction_exposure=peak,group_equity_irr=xirr(group,dates) if residual<=max(tol*2,1e-7) else None,group_equity_npv=dated_npv(group,dates,x['discount_rate']/100) if residual<=max(tol*2,1e-7) else None,return_basis=x['return_basis'])
        # COD coverage ratios: signed annual CFADS, discounted at entered senior rate.
        # No reserve credit, no refinancing adjustment; explicitly indicative.
        discount=x['interest']/100
        llcf=sum(r['cfads']/(1+discount)**(j+1) for j,r in enumerate(rows[:tenor]))
        plcf=sum(r['cfads']/(1+discount)**(j+1) for j,r in enumerate(rows))
        summary.update(llcr=llcf/debt if debt>tol else None,plcr=plcf/debt if debt>tol else None,coverage_basis='COD annual CFADS discounted at initial senior rate; excludes reserve credit and refinancing adjustments',fixed_principal_schedule=fixed_principal is not None,years_with_senior_cash_gap=sum(r['senior_cash_gap']>tol for r in rows),total_senior_cash_gap=sum(r['senior_cash_gap'] for r in rows))
        ld=[r['lender_dscr'] for r in rows if r['lender_dscr'] is not None];summary.update(lender_min_dscr=min(ld) if ld else None,lender_dscr_breaches=lender_breaches,lender_llcr=sum(r['lender_cfads']/(1+discount)**(j+1) for j,r in enumerate(rows[:tenor]))/debt if debt>tol else None,lender_merchant_recognition_pct=x.get('lender_merchant_recognition_pct',100.),merchant_revenue_share_pct=100*sum(r['merchant_revenue'] for r in rows)/sum(r['revenue'] for r in rows) if sum(r['revenue'] for r in rows)>0 else None)
        summary.update(land_mode=ls['mode'],land_purchase_cr=land,land_prepaid_cr=prepaid0,land_pre_cod_cr=sum(ls['pre_cod_monthly']),land_setup_cr=component_costs(x).get('land_setup',0.),lifetime_lease_expense_cr=sum(r['lease'] for r in rows),lifetime_lease_cash_cr=sum(r['lease_cash_paid'] for r in rows))
        screening(x,summary,rows)
        summary['selected_return_irr']=target_irr(x,summary)
        return dict(group_cashflows=group,summary=summary,annual=rows,construction=construction,cod_balance=cod_balance,cashflow_dates=dates,equity_cashflows=ecf,offtaker_cashflows=ocf,combined_equity_cashflows=combined,project_cashflows=pcf,component_capex=component_costs(x),cost_breakdown=breakdown(x),land_schedule=ls)
    limit=x['debt_pct']/100
    try:result=case(limit)
    except ValueError as e:
        if committed_debt is not None or x['debt_sizing']!='dscr_cap' or 'commitments incompatible' not in str(e):raise
        result=case(0.)
    if committed_debt is None and x['debt_sizing']=='dscr_cap' and not result['summary']['debt_feasible']:
        lo,hi=0.,limit;result=case(0.)
        for _ in range(25):
            mid=(lo+hi)/2
            try:trial=case(mid)
            except ValueError as e:
                if 'commitments incompatible' not in str(e):raise
                hi=mid;continue
            if trial['summary']['debt_feasible']:lo=mid;result=trial
            else:hi=mid
            if hi-lo<1e-7:break
    result['summary'].update(debt_style=x['debt_style'],debt_sizing=x['debt_sizing'],requested_debt_pct=x['debt_pct'],refinance_enabled=x['refinance_enabled'],debt_tenor=tenor)
    return result
