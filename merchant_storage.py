"""Merchant-only storage LP; scheduled import/export windows avoid simultaneous flow.
Prices in INR/kWh; energy in AC MWh; SOC in internal MWh.
"""
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import diags,hstack,csr_matrix
from grid_limits import effective_limit

def dispatch(x,n,cap,cm,dm,ec,ed,dt,opening,p,y,budget):
    hours=np.arange(n)//round(1/dt)%24
    availability=np.asarray(x['charging_profile'])[hours]/100
    from standalone import charging_rates
    prices=np.broadcast_to(np.asarray(p,dtype=float),(n,)); rates=charging_rates(x,p,y,n)
    cmax=availability*min(x['pss_mw'],x['charging_import_mw'],cm,x['radial_network']['trunk_mw'] if x.get('radial_network') else float('inf'))*dt
    # A positive charging window is reserved for charging (no simultaneous import/export).
    dmax=np.where(availability>0,0.,min(effective_limit(x),dm)*dt)
    ident=diags(np.ones(n),0,format='csr');diff=diags([np.ones(n),-np.ones(n-1)],[0,-1],shape=(n,n),format='csr')
    eq=hstack([-ec*ident,ident/ed,diff],format='csr');rhs=np.zeros(n);rhs[0]=opening
    bounds=np.column_stack([np.zeros(3*n),np.r_[cmax,dmax,np.full(n,cap)]]);bounds[-1]=[0,0]
    ub=hstack([csr_matrix((1,n)),csr_matrix(np.ones((1,n))),csr_matrix((1,n))],format='csr') if np.isfinite(budget) else None
    q=linprog(np.r_[rates+1e-7,-prices+x['merchant_charge']+x['cycle_value']+1e-7,np.zeros(n)],A_eq=eq,b_eq=rhs,A_ub=ub,b_ub=[budget] if ub is not None else None,bounds=bounds,method='highs')
    if not q.success:raise ValueError('Merchant storage dispatch failed: '+q.message)
    c,d,soc=np.maximum(q.x.reshape(3,n),0);op=np.r_[opening,soc[:-1]];z=np.zeros(n)
    out=np.column_stack([z,z,z,d,soc,c,d,op,z,z,z,c*(1-ec)+d*(1/ed-1),np.full(n,cap)])
    return out,c,rates,cmax,d
