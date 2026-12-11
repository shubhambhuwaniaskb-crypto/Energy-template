"""Non-anticipating renewable dispatch, prior-day persistence forecast only.
Current block resource and price observed. Known future PPA schedule.
No ex-post choice of dispatch policy. Not stochastic optimal control.
"""
import numpy as np
from numba import njit
@njit(cache=True)
def dispatch(gen,low,high,price,export,capacity,cm,dm,ec,ed,dt,opening,cycle,merchant,merchant_battery,budget):
    n=len(gen);day=int(round(24/dt));out=np.zeros((n,13));mds=np.zeros(n);soc=opening
    for start in range(0,n,day):
        end=min(n,start+day);previous=max(0,start-day); horizon=min(n,end+day); reserve=np.zeros(horizon-start+1)
        qlo=0.;qhi=0.
        if start>0:
            hist=price[previous:start];qlo=np.quantile(hist,.25);qhi=np.quantile(hist,.8)
        for j in range(horizon-1,start-1,-1):
            forecast=gen[previous+(j-start)%day] if start>0 else 0.
            need=min(max(0.,high[j]-forecast),dm*dt)/ed
            recharge=min(max(0.,forecast-high[j]),cm*dt)*ec
            reserve[j-start]=min(capacity,max(0.,reserve[j-start+1]+need-recharge))
        for i in range(start,end):
            g=gen[i];op=soc;direct=min(g,high[i]);surplus=g-direct;dis=min(max(0.,high[i]-direct),dm*dt,soc*ed,max(0.,budget));soc-=dis/ed;budget-=dis
            c=0.;md=0.;target=reserve[i-start+1]
            if dis<1e-10 and surplus>0:
                want=max(0.,target-soc)/ec
                if not merchant:want=surplus
                elif start>0 and (price[i]<=qlo and qhi*ec*ed>max(0.,price[i])+cycle*(1+ec*ed)):want=surplus
                want=max(want,max(0.,surplus-max(0.,export[i]-direct)))
                c=min(surplus,cm*dt,max(0.,capacity-soc)/ec,want);soc+=c*ec
            if start>0 and merchant and merchant_battery and c<1e-10 and dis<1e-10 and price[i]>=qhi and price[i]>cycle:
                md=min(max(0.,export[i]-direct-surplus),dm*dt,max(0.,soc-target)*ed,max(0.,budget));soc-=md/ed;budget-=md
            d=direct+dis;ex=surplus-c+md;loss=c*(1-ec)+(dis+md)*(1/ed-1);soc=max(0.,min(capacity,soc));mds[i]=md
            out[i,0]=g;out[i,1]=d;out[i,2]=max(0.,low[i]-d);out[i,3]=ex;out[i,4]=soc;out[i,5]=c;out[i,6]=dis+md;out[i,7]=op;out[i,8]=direct;out[i,9]=low[i];out[i,10]=high[i];out[i,11]=loss;out[i,12]=capacity
    return out,mds
