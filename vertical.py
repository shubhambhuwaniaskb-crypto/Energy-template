"""Business segment boundary. Internal reference MW is a technical denominator, not a tender commitment."""
from copy import deepcopy

def normalize(raw,vertical):
    r=deepcopy(raw)
    if vertical not in ('ci','vppa'):raise ValueError('Invalid independent vertical')
    # Explicit common reference, independent of any previously entered Utility bid size.
    r.update(business_vertical=vertical,bid_mw=max(1.,float(r.get('solar_mwp',0) or 0)+float(r.get('wind_mw',0) or 0)),min_profile=[0]*24,max_profile=[0]*24,annual_cuf=0.,monthly_cuf=[0]*12,annual_min=[0]*25,annual_max=[100]*25,solar_cuf_cap=False,annual_profile_mode='fixed_hourly',penalty_mode='annual',green_enabled=False,tender_rules={'enabled':False},demand_profile=None,dispatch_mode='scheduled',capacity_fee_lakh_mw_month=0.)
    if vertical=='ci':r.update(environmental_markets=None,tariff=0.)
    return r
