"""Explicit client data intake. No default or proprietary generation data."""
import csv, io, numpy as np
from datetime import datetime, timedelta
import calendar

def generation_required(text):
    if not isinstance(text,str) or not text.strip():
        raise ValueError('Upload your own solar / wind generation CSV before calculating. No generation profile is supplied.')
    return text

def column(spec,n,kind,dt,return_axis=False):
    if not isinstance(spec,dict):raise ValueError(f'Upload {kind} data.')
    text=generation_required(spec.get('csv')); cap=float(spec.get('capacity',0)); unit=spec.get('unit'); field=spec.get('column'); skip=int(spec.get('skip',0)); delimiter=spec.get('delimiter',',')
    if not np.isfinite(cap) or cap<=0:raise ValueError(f'{kind}: reference plant capacity must be positive.')
    if delimiter not in (',',';','\t') or skip<0 or skip>100:raise ValueError('Invalid delimiter or header row.')
    f=io.StringIO(text.lstrip('\ufeff')); [f.readline() for _ in range(skip)]; r=csv.DictReader(f,delimiter=delimiter)
    if not r.fieldnames or field not in r.fieldnames:raise ValueError(f'{kind}: column {field!r} not found; available: {r.fieldnames}.')
    timestamp=spec.get('timestamp_column','');fmt=spec.get('timestamp_format','');convention=spec.get('timestamp_convention','start')
    if timestamp and timestamp not in r.fieldnames:raise ValueError(f'{kind}: timestamp column {timestamp!r} not found.')
    if convention not in ('start','end'):raise ValueError('Timestamp convention must be start or end.')
    vals=[];axis=[];delta=timedelta(minutes=round(dt*60))
    for i,row in enumerate(r):
        if not any(v and str(v).strip() for v in row.values()):continue
        try:
            v=float(row[field]);
            if 'block' in r.fieldnames and float(row['block'])!=len(vals)+1:raise ValueError('block sequence')
        except (ValueError,TypeError,KeyError):raise ValueError(f'{kind}: invalid value or block order at data row {i+1}.')
        if timestamp:
            try:
                stamp=str(row[timestamp]).strip(); d=datetime.strptime(stamp,fmt) if fmt else datetime.fromisoformat(stamp.replace('Z','+00:00'))
                if convention=='end':d-=delta
                if axis and (d.utcoffset()!=axis[-1].utcoffset() or d-axis[-1]!=delta):raise ValueError('gap, duplicate, offset change or order')
                axis.append(d)
            except (ValueError,TypeError,KeyError,OverflowError) as exc:raise ValueError(f'{kind}: invalid or non-contiguous timestamp at data row {i+1}: {exc}.') from exc
        vals.append(v)
    a=np.array(vals,dtype=float)
    if len(a)!=n or not np.isfinite(a).all() or (a<0).any():raise ValueError(f'{kind}: expected {n} finite nonnegative chronological blocks, got {len(a)}. Remove summary, units and leap-day rows explicitly.')
    if axis and (calendar.isleap(axis[0].year) or axis[0].replace(tzinfo=None)!=datetime(axis[0].year,1,1) or axis[-1]+delta!=axis[0].replace(year=axis[0].year+1)):raise ValueError(f'{kind}: timestamps must cover one complete non-leap Jan–Dec year in a fixed local time basis.')
    if unit=='factor':pass
    elif unit in ('MW','kW','MWh','kWh'):
        a=a/(1000 if unit in ('kW','kWh') else 1)/cap/(dt if unit in ('MWh','kWh') else 1)
    elif unit=='m/s' and kind=='wind':
        curve=np.asarray(spec.get('power_curve'),dtype=float)
        if curve.ndim!=2 or curve.shape[1]!=2 or len(curve)<3 or not np.isfinite(curve).all() or (curve<0).any() or not (np.diff(curve[:,0])>0).all() or (curve[:,1]>1).any() or curve[0,1]!=0 or curve[-1,1]!=0:raise ValueError('Wind speed conversion requires a sorted turbine curve [hub-height m/s, per-unit power], including zero-output cut-in and cut-out endpoints.')
        a=np.interp(a,curve[:,0],curve[:,1],left=0,right=0)
    else:raise ValueError(f'{kind}: unsupported unit. Use MW, kW, MWh, kWh or factor; wind speed additionally requires a turbine power curve.')
    if (a>1+1e-7).any():raise ValueError(f'{kind}: normalized output exceeds nameplate; check capacity and units.')
    if not a.any():raise ValueError(f'{kind}: all output values are zero.')
    return (a,axis) if return_axis else a

def convert(payload):
    resolution=payload.get('resolution');
    if resolution not in (15,60):raise ValueError('Choose hourly or 15-minute resolution.')
    if payload.get('chronology_confirmed') is not True:raise ValueError('Confirm both inputs are chronological, same local time basis and represent the same calendar year, with no missing blocks.')
    n=8760*60//resolution;dt=resolution/60
    if not payload.get('solar') and not payload.get('wind'):raise ValueError('Upload at least one technology.')
    solar,sa=column(payload['solar'],n,'solar',dt,True) if payload.get('solar') else (np.zeros(n),[])
    wind,wa=column(payload['wind'],n,'wind',dt,True) if payload.get('wind') else (np.zeros(n),[])
    if sa and wa and (sa!=wa or sa[0].utcoffset()!=wa[0].utcoffset()):raise ValueError('Solar and wind timestamps do not match; align the source studies before importing.')
    timestamp_status='both aligned' if sa and wa else 'single timestamp series verified; other inputs rely on manual chronology' if sa or wa else 'manual chronology only'
    f=io.StringIO();w=csv.writer(f); axis=(sa or wa) if (not payload.get('solar') or sa) and (not payload.get('wind') or wa) else []
    w.writerow(['block','wind_per_mw','solar_per_mwp']+(['timestamp'] if axis else []));w.writerows([i+1,format(b,'.12g'),format(a,'.12g')]+([axis[i].isoformat()] if axis else []) for i,(a,b) in enumerate(zip(solar,wind)))
    return {'generation_csv':f.getvalue(),'blocks':n,'solar_cuf_pct':float(solar.mean()*100),'wind_cuf_pct':float(wind.mean()*100),'timestamp_status':timestamp_status}
