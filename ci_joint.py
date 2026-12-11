"""Settlement-horizon co-optimisation of physical storage and four banking accounts.
Direct renewable delivery is fixed first; physical charging from surplus, discharge only
into contemporaneous renewable demand deficits, no grid charging or BESS merchant sale.
Physical SOC and annual warranty throughput carry across settlement boundaries.
"""
import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix,csr_matrix,vstack
from ci_banking import periods

def dispatch(gen,demand,resolution,export_mw,q,cap,cm,dm,ec,ed,opening,budget,cycle_value):
    n=len(gen);steps=60//resolution;dt=1/steps;export=export_mw*dt;ret=1-q['wheeling_loss_pct']/100;bankret=1-q['loss_pct']/100
    slot=np.asarray(q['hour_slots'])[np.arange(n)//steps%24];pid=periods(n,steps,q['period']);starts=np.r_[0,np.flatnonzero(np.diff(pid))+1,n]
    def lim(k,rate=False):return np.inf if q[k] is None else q[k]*(dt if rate else 1)
    draw=lim('oa_draw_mw',True);high=np.minimum(demand,draw)
    directbus=np.minimum(np.minimum(gen,export),high/ret) if ret else np.zeros(n);direct=directbus*ret
    surplus=np.maximum(gen-directbus,0);need=np.maximum(high-direct,0)
    # Source direction is exclusive by construction. Export headroom also limits physical discharge.
    chmax=np.minimum(surplus,cm*dt);dismax=np.minimum(np.minimum(need/ret,np.maximum(export-directbus,0)),dm*dt) if ret else np.zeros(n)
    if not ret:chmax[:]=0
    # If the block has no unmet OA demand, a discharge cannot create a simultaneous deposit.
    depmax=np.minimum(np.minimum(surplus*ret,np.maximum(export-directbus,0)*ret),lim('deposit_mw',True));withdrawmax=np.minimum(need,lim('withdraw_mw',True))
    if not q['enabled'] or bankret<=0:depmax[:]=0;withdrawmax[:]=0
    matrix=np.asarray(q['matrix'],bool);rates=np.asarray(q['grid_rates']);plan=np.zeros((n,5));o=np.zeros((n,13));soc=opening;cache={};remaining=budget
    # Variables per block: charge, discharge, closing physical SOC, injection, bank deposit,
    # withdrawal from four source slots, four closing bank inventories.
    K=13
    for a,b in zip(starts[:-1],starts[1:]):
        m=b-a;t=np.arange(m);s=slot[a:b];g=gen[a:b];d=direct[a:b];v=need[a:b];u=surplus[a:b];size=K*m
        depcap=q['cap_pct']/100
        abscap=lim('cap_mwh');basis=q['cap_basis']
        key=(g.tobytes(),d.tobytes(),v.tobytes(),demand[a:b].tobytes(),s.tobytes(),float(soc),float(remaining))
        if key in cache:z=cache[key].copy()
        else:
            # SOC and four bank balances. SOC opening is carried; bank starts at zero.
            ir=[];ic=[];iv=[]
            def put(rows,cols,values):
                rows=np.asarray(rows);cols=np.asarray(cols);ir.append(rows.ravel());ic.append(cols.ravel());iv.append(np.broadcast_to(values,rows.shape).ravel())
            put(t,K*t+2,1);put(t,K*t,-ec);put(t,K*t+1,1/ed);put(t[1:],K*(t[1:]-1)+2,-1)
            j=np.tile(np.arange(4),m);ev=np.repeat(t,4);r=m+4*ev+j
            put(r,K*ev+9+j,1);put(r,K*ev+5+j,1);keep=ev>0;put(r[keep],K*(ev[keep]-1)+9+j[keep],-1);put(m+4*t+s,K*t+4,-bankret)
            eq=coo_matrix((np.concatenate(iv),(np.concatenate(ir),np.concatenate(ic))),shape=(5*m,size)).tocsr();rhs_eq=np.zeros(5*m);rhs_eq[0]=soc
            ir=[];ic=[];iv=[];rhs=[];row=0
            # Physical net generation / export, bank deposit, demand and OA delivery.
            put(t+row,K*t+3,1);put(t+row,K*t,1);put(t+row,K*t+1,-1);rhs.extend(g);row+=m
            put(t+row,K*t+4,1);put(t+row,K*t+3,-ret);put(t+row,K*t+1,ret);rhs.extend(-d);row+=m
            put(np.repeat(t+row,4),K*ev+5+j,1);put(t+row,K*t+1,ret);rhs.extend(v);row+=m
            if np.isfinite(lim('balance_cap_mwh')):
                put(np.repeat(t+row,4),K*ev+9+j,1);rhs.extend(np.full(m,lim('balance_cap_mwh')));row+=m
            if np.isfinite(abscap):put(np.full(m,row),K*t+4,1);rhs.append(abscap);row+=1
            put(np.full(m,row),K*t+4,1)
            if basis=='generation':put(np.full(m,row),K*t+3,-ret*depcap);rhs.append(0.)
            else:rhs.append(float(demand[a:b].sum()*depcap))
            row+=1
            if np.isfinite(remaining):put(np.full(m,row),K*t+1,1);rhs.append(max(remaining,0));row+=1
            ub=coo_matrix((np.concatenate(iv),(np.concatenate(ir),np.concatenate(ic))),shape=(row,size)).tocsr();rhs=np.asarray(rhs)
            bounds=np.full((size,2),np.inf);bounds[:,0]=0;bounds[K*t,1]=chmax[a:b];bounds[K*t+1,1]=dismax[a:b];bounds[K*t+2,1]=cap;bounds[K*t+3,1]=export;bounds[K*t+4,1]=depmax[a:b];bounds[K*ev+5+j,1]=np.where(matrix[:,s].T,withdrawmax[a:b,None],0).ravel()
            # Total (not just per-source) withdrawal MW limit.
            wr=coo_matrix((np.ones(4*m),(ev,K*ev+5+j)),shape=(m,size)).tocsr();ub=vstack([ub,wr],format='csr');rhs=np.r_[rhs,withdrawmax[a:b]]
            c=np.zeros(size);w=K*ev+5+j;net=rates[s]-q['ppa_tariff']-q['oa_charge']
            c[w]=-1;c[K*t+1]=-ret
            economic=np.zeros(size);economic[w]=-np.repeat(net,4);economic[K*t+1]=-net*ret+cycle_value;economic[K*t+4]=q['bank_charge'];economic[K*t]=1e-7;economic[K*t+4]+=1e-7
            def solve(obj,A=ub,B=rhs):
                ans=linprog(obj,A_ub=A,b_ub=B,A_eq=eq,b_eq=rhs_eq,bounds=bounds,method='highs',options={'time_limit':120.})
                if not ans.success:raise ValueError('Joint storage/banking solve failed; use storage-first comparison or a shorter settlement period. '+ans.message)
                return ans
            if q['banking_strategy']=='optimal_savings':ans=solve(economic)
            else:
                ans=solve(c);ans=solve(economic,vstack([ub,csr_matrix(c[None,:])],format='csr'),np.r_[rhs,ans.fun+1e-8])
            z=np.maximum(ans.x.reshape(m,K),0)
            if len(cache)<64:cache[key]=z.copy()
        charge=z[:,0];dis=z[:,1];closing=z[:,2];op=np.r_[soc,closing[:-1]];soc=float(closing[-1]);remaining=max(0.,remaining-float(dis.sum()))
        o[a:b,0]=g;o[a:b,1]=directbus[a:b]+dis;o[a:b,3]=g-directbus[a:b]-charge;o[a:b,4]=closing;o[a:b,5]=charge;o[a:b,6]=dis;o[a:b,7]=op;o[a:b,11]=charge*(1-ec)+dis*(1/ed-1)
        plan[a:b]=z[:,4:9]
    return o,plan
