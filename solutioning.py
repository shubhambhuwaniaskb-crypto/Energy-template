"""Chronological renewable-only battery dispatch. All block quantities are AC MWh
except internal usable SOC; MW limits are AC side. No simultaneous charge/discharge.
"""
import numpy as np
try:
    from numba import njit
except ImportError:
    def njit(*args,**kwargs): return lambda f:f

COLUMNS=['generation_mwh','delivery_mwh','shortfall_mwh','excess_mwh','closing_soc_mwh','charge_mwh','discharge_mwh','opening_soc_mwh','direct_ppa_mwh','min_target_mwh','max_target_mwh','storage_loss_mwh','capacity_mwh']

@njit(cache=True)
def dispatch_blocks(gen, minimum, maximum, capacity, charge_mw, discharge_mw, eff_charge, eff_discharge, dt, soc, minimum_first=False, discharge_budget=np.inf):
    out=np.zeros((len(gen),13)); soc=max(0.,min(soc,capacity))
    for i in range(len(gen)):
        g=gen[i]; opening=soc; lo=minimum[i]; hi=maximum[i]
        target=lo if minimum_first else hi
        direct=min(g,target); discharge=0.; charge=0.
        if direct<target:
            discharge=max(0.,min(target-direct,discharge_mw*dt,soc*eff_discharge,max(0.,discharge_budget)))
            soc-=discharge/eff_discharge;discharge_budget-=discharge
        elif g>direct:
            charge=max(0.,min(g-direct,charge_mw*dt,(capacity-soc)/eff_charge))
            soc+=charge*eff_charge
        # In minimum-first mode use remaining contemporaneous generation for optional PPA delivery.
        extra_direct=min(max(0.,g-direct-charge),max(0.,hi-direct-discharge))
        direct+=extra_direct
        delivered=direct+discharge; surplus=max(0.,g-direct-charge)
        soc=max(0.,min(soc,capacity))
        loss=charge*(1-eff_charge)+discharge*(1/eff_discharge-1)
        out[i,0]=g; out[i,1]=delivered; out[i,2]=max(0.,lo-delivered); out[i,3]=surplus; out[i,4]=soc; out[i,5]=charge; out[i,6]=discharge; out[i,7]=opening; out[i,8]=direct; out[i,9]=lo; out[i,10]=hi; out[i,11]=loss; out[i,12]=capacity
    return out,soc

def dispatch(gen,minimum,maximum,capacity,power,eff,dt,soc):
    """Backward-compatible call for existing tests/integrations."""
    out,closing=dispatch_blocks(gen,minimum,maximum,capacity,power,power,eff,eff,dt,soc)
    return out[:,:7],closing
