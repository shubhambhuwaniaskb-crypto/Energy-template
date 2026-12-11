"""Common AC grid boundary. Explicit mode distinguishes zero capacity from missing legacy limits."""
def limits(x):
    return (float(x.get('pss_mw',0)),float(x.get('connectivity_mw',0)),float(x['tender_rules'].get('export_mw',0)))

def effective_limit(x):
    p,c,t=limits(x)
    if x.get('grid_limit_mode')=='explicit':
        cap=min(p,c,t) if t>0 else min(p,c)
        return min(cap,x['radial_network']['trunk_mw']) if x.get('radial_network') else cap
    return min((v for v in (p,c,t) if v>0),default=0.)

def export_limited(t):
    return t['export_mw']>0 or t.get('_explicit_export_limit',False)

def with_effective_export(x):
    return {**x,'tender_rules':{**x['tender_rules'],'export_mw':effective_limit(x),'_explicit_export_limit':x.get('grid_limit_mode')=='explicit'}}
