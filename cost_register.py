"""Editable EPC quantities, unit rates and GST; illustrative rates, not quotations or tax advice."""
import math
from collections import defaultdict
from copy import deepcopy
GROUPS=('solar','wind','bess','grid','other','land')
BASES={'solar_mwp':'Solar MWp','solar_mwac':'Solar MWac','wind_mw':'Wind MW','wtg':'WTG equivalent','bess_mwh':'BESS MWh','bess_mw':'BESS MW','bid_mw':'Contracted MW','fixed':'Fixed quantity','solar_acres':'Solar acres','wind_acres':'Wind acres','grid_acres':'Grid acres','tl_km':'Transmission km'}

def default_rows():
    rows=[]
    def add(g,label,basis,rate,gst=0,scale=True):
        rows.append(dict(id=f'c{len(rows)+1:03}',group=g,label=label,basis=basis,quantity_factor=1.,rate_cr=rate,gst_pct=gst,negotiable=scale))
    # Illustrative disaggregation preserving user-specified aggregate pre-tax costs at the reference sizing.
    for label,r,t in [('PV modules',1.65,5),('Mounting structure / MMS',.30,5),('Inverters',.15,5),('DC and AC cables',.16,18),('Inverter duty transformer',.10,18),('Internal evacuation',.12,18),('Civil works and roads',.20,18),('Installation and commissioning',.20,18),('Cleaning and monitoring',.07,18),('Other balance of system',.05,18)]:add('solar',label,'solar_mwp',r,t)
    for label,r in [('WTG generator / nacelle',3.15),('Blades',1.25),('Tower',1.25),('Foundation',.65),('Erection and crane pad',.50),('Site logistics',.30),('Unit substation',.25),('Internal roads',.22),('Internal transmission and fibre',.28),('Commissioning and other BOS',.15)]:add('wind',label,'wind_mw',r,0)
    for label,r in [('Cells / racks',.72),('Battery management system',.055),('Container and HVAC',.105),('Fire protection',.04)]:add('bess',label,'bess_mwh',r,0)
    for label,r in [('Power conversion system',.44),('EMS and controls',.08),('Transformer and switchgear',.24),('Civil works',.16),('Cables / metering / studies',.12),('Other electrical BOS',.08)]:add('bess',label,'bess_mw',r,0)
    for label,r in [('Power transformers',12),('Bays and switchgear',7),('Reactive power equipment',4),('Protection and metering',2),('Substation civil and BOS',3),('Transmission line',7)]:add('grid',label,'fixed',r,0)
    for label,r in [('Development and engineering',5),('Approvals and studies',2),('Contingency allowance',5),('Owner’s costs',3)]:add('other',label,'fixed',r,0)
    for label,b in [('Solar land purchase','solar_acres'),('Wind land purchase','wind_acres'),('Substation land purchase','grid_acres')]:add('land',label,b,0,0,False)
    for label in ['Land aggregation and conversion','Stamp duty and registration','Land legal / ESIA / compensation','Right of way'] :add('other',label,'fixed',0,0,False)
    return rows

COST_DEFAULTS=dict(cost_mode='summary',cost_rows=default_rows(),solar_dc_ac_ratio=1.3,wtg_rating_mw=3.3,solar_acres_per_mwp=4.,wind_acres_per_wtg=2.,grid_acres=5.,tl_km=10.)

