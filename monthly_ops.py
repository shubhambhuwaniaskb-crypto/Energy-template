"""Monthly physical and operating revenue ledger, not a monthly cash flow or tax model."""
import numpy as np

def ledger(x,y,steps,gen,required,renewable_delivery,purchase,sale,imported,price,buy_rates,charge_rates):
    ends=np.cumsum([0,31,28,31,30,31,30,31,31,30,31,30,31])*24*steps
    tariff=x['tariff']*(1+x['ppa_escalation']/100)**y
    p=np.broadcast_to(price,gen.shape); b=np.broadcast_to(buy_rates,gen.shape)
    rows=[]
    for m,(a,z) in enumerate(zip(ends[:-1],ends[1:])):
        sl=slice(a,z);d=float((renewable_delivery[sl]+purchase[sl]).sum());s=float(sale[sl].sum());
        rows.append(dict(month=m+1,generation_mwh=float(gen[sl].sum()),scheduled_delivery_mwh=float(required[sl].sum()),delivered_mwh=d,merchant_mwh=s,green_purchase_mwh=float(purchase[sl].sum()),charging_import_mwh=float(imported[sl].sum()),ppa_energy_revenue_cr=d*tariff/10000,merchant_revenue_cr=float(np.dot(sale[sl],p[sl]))/10000,green_cost_cr=float(np.dot(purchase[sl],b[sl]))/10000,charging_cost_cr=float(np.dot(imported[sl],charge_rates[sl]))/10000,delivery_and_merchant_fees_cr=(d*(x['psm_charge']+x['transmission_charge'])+s*x['merchant_charge'])/10000))
    return rows
