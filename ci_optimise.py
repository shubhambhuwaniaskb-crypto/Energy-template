"""Sparse, chronological four-account banking LP, independently verified by account()."""
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix, csr_matrix, vstack

def plan_banking(after,demand,slot,pid,caps,q,dt):
    n=len(after);plan=np.zeros((n,5));ret=1-q['loss_pct']/100
    def lim(k,rate=False):return np.inf if q[k] is None else q[k]*(dt if rate else 1)
    direct=np.minimum(np.minimum(after,demand),lim('oa_draw_mw',True))
    dep=np.minimum(np.maximum(after-direct,0),lim('deposit_mw',True))
    need=np.minimum(np.minimum(np.maximum(demand-direct,0),np.maximum(lim('oa_draw_mw',True)-direct,0)),lim('withdraw_mw',True))
    if not q['enabled'] or ret<=0 or lim('balance_cap_mwh')==0:return plan
    mode=q['banking_strategy'];matrix=np.asarray(q['matrix'],bool);rates=np.asarray(q['grid_rates']);cache={}
    starts=np.r_[0,np.flatnonzero(np.diff(pid))+1,n]
    for a,b in zip(starts[:-1],starts[1:]):
        cap=caps[pid[a]]
        if cap<=0:continue
        idx=np.flatnonzero((dep[a:b]>1e-10)|(need[a:b]>1e-10))+a
        if not len(idx):continue
        u=dep[idx];v=need[idx];s=slot[idx];m=len(idx)
        # Identical settlement periods (e.g. repeated daily shape) share exact solution.
        key=(u.tobytes(),v.tobytes(),s.tobytes(),float(cap))
        if key in cache:plan[idx]=cache[key];continue
        if not np.any(u):continue
        if not np.any(v) and mode=='optimal_volume':
            rem=min(cap,lim('balance_cap_mwh')/ret);out=np.zeros((m,5))
            for i in range(m):out[i,0]=min(rem,u[i]);rem-=out[i,0]
            plan[idx]=out;cache[key]=out;continue
        # Per event: deposit, four source withdrawals, four closing inventories.
        # Bounds prohibit withdrawal from ineligible source slots and constrain deposit.
        size=9*m;t=np.arange(m);ii=np.arange(m*4);r=ii;j=ii%4;event=ii//4
        cols=np.r_[9*event+5+j,9*event+1+j,9*(event[event>0]-1)+5+j[event>0],9*t]
        rows=np.r_[r,r,r[event>0],4*t+s]
        vals=np.r_[np.ones(len(r)*2),-np.ones(np.count_nonzero(event>0)),-ret*np.ones(m)]
        eq=coo_matrix((vals,(rows,cols)),shape=(4*m,size)).tocsr()
        ub_rows=[np.repeat(t,4),np.zeros(m,dtype=int)+m];ub_cols=[(9*t[:,None]+np.arange(1,5)).ravel(),9*t];ub_data=[np.ones(4*m),np.ones(m)];rhs=[v,np.array([cap])]
        if np.isfinite(lim('balance_cap_mwh')):
            ub_rows.append(np.repeat(t+m+1,4));ub_cols.append((9*t[:,None]+np.arange(5,9)).ravel());ub_data.append(np.ones(4*m));rhs.append(np.full(m,lim('balance_cap_mwh')))
        rhs=np.concatenate(rhs);ub=coo_matrix((np.concatenate(ub_data),(np.concatenate(ub_rows),np.concatenate(ub_cols))),shape=(len(rhs),size)).tocsr()
        bounds=np.full((size,2),np.inf);bounds[:,0]=0;bounds[9*t,1]=u
        bounds[(9*t[:,None]+np.arange(1,5)).ravel(),1]=np.where(matrix[:,s].T,v[:,None],0).ravel()
        c=np.zeros(size);wi=(9*t[:,None]+np.arange(1,5)).ravel()
        if mode=='optimal_savings':
            c[wi]=-np.repeat(rates[s]-q['ppa_tariff']-q['oa_charge'],4);c[9*t]=q['bank_charge']
        else:c[wi]=-1
        def solve(obj,A=ub,bvec=rhs):
            rr=linprog(obj,A_ub=A,b_ub=bvec,A_eq=eq,b_eq=np.zeros(4*m),bounds=bounds,method='highs');
            if not rr.success:raise ValueError('Banking optimisation failed: '+rr.message)
            return rr
        rr=solve(c)
        if mode=='optimal_volume':
            # Preserve maximum withdrawals exactly; secondary objective maximises deposits
            # and favours earlier withdrawals for deterministic tie-breaking.
            c2=np.zeros(size);c2[9*t]=-1;c2[wi]=-np.repeat((m-t)/(max(1,m)*1000),4)
            rr=solve(c2,vstack([ub,csr_matrix(c[None,:])],format='csr'),np.r_[rhs,rr.fun+1e-8])
        out=np.maximum(rr.x.reshape(m,9)[:,:5],0);plan[idx]=out
        if len(cache)<128:cache[key]=out
    return plan
