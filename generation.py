"""Resource-to-dispatch ledger. Average MW resource factors; all flow arrays MWh.
Generation losses are applied before the common dispatch bus (not to storage twice).
"""
from client_data import generation_required
import numpy as np

# Preserve the first 18 columns of the original dispatch export/API.
AUDIT_COLUMNS = ['wind_resource_mwh','solar_resource_mwh','wind_rating_loss_mwh','solar_rating_loss_mwh','wind_availability_loss_mwh','solar_availability_loss_mwh','solar_clipping_mwh','auxiliary_loss_mwh','collection_loss_mwh','net_wind_mwh','net_solar_mwh','ppa_required_mwh','ppa_physical_limit_mwh','renewable_available_for_charge_mwh','charge_power_limit_mwh','charge_soc_limit_mwh','battery_charge_headroom_mwh','battery_discharge_headroom_mwh','battery_to_ppa_mwh','ppa_shortfall_before_purchase_mwh','ppa_shortfall_after_purchase_mwh','direct_merchant_mwh','curtailment_mwh','export_mwh','block_energy_error_mwh','block_soc_error_mwh','ppa_direct_available_mwh','ppa_max_possible_mwh','ppa_shortfall_at_max_discharge_mwh','pss_limit_mw','connectivity_limit_mw','contract_export_limit_mw','effective_export_limit_mw','export_power_mw','export_headroom_mw','export_limit_binding','charging_import_mwh','charging_import_limit_mwh','charging_price_inr_per_kwh']

def resource_ledger(x,resource,y,dt):
    t=x['tender_rules']; active=t['enabled']; w=x['wind_mw']; s=x['solar_mwp']
    wr=resource[:,0]*w*(1-x['wind_deg']/100)**y*dt
    sr=resource[:,1]*s*(1-x['solar_deg']/100)**y*dt
    # Input is normalized to nameplate. Clip at rating before availability.
    wc=np.minimum(wr,w*dt); sc=np.minimum(sr,s*dt)
    wa=wc*(t['wind_availability_pct']/100)
    sa=sc*(t['solar_availability_pct']/100)
    dcac=t['solar_dc_ac']
    sac=np.minimum(sa,s/dcac*dt) if dcac>0 else sa
    aux=x['aux_pct']/100 if x['generation_aux_basis']=='all' else 0
    delivery=t['delivery_loss_pct']/100
    auxloss=(wa+sac)*aux; coll=(wa+sac)*(1-aux)*delivery
    wn=wa*(1-aux)*(1-delivery); sn=sac*(1-aux)*(1-delivery)
    # Client net AC profile already includes plant losses, clipping and availability.
    # Do not deduct these again; external PSS export still enforced downstream.
    if x.get('wind_profile_basis')=='net_ac':
        wc=wa=wr;wn=wr
    if x.get('solar_profile_basis')=='net_ac':
        sc=sa=sac=sr;sn=sr
    gross_bus=(np.zeros_like(wr) if x.get('wind_profile_basis')=='net_ac' else wa)+(np.zeros_like(sr) if x.get('solar_profile_basis')=='net_ac' else sac)
    auxloss=gross_bus*aux;coll=gross_bus*(1-aux)*delivery
    from network import apply
    wn,sn,network_loss=apply(x,wn,sn,dt);coll=coll+network_loss
    return wn+sn, np.column_stack([wr,sr,wr-wc,sr-sc,wc-wa,sc-sa,sa-sac,auxloss,coll,wn,sn])

