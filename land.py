"""Land assumptions transcribed from SolarWindBess-Govt Tender Model.xlsm.
Amounts INR/acre; financial outputs crore. No external tax validation.
"""
from copy import deepcopy
import math
HEADS=['Land aggregator','NA conversion','Stamp duty','Mutation','TSR','DHC','Town planning','Registration','Land advertisement','Land ESIA study','Crop compensation','Land other']
def parcel(name,acres,override,purchase,esc,pre,advance,advance_pct,acq,rent,charges,source):
    return dict(name=name,acres_per_unit=acres,total_acres_override=override,purchase_pct=purchase,lease_years=25,escalation_pct=esc,escalation_interval=3,first_escalation_year=3,pre_cod_months=pre,advance_years=advance,advance_pct=advance_pct,purchase_rate=acq,purchase_gst=18,lease_rate=rent,lease_gst=18,charges=[dict(label=k,rate=v,gst=18,basis='all') for k,v in charges],source=source)
LAND_DEFAULTS=dict(land_mode='legacy',land_parcels={
 'solar':parcel('Solar',2.8,0,0,5,24,1,100,1000000,50000,list(zip(HEADS,[200000,25000,15000,15000,8000,15000,10000,2500,500,100,2500,2100])),'Assumption!F139:H165'),
 'wind':parcel('Wind',6,0,10,3.5,24,1,20,500000,30000,list(zip(HEADS,[30000,5000,5000,5000,2500,2500,2500,2500,100,100,2500,2500]))+[('Aerial right',2500),('ROW',2500)],'Assumption!P205:Q233 (active F values zero because no wind); WTG F171 = 3.15 MW'),
 'pss':parcel('PSS / substation',0,15,100,3.5,12,0,0,2500000,0,list(zip(HEADS,[0]*12))+[('ROW',0)],'Assumption!F311:H338'),
 'bess':parcel('BESS separate site',0,0,100,0,0,0,0,0,0,[],'Additional optional site; workbook has no separate BESS land head')},land_wtg_rating_mw=3.15)
# BESS default zero assumes co-location; separate acreage can be entered.
def validate_land(x):
    if x['land_mode'] not in ('legacy','detailed'):raise ValueError('Invalid land mode.')
    if x['land_mode']=='legacy':return x
    if not isinstance(x['land_parcels'],dict) or set(x['land_parcels'])!=set(LAND_DEFAULTS['land_parcels']):raise ValueError('Land parcels must contain solar, wind, pss and bess.')
    if x['land_wtg_rating_mw']<=0:raise ValueError('Land WTG rating must be positive.')
    if x['cost_mode']=='detailed' and any(r['rate_cr'] and (r['group']=='land' or r['id'] in ('c044','c045','c046','c047')) for r in x['cost_rows']):raise ValueError('Move nonzero legacy land costs to Land & lease before enabling detailed land; do not count them twice.')
    if x['land_cost']!=0:raise ValueError('Detailed land replaces legacy land_cost; set that input to zero.')
    p=deepcopy(x['land_parcels'])
    for k,r in p.items():
        for f in ('acres_per_unit','total_acres_override','purchase_pct','lease_years','escalation_pct','escalation_interval','first_escalation_year','pre_cod_months','advance_years','advance_pct','purchase_rate','purchase_gst','lease_rate','lease_gst'):
            try:v=float(r[f])
            except (KeyError,ValueError,TypeError):raise ValueError(f'{k}: invalid {f}')
            if not math.isfinite(v) or v<0:raise ValueError(f'{k}: invalid {f}')
            if f in ('purchase_pct','advance_pct','purchase_gst','lease_gst','escalation_pct') and v>100:raise ValueError(f'{k}: {f} must be 0–100')
            if f in ('lease_years','escalation_interval','first_escalation_year','pre_cod_months','advance_years'):
                if not v.is_integer() or v>120:raise ValueError(f'{k}: invalid integer {f}')
                v=int(v)
            r[f]=v
        if r['escalation_interval'] not in (1,3,5):raise ValueError(f'{k}: choose yearly, every 3 or every 5 years.')
        if not isinstance(r['charges'],list) or len(r['charges'])>40:raise ValueError('Invalid land charges.')
        for c in r['charges']:
            if c['basis'] not in ('all','purchased','leased') or not isinstance(c['label'],str):raise ValueError('Invalid land cost basis.')
            for f in ('rate','gst'):
                c[f]=float(c[f]);v=c[f]
                if not math.isfinite(v) or v<0 or (f=='gst' and v>100):raise ValueError('Invalid land charge.')
        if r['advance_years']>x['years']:raise ValueError(f'{k}: advance years exceed operating life.')
    x['land_parcels']=p
    for k,r in p.items():
        if acres(x,k,r)*(1-r['purchase_pct']/100)>0:
            if r['lease_years']<x['years']:raise ValueError(f'{k}: lease must cover operating life; enter renewal assumptions in rate or extend term.')
            if r['lease_rate']<=0:raise ValueError(f'{k}: leased acreage requires positive rent.')
        if acres(x,k,r)*r['purchase_pct']/100>0 and r['purchase_rate']<=0:raise ValueError(f'{k}: purchased acreage requires positive purchase rate.')
    return x

