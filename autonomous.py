"""Sparse chronological annual LP. AC MWh, usable DC SOC. Contract-first
lexicographic solve; economic second stage. Lazy exact binary direction / procurement constraints. Merchant guard remains
conservative; this is not a claim of global lifecycle optimality."""
import numpy as np
from grid_limits import export_limited
from scipy.optimize import linprog, milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix, vstack, csr_matrix, hstack
from tender import assess, penalty


def optimise(x,gen,low,high,required,cap,cm,dm,ec,ed,dt,opening,price,month,peak,y,terminal,discharge_budget=np.inf,annual_requirement=None):
    n=len(gen); i=np.arange(n); steps=round(1/dt); t=x['tender_rules']; active=t['enabled']; tariff=x['tariff']*(1+x['ppa_escalation']/100)**y
    price=np.broadcast_to(price,(n,)); net=price-x['merchant_charge']; buy=np.broadcast_to(price if t['green_price_source']=='market' else t['green_price']*(1+t['green_escalation']/100)**y,(n,))+t['green_purchase_adder']
    export=np.full(n,t['export_mw']*dt) if export_limited(t) else gen+high+dm*dt
    # direct PPA, charge, battery PPA, renewable sale, battery sale, curtail, SOC, purchase
    d,c,b,s,m,k,q,p=np.arange(8)*n; N=8*n
    eqr=[];eqc=[];eqv=[]; ur=[];uc=[];uv=[]; rhs=[]; hard=[]; cost=[]; upper=[]; groups={}
    def add(R,C,V,r,col,val):
        r,col=np.broadcast_arrays(r,col); R.extend(r.ravel()); C.extend(col.ravel()); V.extend(np.broadcast_to(val,r.shape).ravel())
    def E(r,col,val):add(eqr,eqc,eqv,r,col,val)
    def U(r,col,val):add(ur,uc,uv,r,col,val)
    def rows(v):
        a=np.atleast_1d(v); start=len(rhs); rhs.extend(a.tolist()); return np.arange(start,start+len(a))
    def slack(count,hard_rule,rate,group=''):
        nonlocal N
        ix=np.arange(N,N+count);N+=count;upper.extend([np.inf]*count); hard.extend(ix.tolist() if hard_rule else []);cost.extend((int(j),float(rate) if not group else 0.) for j in ix)
        if group:groups.setdefault(group,[]).append((ix,rate))
        return ix
    for j in (d,c,s,k):E(i,j+i,1.)
    E(n+i,q+i,1.);E(n+i,c+i,-ec);E(n+i,b+i,1/ed);E(n+i,m+i,1/ed);E(n+i[1:],q+i[:-1],-1.);E(2*n,q+n-1,1.)
    r=rows(high)
    for j in (d,b):U(r,j+i,1.)
    # Total delivery cannot exceed the physical PPA ceiling. Purchases can fill
    # the scheduled minimum in flexible bands; the exact disjunction is added
    # lazily if the relaxed solution buys beyond the renewable deficit.
    r=rows(high)
    for j in (d,b,p):U(r,j+i,1.)
    r=rows(export)
    for j in (d,b,s,m,p):U(r,j+i,1.)
    r=rows(np.full(n,dm*dt));U(r,b+i,1.);U(r,m+i,1.)
    r=rows(min(discharge_budget,dm*dt*n));U(r[0],b+i,1.);U(r[0],m+i,1.)
    r=rows(required.sum()*t['green_purchase_pct']/100 if active else 0.);U(r[0],p+i,1.)
    def rule(mask,group,basis,threshold,rate,is_hard,penalty_group=''):
        req=np.bincount(group,weights=basis)*threshold/100; valid=np.flatnonzero(req>1e-10)
        if not len(valid):return
        mapping=np.full(len(req),-1,dtype=int);mapping[valid]=np.arange(len(valid)); ids=i[mask & (mapping[group]>=0)]
        r=rows(-req[valid]); z=slack(len(valid),is_hard,rate,penalty_group)
        for j in (d,b,p):U(r[mapping[group[ids]]],j+ids,-1.)
        U(r,z,-1.)
    allmask=np.ones(n,dtype=bool); zeros=np.zeros(n,dtype=int)
    if active:
        for rr in t['rules']:
            mask=allmask if rr['scope']=='all' else peak if rr['scope']=='peak' else ~peak
            group={'block':i,'hourly':i//steps,'daily':i//(24*steps),'monthly':month,'annual':zeros}[rr['period']]
            basis=np.where(mask,required if rr['basis']=='demand' else x['bid_mw']*dt,0.)
            if rr['basis']=='annual_capacity':basis=np.full(n,x['bid_mw']*dt)
            rule(mask,group,basis,rr['threshold_pct'],tariff*rr['multiplier']+rr['fixed_rate'],rr['hard'],rr['group'])
    else:
        rate=tariff*x['penalty']+x['dsm_charge']; pm=x['penalty_mode']
        if pm in ('block','hourly'):
            rule(allmask,i if pm=='block' else i//steps,required,100,rate,True,'generic_max')
            # Mirrors engine annual target in addition to period target.
            annual=max(required.sum() if x['dispatch_mode']=='scheduled' else 0.,x['bid_mw']*8760*x['annual_cuf']/100,high.sum()*x['annual_min'][y]/100 if x['dispatch_mode']=='scheduled' and x['annual_profile_mode']=='fixed_hourly' else 0.)
            if annual_requirement is not None:annual=annual_requirement
            rule(allmask,zeros,np.full(n,annual/n),100,rate,True,'generic_max')
        elif pm=='monthly':
            mo=np.repeat(np.arange(12),np.array([31,28,31,30,31,30,31,31,30,31,30,31])*24*steps)
            rule(allmask,mo,x['bid_mw']*dt*np.asarray(x['monthly_cuf'])[mo]/100,100,rate,True)
        else:rule(allmask,zeros,np.full(n,x['bid_mw']*dt*x['annual_cuf']/100),100,rate,True)
    # Penalty groups are max of individual rule charges, exactly as tender.penalty.
    for g,terms in groups.items():
        z=slack(1,False,1.)[0]
        for ix,rate in terms:
            r=rows(0.)[0];U(r,ix,rate);U(r,z,-1.)
    Aeq=coo_matrix((eqv,(eqr,eqc)),shape=(2*n+1,N)).tocsr(); beq=np.r_[gen,np.r_[opening,np.zeros(n-1)],terminal]
    Aub=coo_matrix((uv,(ur,uc)),shape=(len(rhs),N)).tocsr(); bub=np.asarray(rhs)
    guard=active and t['merchant_daily_guard']; allowed=(net>0)&bool(x['merchant_enabled']); allowed=allowed & ~peak if guard else allowed
    purch=np.minimum(high,required) if active else np.zeros(n)
    if t['green_purchase_mw']>0:purch=np.minimum(purch,t['green_purchase_mw']*dt)
    bounds=np.column_stack([np.zeros(N),np.r_[gen,np.full(n,cm*dt),np.minimum(high,dm*dt),np.where(allowed,gen,0.),np.where(allowed & bool(x['battery_merchant_enabled']),dm*dt,0.),gen,np.full(n,cap),purch,upper]])
    obj=np.zeros(N); fee=x['psm_charge']+x['transmission_charge']; cv=x['cycle_value'];obj[d:d+n]=-tariff+fee;obj[c:c+n]=cv;obj[b:b+n]=-tariff+fee+cv;obj[s:s+n]=-net;obj[m:m+n]=-net+cv;obj[p:p+n]=buy-tariff+fee
    for j,v in cost:obj[j]=v
    lex=np.zeros(N);lex[hard]=1.
    direction=set(); procurement=set()
    def run(objective,A,B):
        # The relaxed LP is exact when its solution respects the disjunctions.
        # Otherwise add binary variables only for the blocks that need them.
        modes=[('direction',j) for j in sorted(direction)]+[('purchase',j) for j in sorted(procurement)]
        if not modes:
            sol=linprog(objective,A_ub=A,b_ub=B,A_eq=Aeq,b_eq=beq,bounds=bounds,method='highs',options={'time_limit':60.})
        else:
            M=len(modes); rr=[];cc=[];vv=[];ub=[]
            def row(entries,rhs):
                rr.extend([len(ub)]*len(entries));cc.extend(k for k,v in entries);vv.extend(v for k,v in entries);ub.append(rhs)
            for a,(kind,j) in enumerate(modes):
                z=N+a
                if kind=='direction':
                    row([(c+j,1),(z,-cm*dt)],0.)
                    row([(b+j,1),(m+j,1),(z,dm*dt)],dm*dt)
                else:
                    row([(p+j,1),(z,-purch[j])],0.)
                    # z=1 permits purchases only while total delivery <= required.
                    extra=max(0.,high[j]-required[j]);row([(d+j,1),(b+j,1),(p+j,1),(z,extra)],high[j])
            extra=coo_matrix((vv,(rr,cc)),shape=(len(ub),N+M)).tocsr()
            constraints=[LinearConstraint(hstack([Aeq,csr_matrix((Aeq.shape[0],M))],format='csr'),beq,beq),LinearConstraint(vstack([hstack([A,csr_matrix((A.shape[0],M))],format='csr'),extra],format='csr'),-np.inf,np.r_[B,ub])]
            sol=milp(np.r_[objective,np.zeros(M)],integrality=np.r_[np.zeros(N,dtype=int),np.ones(M,dtype=int)],bounds=Bounds(np.r_[bounds[:,0],np.zeros(M)],np.r_[bounds[:,1],np.ones(M)]),constraints=constraints,options={'time_limit':60.,'mip_rel_gap':1e-8})
        if not sol.success:raise ValueError('Autonomous LP/MILP: '+sol.message)
        return sol
    for iteration in range(8):
        # First minimize hard rule deficits, then optimize commercial value at that floor.
        if hard:
            first=run(lex,Aub,bub); A=vstack([Aub,csr_matrix(lex.reshape(1,-1))],format='csr'); B=np.r_[bub,first.fun+1e-8]
        else:A,B=Aub,bub
        res=run(obj,A,B); direct,charge,bppa,rsale,bsale,curtail,soc,purchase=res.x[:8*n].reshape(8,n); discharge=bppa+bsale; sale=rsale+bsale
        simultaneous=(charge>1e-7)&(discharge>1e-7)
        overpurchase=purchase-np.maximum(0.,required-direct-bppa)>1e-7
        direction.update(np.flatnonzero(simultaneous).tolist());procurement.update(np.flatnonzero(overpurchase).tolist())
        forbidden=np.zeros(n,dtype=bool)
        if guard:
            deficit=np.maximum(required-direct-bppa-purchase,0.)
            for ids in (i//(24*steps),(i+12*steps)//(24*steps)):forbidden|=(np.bincount(ids,weights=deficit)>1e-6)[ids]
            if np.any(sale[forbidden]>1e-7):bounds[s+i[forbidden],1]=0.;bounds[m+i[forbidden],1]=0.
            else:forbidden[:]=False
        if not simultaneous.any() and not overpurchase.any() and not forbidden.any():break
    else:raise ValueError('Autonomous LP/MILP direction, procurement or merchant restrictions did not converge.')
    loss=charge*(1-ec)+discharge*(1/ed-1)
    out=np.column_stack([gen,direct+bppa,np.maximum(0,low-direct-bppa),sale+curtail,soc,charge,discharge,np.r_[opening,soc[:-1]],direct,low,high,loss,np.full(n,cap)])
    return out,bsale,purchase,sale,'autonomous annual LP'