def validate_costs(x):
    if x['cost_mode'] not in ('summary','detailed'):raise ValueError('Choose summary or detailed CAPEX.')
    for k in ('solar_dc_ac_ratio','wtg_rating_mw'):
        if not math.isfinite(x[k]) or x[k]<=0:raise ValueError(f'{k} must be positive.')
    for k in ('solar_acres_per_mwp','wind_acres_per_wtg','grid_acres','tl_km'):
        if not math.isfinite(x[k]) or x[k]<0:raise ValueError(f'{k} must be nonnegative.')
    rows=x['cost_rows']
    if not isinstance(rows,list) or not 1<=len(rows)<=200:raise ValueError('Cost register must contain 1–200 rows.')
    out=[];ids=set()
    for row in rows:
        if not isinstance(row,dict):raise ValueError('Invalid cost row.')
        r=dict(row); ident=r.get('id'); label=r.get('label')
        if not isinstance(ident,str) or not ident or ident in ids or not isinstance(label,str) or not label.strip() or len(label)>150:raise ValueError('Cost rows require unique IDs and descriptive names.')
        ids.add(ident)
        if r.get('group') not in GROUPS or r.get('basis') not in BASES:raise ValueError('Unknown cost group or quantity basis.')
        for k in ('quantity_factor','rate_cr','gst_pct'):
            try:v=float(r[k])
            except (KeyError,TypeError,ValueError):raise ValueError(f'{label}: invalid {k}.')
            if not math.isfinite(v) or v<0 or (k=='gst_pct' and v>100):raise ValueError(f'{label}: invalid {k}.')
            r[k]=v
        if not isinstance(r.get('negotiable'),bool):raise ValueError('Negotiable must be true or false.')
        out.append({k:r[k] for k in ('id','label','group','basis','quantity_factor','rate_cr','gst_pct','negotiable')})
    x['cost_rows']=out
    return x

def breakdown(x):
    q={'solar_mwp':x['solar_mwp'],'solar_mwac':x['solar_mwp']/x['solar_dc_ac_ratio'],'wind_mw':x['wind_mw'],'wtg':x['wind_mw']/x['wtg_rating_mw'],'bess_mwh':x['bess_mwh'],'bess_mw':max(x['charge_mw'],x['discharge_mw'],x['bess_mwh']/x['bess_hours'] if not (x['charge_mw'] and x['discharge_mw']) else 0),'bid_mw':x['bid_mw'],'fixed':1.,'solar_acres':x['solar_mwp']*x['solar_acres_per_mwp'],'wind_acres':x['wind_mw']/x['wtg_rating_mw']*x['wind_acres_per_wtg'],'grid_acres':x['grid_acres'],'tl_km':x['tl_km']}
    if x['cost_mode']=='summary':
        rows=[dict(id=g,group=g,label=l,basis=b,quantity_factor=1.,rate_cr=x[k],gst_pct=x[t] if t else 0.,negotiable=True) for g,l,b,k,t in [('solar','Solar turnkey','solar_mwp','solar_cost','solar_gst'),('wind','Wind turnkey','wind_mw','wind_cost','wind_gst'),('bess','BESS turnkey','bess_mwh','bess_cost','bess_gst'),('grid','Grid / evacuation','fixed','grid_cost',None),('other','Other project CAPEX','fixed','other_cost',None)]]
        if x.get('bess_power_cost',0)>0 and x['bess_mwh']>0:
            rows.append(dict(id='bess_power',group='bess',label='BESS PCS / power equipment',basis='bess_mw',quantity_factor=1.,rate_cr=x['bess_power_cost'],gst_pct=x['bess_gst'],negotiable=True))
    else:rows=x['cost_rows']
    out=[]
    for r in rows:
        quantity=q[r['basis']]*r['quantity_factor'];
        if (r['group']=='solar' and x['solar_mwp']==0) or (r['group']=='wind' and x['wind_mw']==0) or (r['group']=='bess' and x['bess_mwh']==0):quantity=0.
        net=quantity*r['rate_cr'];tax=net*r['gst_pct']/100
        out.append(dict(r,quantity=quantity,net_cr=net,gst_cr=tax,gross_cr=net+tax))
    if x.get('land_mode')=='detailed':
        from land import schedule
        # Dedicated land module replaces legacy land register rows, including ROW.
        out=[r for r in out if r['group']!='land' and r['id'] not in ('c044','c045','c046','c047')]
        out.extend(schedule(x)['rows'])
    return out

def totals(x):
    out=defaultdict(float)
    for r in breakdown(x):out[r['group']]+=r['gross_cr']
    return {k:out[k] for k in (*GROUPS,'land_setup','land_pre_cod','land_prepaid') if k in out or (k in GROUPS and x['cost_mode']=='detailed')}

def scaled(x,pct):
    z=deepcopy(x);factor=pct/100
    if x['cost_mode']=='detailed':
        for r in z['cost_rows']:
            if r['negotiable']:r['rate_cr']*=factor
    else:
        for k in ('solar_cost','wind_cost','bess_cost','bess_power_cost','grid_cost','other_cost','land_cost'):z[k]*=factor
    return z