def acres(x,k,r):
    units={'solar':x['solar_mwp'],'wind':x['wind_mw']/x['land_wtg_rating_mw'],'pss':x['bid_mw'],'bess':x['bess_mwh']}[k]
    return (r['total_acres_override'] or units*r['acres_per_unit']) if units>0 else 0.

def schedule(x):
    m=int(x['construction_months']);n=int(x['years']);pre=[0.]*m;advance=[0.]*m; annual=[dict(year=y+1,lease_expense=0.,lease_cash=0.,prepaid_release=0.,**{f'{k}_lease':0. for k in ('solar','wind','pss','bess')}) for y in range(n)];rows=[];parcels=[];warnings=[]
    if x['land_mode']!='detailed':return dict(mode='legacy',parcels=[],rows=[],annual=annual,pre_cod_monthly=pre,advance_monthly=advance,prepaid=0.,warnings=['Legacy lease per MWp is active; detailed acreage is not used.'])
    def row(k,label,group,q,rate,gst):
        net=q*rate/1e7;tax=net*gst/100;rows.append(dict(id=f'land-{k}-{len(rows)}',group=group,label=f'{k.upper()} — {label}',basis='fixed',quantity_factor=1.,rate_cr=rate/1e7,gst_pct=gst,negotiable=False,quantity=q,net_cr=net,gst_cr=tax,gross_cr=net+tax))
    for k,r in x['land_parcels'].items():
        a=acres(x,k,r);p=a*r['purchase_pct']/100;l=a-p
        if not a:continue
        row(k,'Purchase','land',p,r['purchase_rate'],r['purchase_gst'])
        for c in r['charges']:row(k,c['label'],'land_setup',{'all':a,'purchased':p,'leased':l}[c['basis']],c['rate'],c['gst'])
        lead=min(m,r['pre_cod_months']);interval=r['escalation_interval'];first=r['first_escalation_year'] or interval+1
        if l and r['pre_cod_months']>m:warnings.append(f'{k}: pre-COD lease months capped to construction duration ({m}); earlier land commitments not modelled.')
        def rate(j):
            # j is zero-based month from lease commencement; Excel convention configurable.
            yr=j//12+1; bumps=0 if yr<first else 1+(yr-first)//interval
            return r['lease_rate']*(1+r['escalation_pct']/100)**bumps
        def cost(j):return l*rate(j)*(1+r['lease_gst']/100)/1e7/12
        pretotal=sum(cost(j) for j in range(lead));
        for j in range(lead):pre[m-lead+j]+=cost(j)
        row(k,'Pre-COD rent','land_pre_cod',1,pretotal*1e7,0)
        # Gross rent already includes GST; show effective net/GST split on lump sums.
        rows[-1].update(rate_cr=pretotal/(1+r['lease_gst']/100),gst_pct=r['lease_gst'],net_cr=pretotal/(1+r['lease_gst']/100),gst_cr=pretotal-pretotal/(1+r['lease_gst']/100))
        up=0.;life=0.
        for y in range(n):
            exp=sum(cost(lead+12*y+j) for j in range(12));rel=exp*r['advance_pct']/100 if y<r['advance_years'] else 0.;up+=rel;life+=exp
            annual[y]['lease_expense']+=exp;annual[y]['lease_cash']+=exp-rel;annual[y]['prepaid_release']+=rel;annual[y][f'{k}_lease']=exp
        advance[-1]+=up
        row(k,'Operating rent paid in advance','land_prepaid',1,up*1e7,0)
        rows[-1].update(rate_cr=up/(1+r['lease_gst']/100),gst_pct=r['lease_gst'],net_cr=up/(1+r['lease_gst']/100),gst_cr=up-up/(1+r['lease_gst']/100))
        parcels.append(dict(site=k,total_acres=a,purchased_acres=p,leased_acres=l,pre_cod_lease_cr=pretotal,prepaid_cr=up,lifetime_lease_expense_cr=life,year1_lease_cr=annual[0][f'{k}_lease'],source=r['source']))
    return dict(mode='detailed',parcels=parcels,rows=rows,annual=annual,pre_cod_monthly=pre,advance_monthly=advance,prepaid=sum(advance),warnings=warnings)
