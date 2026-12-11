"""Optional economic direct allocation, with chronological four-slot banking."""
import numpy as np
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix

def plan(after,demand,slot,pid,caps,q,dt):
    n=len(after);out=np.zeros((n,6));ret=1-q['loss_pct']/100;matrix=np.asarray(q['matrix'],bool);rates=np.asarray(q['grid_rates']);cache={}
    def lim(k,rate=False):return np.inf if q[k] is None else q[k]*(dt if rate else 1)
    draw=np.minimum(demand,lim('oa_draw_mw',True));starts=np.r_[0,np.flatnonzero(np.diff(pid))+1,n]
    for a,b in zip(starts[:-1],starts[1:]):
        g=after[a:b];d=draw[a:b];s=slot[a:b];cap=caps[pid[a]];m=b-a;K=11
        key=(g.tobytes(),d.tobytes(),s.tobytes(),float(cap))
        if key in cache:out[a:b]=cache[key];continue
        upper=np.full(K*m,np.inf);lower=np.zeros(K*m);integrality=np.zeros(K*m);obj=np.zeros(K*m)
        rr=[];cc=[];vv=[];lo=[];hi=[]
        def constraint(cols,vals,l,u):
            rr.extend([len(lo)]*len(cols));cc.extend(cols);vv.extend(vals);lo.append(l);hi.append(u)
        for i in range(m):
            t=K*i;net=rates[s[i]]-q['ppa_tariff']-q['oa_charge'];dep=min(g[i],lim('deposit_mw',True),cap) if q['enabled'] and ret>0 else 0;w=min(d[i],lim('withdraw_mw',True)) if q['enabled'] else 0
            upper[t]=min(g[i],d[i]);upper[t+1]=dep;upper[t+2:t+6]=np.where(matrix[:,s[i]],w,0);upper[t+10]=1;integrality[t+10]=1
            obj[t]=-net;obj[t+1]=q['bank_charge']+1e-8;obj[t+2:t+6]=-net
            constraint([t,t+1],[1,1],-np.inf,g[i]);constraint([t,*range(t+2,t+6)],[1]*5,-np.inf,d[i]);constraint(list(range(t+2,t+6)),[1]*4,-np.inf,w)
            constraint([t+1,t+10],[1,-dep],-np.inf,0);constraint([*range(t+2,t+6),t+10],[1]*4+[w],-np.inf,w)
            for j in range(4):
                cols=[t+6+j,t+2+j];vals=[1,1]
                if i:cols.append(t-K+6+j);vals.append(-1)
                if j==s[i]:cols.append(t+1);vals.append(-ret)
                constraint(cols,vals,0,0)
            if np.isfinite(lim('balance_cap_mwh')):constraint(list(range(t+6,t+10)),[1]*4,-np.inf,lim('balance_cap_mwh'))
        constraint(list(range(1,K*m,K)),[1]*m,-np.inf,cap)
        A=coo_matrix((vv,(rr,cc)),shape=(len(lo),K*m)).tocsc();res=milp(obj,integrality=integrality,bounds=Bounds(lower,upper),constraints=LinearConstraint(A,lo,hi),options={'time_limit':120,'mip_rel_gap':0})
        if not res.success:raise ValueError('Discretionary banking optimisation did not establish optimality: '+res.message)
        z=np.maximum(res.x.reshape(m,K)[:,:6],0);out[a:b]=z
        if len(cache)<128:cache[key]=z
    return out