def check_blocks(out,ledger,required,purchased,sale,md,cm,dm,ec,ed,dt,export_limit,year,pss_mw=0.,connectivity_mw=0.,contract_export_mw=0.,explicit_grid=False,charging_import=None,charging_rate=None,import_bound=None):
    g,d,_,ex,soc,c,b,op,direct,lo,hi,loss,cap=out.T
    imported=np.zeros(len(g)) if charging_import is None else np.asarray(charging_import)
    rates=np.zeros(len(g)) if charging_rate is None else np.asarray(charging_rate)
    impmax=np.zeros(len(g)) if import_bound is None else np.asarray(import_bound)
    # All quantities on common AC bus; SOC is usable internal energy.
    tol=1e-6+1e-9*max(1.,float(np.max(g)),float(np.max(cap)))
    def verify(label,violation):
        v=np.asarray(violation); bad=np.flatnonzero(v>tol)
        if bad.size:raise ValueError(f'Year {year}: {label}, block {bad[0]+1}, error {v.flat[bad[0]]:.6g} MWh.')
    if not np.isfinite(out).all() or not all(np.isfinite(a).all() for a in (ledger,required,purchased,sale,md)):raise ValueError('Non-finite generation or dispatch ledger.')
    verify('negative flow/SOC',-np.min(np.column_stack([out,purchased,sale,md]),axis=1))
    verify('generation loss ledger',np.abs(ledger[:,0]+ledger[:,1]-ledger[:,2:9].sum(1)-g))
    verify('direct renewable generation',direct-g);verify('available charging energy',direct+c-g-imported);verify('charging import limit',imported-impmax);verify('import must be stored',imported-c);verify('simultaneous import/export',np.minimum(imported,d+purchased+sale))
    verify('charge power',c-cm*dt);verify('discharge power',b-dm*dt)
    verify('SOC capacity',np.maximum(soc-cap,op-cap));verify('simultaneous charge/discharge',np.minimum(c,b))
    verify('SOC continuity',np.abs(op[1:]-soc[:-1]));socerr=op+c*ec-b/ed-soc;verify('SOC transition',np.abs(socerr))
    verify('battery discharge allocation',np.abs(d-direct-(b-md)));verify('merchant battery flow',md-b)
    verify('PPA dispatch ceiling',d-hi);verify('green purchase exceeds scheduled deficit',purchased-np.maximum(0,required-d))
    verify('merchant exceeds excess',sale-ex);verify('merchant battery discharge not exported',md-sale)
    curtail=ex-sale;total=d+purchased;export=total+sale
    for label,limit in [('PSS injection capacity',pss_mw),('sanctioned connectivity capacity',connectivity_mw),('contract export capacity',contract_export_mw),('grid export capacity',export_limit)]:
        if limit>0 or (explicit_grid and label!='contract export capacity'):verify(label,export-limit*dt)
    err=g+imported+op+purchased-total-sale-curtail-loss-soc
    verify('energy conservation',np.abs(err))
    verify('battery losses',np.abs(loss-c*(1-ec)-b*(1/ed-1)))
    avail=np.maximum(0,g-direct);soc_room=np.maximum(0,cap-op)/ec
    charge_possible=np.minimum(np.minimum(avail+impmax,cm*dt),soc_room)
    discharge_possible=np.minimum(dm*dt,op*ed)
    verify('charge available',c-charge_possible);verify('discharge available',b-discharge_possible)
    direct_available=np.minimum(g,hi);ppa_possible=np.minimum(hi,direct_available+discharge_possible)
    extra=np.column_stack([ledger,required,hi,avail,np.full(len(g),cm*dt),soc_room,charge_possible,discharge_possible,b-md,np.maximum(0,required-d),np.maximum(0,required-total),sale-md,curtail,export,err,socerr,direct_available,ppa_possible,np.maximum(0,required-ppa_possible)])
    exp_mw=export/dt
    headroom=np.maximum(0,export_limit-exp_mw) if export_limit>0 or explicit_grid else np.zeros(len(g))
    binding=(headroom<=tol/dt).astype(float) if export_limit>0 or explicit_grid else np.zeros(len(g))
    extra=np.column_stack([extra,*[np.full(len(g),v) for v in (pss_mw,connectivity_mw,contract_export_mw,export_limit)],exp_mw,headroom,binding,imported,impmax,rates])
    metrics={k:float(extra[:,i].sum()) for i,k in enumerate(AUDIT_COLUMNS) if k not in ('block_energy_error_mwh','block_soc_error_mwh','charge_power_limit_mwh','charge_soc_limit_mwh','battery_charge_headroom_mwh','battery_discharge_headroom_mwh','pss_limit_mw','connectivity_limit_mw','contract_export_limit_mw','effective_export_limit_mw','export_power_mw','export_headroom_mw','export_limit_binding','charging_import_limit_mwh','charging_price_inr_per_kwh')}
    metrics.update(dispatch_blocks_checked=len(g),max_block_energy_error_mwh=float(np.max(np.abs(err))),max_block_soc_error_mwh=float(np.max(np.abs(socerr))),max_charge_mw=float(c.max()/dt),max_discharge_mw=float(b.max()/dt),max_export_mw=float(export.max()/dt),ppa_shortfall_blocks=int(np.count_nonzero(extra[:,20]>1e-6)))
    metrics.update(pss_limit_mw=pss_mw,connectivity_limit_mw=connectivity_mw,contract_export_limit_mw=contract_export_mw,effective_export_limit_mw=export_limit,export_limit_binding_blocks=int(binding.sum()),max_export_headroom_mw=float(headroom.max()))
    return extra,metrics

