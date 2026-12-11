"""Two renewable feeder groups connected to a common AC storage/export bus.
Each technology can occupy a separate PSS or share a PSS. Radial only.
"""
import math
import numpy as np

def validate_network(x):
    net=x.get('radial_network')
    if net is None:return x
    if not isinstance(net,dict) or set(net)!={'feeders','trunk_mw'}:raise ValueError('Network needs feeders and trunk_mw.')
    def num(v,lo,hi):
        v=float(v)
        if not math.isfinite(v) or not lo<=v<=hi:raise ValueError('Invalid network rating/loss.')
        return v
    trunk=num(net['trunk_mw'],0,100000)
    fs=net['feeders']
    if not isinstance(fs,list) or not 1<=len(fs)<=2:raise ValueError('Enter one or two radial feeders.')
    seen=set();out=[]
    for f in fs:
        if not isinstance(f,dict) or set(f)!={'name','technologies','mw','loss_pct','availability_pct'}:raise ValueError('Invalid feeder fields.')
        tech=f['technologies']
        if not isinstance(tech,list) or not tech or any(t not in ('solar','wind') for t in tech) or len(set(tech))!=len(tech) or seen.intersection(tech):raise ValueError('Assign each technology to only one feeder.')
        seen.update(tech);out.append(dict(name=str(f['name'])[:80],technologies=tech,mw=num(f['mw'],0,100000),loss_pct=num(f['loss_pct'],0,100),availability_pct=num(f['availability_pct'],0,100)))
    if any(x[k]>0 and t not in seen for t,k in [('solar','solar_mwp'),('wind','wind_mw')]):raise ValueError('Every installed technology must be assigned to a feeder.')
    if x['grid_limit_mode']!='explicit':raise ValueError('Radial network needs explicit common PSS and connectivity.')
    x['radial_network']={'feeders':out,'trunk_mw':trunk};return x

def apply(x,wn,sn,dt):
    net=x.get('radial_network');w=wn.copy();s=sn.copy()
    if not net:return w,s,np.zeros_like(w)
    for f in net['feeders']:
        a=w if 'wind' in f['technologies'] else np.zeros_like(w);b=s if 'solar' in f['technologies'] else np.zeros_like(s)
        total=a+b; factor=np.minimum(1.,np.divide(f['mw']*dt,total,out=np.ones_like(total),where=total>0))*f['availability_pct']/100*(1-f['loss_pct']/100)
        if 'wind' in f['technologies']:w=w*factor
        if 'solar' in f['technologies']:s=s*factor
    return w,s,wn+sn-w-s
