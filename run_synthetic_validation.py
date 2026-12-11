import sys,time,json,numpy as np
from pathlib import Path
root=Path(__file__).resolve().parent;sys.path.insert(0,str(root));sys.path.insert(0,str(root/'tests'))
from test_v18_client_engineering import ClientEngineering
from engine import validate, energy, financial
from reconciliation import reconcile
h=ClientEngineering(); records=[]
for res,years,policy in [(60,1,'autonomous_lp'),(15,1,'autonomous_lp'),(60,25,'economic_fast'),(15,25,'economic_fast'),(60,25,'autonomous_lp'),(15,25,'autonomous_lp')]:
 x=h.inputs(res,dispatch_policy=policy,battery_merchant_enabled=True);x.update(years=years,debt_years=min(17,years),pss_mw=50,connectivity_mw=50,penalty_mode='block',price_mode='upload',cycle_value=.1)
 x=validate(x);n=8760*60//res;hour=np.arange(n)*res/60%24;p=np.tile(np.where((hour>=18)&(hour<23),7.,2.)[:,None],(1,years));t=time.perf_counter();en,_,_=energy(x,h.sample(res),p,details=False);f=financial(x,en);a=reconcile(x,en,f);r=dict(resolution=res,years=years,requested_policy=policy,used_policies=sorted(set(e['dispatch_policy_used'] for e in en)),blocks=sum(e['dispatch_blocks_checked'] for e in en),max_energy_error=max(e['max_block_energy_error_mwh'] for e in en),max_export_mw=max(e['max_export_mw'] for e in en),audit_checks=a['checks'],max_financial_balance_error=f['summary']['balance_sheet_max_error'],seconds=time.perf_counter()-t);records.append(r);print(json.dumps(r),flush=True)
Path('synthetic_validation_rerun.json').write_text(json.dumps(records,indent=2))
