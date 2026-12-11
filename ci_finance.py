"""C&I developer finance adapter. Consumer pays configured OA/banking fees;
SPV's separate transmission/PSM/merchant charges remain in finance inputs.
Bank settlement credits are treated as noncontracted revenue for lender haircuts.
"""
from finance3 import financial
from reconciliation import reconcile

def energy_rows(annual,settings):
    rows=[]
    for i,a in enumerate(annual):
        delivered=a['renewable_delivery_mwh'];cash_expiry=a['expiry_mwh'] if settings['expiry']=='cash' else 0.
        sold=a['surplus_mwh']+cash_expiry;merchant=a['developer_surplus_revenue_cr']+a['developer_settlement_revenue_cr']
        bp=a.get('battery',{});opening=bp.get('opening_soc_mwh',0.);closing=bp.get('closing_soc',0.)
        gen=a.get('raw_generation_mwh',a['generation_mwh']);loss=bp.get('loss_mwh',0.)
        curtailed=a['plant_curtailment_mwh']+a['wheeling_loss_mwh']+a['bank_loss_mwh']+a['expiry_mwh']-cash_expiry
        rows.append(dict(**bp,year=i+1,generation_mwh=gen,supplied_mwh=delivered,shortfall_mwh=0.,sold_mwh=sold,merchant_revenue=merchant,realised_excess_tariff=merchant*10000/sold if sold else 0.,curtailed_mwh=curtailed,**({} if bp else dict(opening_soc_mwh=opening,closing_soc=closing,charge_mwh=0.,discharge_mwh=0.,loss_mwh=loss,capacity_loss_mwh=0.,battery_charge_efficiency_pct=100.,battery_discharge_efficiency_pct=100.))))
    return rows

def calculate(x,annual,settings):
    x={**x,'tariff':settings['ppa_tariff'],'ppa_escalation':0.,'capacity_fee_lakh_mw_month':0.}
    en=energy_rows(annual,settings);r=financial(x,en)
    r['reconciliation']=reconcile(x,en,r)
    for a,f in zip(annual,r['annual']):
        if abs(a['developer_gross_revenue_cr']-f['revenue'])>1e-6+1e-9*abs(f['revenue']):raise ValueError('C&I developer revenue reconciliation failed.')
    r['billing_basis']='PPA billed on direct and redeemed bank energy; residual export and paid expiry are noncontracted revenue. Consumer pays stated OA and banking charges. Annual integrated SPV statements; no take-or-pay or statutory captive determination.'
    return r