def compare_resolutions(raw,generation=None,price_text=None):
    """Same native 15-minute resource, hourly averaged, same commercial inputs.
    Independent dispatch at each resolution; do not claim subhour fidelity for hourly inputs.
    """
    from engine import validate,profile_for,market_prices,energy,ROOT
    from standalone import needs_prices
    from finance3 import financial
    from reconciliation import reconcile
    x=validate(raw)
    if x.get('demand_profile') is not None:
        raise ValueError('Dual-resolution comparison requires the hourly schedule or tender peak windows; custom block demand may have different contractual meaning at each resolution.')
    p=profile_for(x,generation,35040)
    h=p.reshape(*p.shape[:-2],8760,4,2).mean(axis=-2)
    prices=market_prices(x,price_text) if needs_prices(x) else None
    cases=[]; annual=[]
    keys=['charging_import_mwh','charging_energy_cost','generation_mwh','net_solar_mwh','net_wind_mwh','direct_ppa_mwh','battery_to_ppa_mwh','charge_mwh','discharge_mwh','loss_mwh','capacity_loss_mwh','opening_soc_mwh','closing_soc','supplied_mwh','ppa_required_mwh','ppa_shortfall_before_purchase_mwh','ppa_shortfall_after_purchase_mwh','green_purchase_mwh','sold_mwh','battery_merchant_mwh','curtailment_mwh','ppa_shortfall_blocks','dispatch_blocks_checked','max_block_energy_error_mwh','max_block_soc_error_mwh','max_charge_mw','max_discharge_mw','max_export_mw','pss_limit_mw','connectivity_limit_mw','contract_export_limit_mw','effective_export_limit_mw','export_limit_binding_blocks','max_export_headroom_mw','shortfall_mwh','merchant_revenue','ppa_revenue','penalty']
    for resolution,profile in ((15,p),(60,h)):
        z=validate({**raw,'resolution':resolution}); e,_,_=energy(z,profile,prices,False); f=financial(z,e); reconcile(z,e,f); summary=f['summary']; rows=f['annual']
        for r in rows:annual.append({'resolution_minutes':resolution,'year':r['year'],**{k:r.get(k,0) for k in keys},'tender_pass':r.get('tender_pass')})
        cases.append({'resolution_minutes':resolution,'equity_irr':summary['equity_irr'],'project_irr':summary['project_irr'],'minimum_dscr':summary['min_dscr'],'tender_years_passed':sum(bool(r.get('tender_pass')) for r in rows) if z['tender_rules']['enabled'] else None,'year_one':{k:rows[0].get(k,0) for k in keys},'lifetime_blocks':sum(r['dispatch_blocks_checked'] for r in rows),'max_block_energy_error_mwh':max(r['max_block_energy_error_mwh'] for r in rows),'max_block_soc_error_mwh':max(r['max_block_soc_error_mwh'] for r in rows)})
    return {'cases':cases,'annual':annual,'note':('Standalone BESS: the same hourly contractual charging and discharge windows are used at both resolutions. Charging import, discharge, SOC and financial schedules are independently reconciled.' if x.get('project_type')=='standalone_bess' else 'Matched 15-minute resource averaged into hourly MW; hourly market prices repeated in quarters or quarter-hour prices averaged to hours. Physical clipping, power constraints, charging, export and penalties recalculated independently. Hourly netting can mask within-hour shortages; use the actual contractual settlement resolution.')}
