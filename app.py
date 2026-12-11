from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, JSONResponse
import logging, uuid
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from client_data import generation_required
from standalone import needs_prices,is_storage
from engine import profile_for
import csv, io, json, os
from engine import DEFAULTS, solve, validate
from capacity import recommend
import last_run
ROOT=Path(__file__).resolve().parent
app=FastAPI(title='RenewableEGrid — Independent Renewable Energy Modelling',version='3.0.1',docs_url=None if os.getenv('REG_HOSTED')=='1' else '/docs',redoc_url=None if os.getenv('REG_HOSTED')=='1' else '/redoc',openapi_url=None if os.getenv('REG_HOSTED')=='1' else '/openapi.json')
BUILD = '3.0.1-ero-hotfix.3'

@app.exception_handler(Exception)
async def unexpected_api_error(request: Request, exc: Exception):
    # Keep tracebacks on the local machine; never return client data or a stack trace to the browser.
    reference = uuid.uuid4().hex[:12]
    logging.getLogger('uvicorn.error').error('RenewableEGrid error %s at %s %s (%s)', reference, request.method, request.url.path, type(exc).__name__, exc_info=(type(exc), exc, exc.__traceback__))
    return JSONResponse(status_code=500, content={
        'detail': 'Calculation server error. Your assumptions have not been reset. See the local startup.log for the cause and quote reference '+reference+'.',
        'error_id': reference, 'build': BUILD}, headers={'Cache-Control':'no-store'})

app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/')
def index():return FileResponse(ROOT/'static/index.html',headers={'Cache-Control':'no-store'})
@app.get('/api/defaults')
def defaults():return {'inputs':{**DEFAULTS,'land_mode':'detailed','grid_limit_mode':'explicit','lender_merchant_recognition_pct':50.,'strict_funding_screen':True,'lender_deduct_unfunded_replacement':True,'insurance_basis':'replacement_cost'},'market':json.loads((ROOT/'market_library.json').read_text(encoding='utf-8-sig')),'initial_case':peak_case('FDRE-IX'),'dataset_origin':'client upload required'}
@app.get('/api/private-ero-case')
def private_ero_case():
    p=ROOT/'private_case'
    return {'inputs':json.loads((p/'inputs.json').read_text(encoding='utf-8-sig')),'generation_csv':(p/'generation_35040_filled.csv').read_text(encoding='utf-8-sig'),'price_csv':(p/'merchant_curve_8_50.csv').read_text(encoding='utf-8-sig')}
@app.post('/api/effective')
def effective(payload:dict):
    try:return validate(payload.get('inputs',{}))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))
@app.post('/api/run')
def run(payload:dict, request:Request):
    try:
        result=solve(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'),payload.get('optimise',False))
        if (payload.get('save_last_run') or getattr(request.state,'login_id',None)) and last_run.enabled():
            try: result['last_run_saved']=last_run.save(payload,result,getattr(request.state,"login_id",None))
            except (OSError,ValueError,TypeError,KeyError) as e: result['last_run_warning']='Results calculated but could not be saved: '+str(e)
        return result
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))
@app.post('/api/capacity')
def capacity(payload:dict):
    try:return recommend(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'),payload.get('settings'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))
@app.get('/api/template/{kind}')
def template(kind:str,resolution:int=15,start:int=2029):
    if resolution not in (15,60) or not 1900<=start<=2200:raise HTTPException(400,'Invalid template parameters')
    n=35040 if resolution==15 else 8760
    if kind=='generation':return Response('block,wind_per_mw,solar_per_mwp\n'+'\n'.join(f'{i+1},,' for i in range(n)),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename=generation_{n}_blank.csv'})
    if kind=='annual':return Response('year,nominal_inr_per_kwh\n'+'\n'.join(f'{start+i},{DEFAULTS["annual_prices"][i]}' for i in range(25)),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=annual_price_template.csv'})
    if kind=='price':
        buf=io.StringIO();w=csv.writer(buf);w.writerow(['block']+[start+i for i in range(25)])
        for i in range(n):w.writerow([i+1]+DEFAULTS['annual_prices'])
        return Response(buf.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=nominal_price_template.csv'})
    raise HTTPException(404,'Unknown template')

from tender_import import intake, peak_case
@app.get('/api/preset/{kind}')
def preset(kind:str):
    try:return validate(peak_case(kind))
    except ValueError as e:raise HTTPException(400,str(e))
@app.post('/api/tender-intake')
def tender_intake(payload:dict):
    try:return intake(payload.get('documents'))
    except (ValueError,TypeError,KeyError) as e:raise HTTPException(400,str(e))
@app.post('/api/cxo')
def cxo(payload:dict):
    from cxo_report import make_report
    try:
        result=payload['result']; data=make_report(result)
        return Response(data,media_type='application/vnd.openxmlformats-officedocument.presentationml.presentation',headers={'Content-Disposition':'attachment; filename=RenewableEGrid_CXO.pptx'})
    except (ValueError,TypeError,KeyError) as e:raise HTTPException(400,str(e))

@app.post('/api/reverse-solver')
def reverse_solver(payload:dict):
    from reverse_solver import reverse
    try:return reverse(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'),payload.get('settings'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post('/api/cost-register')
def cost_register(payload:dict):
    from cost_register import breakdown, totals
    try:
        x=validate(payload.get('inputs',{})); rows=breakdown(x)
        return {'rows':rows,'groups':totals(x),'net_cr':sum(r['net_cr'] for r in rows),'gst_cr':sum(r['gst_cr'] for r in rows),'gross_cr':sum(r['gross_cr'] for r in rows)}
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.get('/healthz')
def health():return {'status':'ok','version':'3.0.1', 'build':BUILD,'desktop_instance':os.getenv('REG_DESKTOP_INSTANCE','')}

@app.post('/api/stress')
def stress(payload:dict):
    from stress import run_stress
    try:return run_stress(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'),payload.get('settings'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

from deployment import configure
configure(app)

@app.post('/api/dispatch-lab')
def dispatch_lab(payload:dict):
    from dispatch_lp import compare
    try:return compare(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post("/api/land")
def land_preview(payload:dict):
    from land import schedule
    try:return schedule(validate(payload.get("inputs",{})))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post('/api/battery-plan')
def battery_plan(payload:dict):
    from battery import schedule
    try:return {'annual':schedule(validate(payload.get('inputs',{})))}
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post('/api/battery-optimize')
def battery_optimize(payload:dict):
    from battery_search import optimise
    try:return optimise(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'),payload.get('settings'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.get('/api/battery-benchmark')
def battery_benchmark():
    raise HTTPException(404,'Client edition does not distribute private benchmark inputs or results.')

@app.get('/api/last-run')
def restore_last_run(request:Request, summary:bool=False,vertical:str="utility"):
    if not last_run.enabled():raise HTTPException(404,'Local edition only.')
    try: saved=last_run.load(getattr(request.state,"login_id",None),vertical)
    except (OSError,ValueError,TypeError,EOFError):raise HTTPException(400,'Saved run could not be read. Calculate again or restore a backup.')
    if saved is None:return {'available':False}
    return {'available':True,'meta':saved['meta']} if summary else {'available':True,**saved}

if os.getenv("REG_LOCAL_AUTH")=="1" and os.getenv("REG_HOSTED")!="1":
    from local_auth import LocalGate
    app.add_middleware(LocalGate)

@app.post('/api/ai-tender')
def ai_tender(payload:dict):
    from ai_tender import analyze
    try:return analyze(payload.get('documents'),payload.get('api_key'))
    except (ValueError,TypeError,KeyError) as e:raise HTTPException(400,str(e))
    except RuntimeError as e:raise HTTPException(502,str(e))

# Enabled in the distributed app. Explicit offline switch only for developer tests.
if os.getenv('REG_ONLINE_REQUIRED','1')=='1':
    from online_gate import OnlineGate
    app.add_middleware(OnlineGate)
else:
    @app.get('/api/online-status')
    def offline_test_status():return {'online':True,'test_mode':True}

@app.post('/api/generation-compare')
def generation_compare(payload:dict):
    from generation import compare_resolutions
    try:return compare_resolutions(payload.get('inputs',{}),payload.get('generation_csv'),payload.get('price_csv'))
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post('/api/generation-audit')
def generation_audit(payload:dict):
    from engine import energy, load_profile, market_prices, COLUMNS, AUDIT_COLUMNS
    try:
        x=validate(payload.get('inputs',{})); year=payload.get('year',1)
        if isinstance(year,bool) or not isinstance(year,int) or not 1<=year<=x['years']:raise ValueError('Audit year must be an integer within project life.')
        n=8760*60//x['resolution']; p=profile_for(x,payload.get('generation_csv'),n)
        prices=market_prices(x,payload.get('price_csv')) if needs_prices(x) else None
        _,_,rows=energy(x,p,prices,details=True,detail_year=year)
        buf=io.StringIO(); w=csv.writer(buf); w.writerow(['operating_year','block','day_of_year','hour_of_day','minute']+COLUMNS+['green_purchase_mwh','merchant_sale_mwh','total_ppa_delivery_mwh','market_price_inr_per_kwh','battery_merchant_discharge_mwh']+AUDIT_COLUMNS)
        for i,row in enumerate(rows):
            minutes=i*x['resolution']; w.writerow([year,i+1,minutes//1440+1,(minutes%1440)//60,minutes%60]+row)
        return Response(buf.getvalue(),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename=generation_audit_year_{year}_{x["resolution"]}min.csv'})
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post("/api/client-generation")
def client_generation(payload:dict):
    from client_data import convert
    try:return convert(payload)
    except (ValueError,TypeError,KeyError,OverflowError) as e:raise HTTPException(400,str(e))

@app.post('/api/advanced-workbench')
def advanced_workbench(payload:dict):
    from advanced import probability,lifecycle,monthly_bridge
    try:
        mode=payload.get('mode');raw=payload.get('inputs',{});g=payload.get('generation_csv');p=payload.get('price_csv');settings=payload.get('settings',{})
        if mode=='risk':return probability(raw,g,p,settings)
        if mode=='lifecycle':return lifecycle(raw,g,p,settings)
        if mode=='monthly':
            result=solve(raw,g,p);return monthly_bridge(result,result['effective_inputs'])
        raise ValueError('Unknown workbench mode.')
    except (ValueError,TypeError,KeyError,ArithmeticError) as e:raise HTTPException(400,str(e))

@app.post('/api/ci-banking')
def ci_banking(payload:dict,request:Request):
    from ci_banking import run
    from ci_portfolio import optimise,multi,captive_test
    try:
        mode=payload.get('mode','calculate')
        if mode=='optimise':return optimise(payload)
        if mode=='multiple':return multi(payload)
        if mode=='captive':return captive_test(payload['consumers'],payload['ownership_target_pct'],payload['consumption_target_pct'],payload['eligible_generation_mwh'])
        if mode!='calculate':raise ValueError('Invalid C&I mode.')
        result=run(payload)
        return save_vertical(payload,result,request,"ci")
    except (ValueError,TypeError,KeyError,OverflowError,IndexError) as e:raise HTTPException(400,str(e))

@app.post('/api/corporate-finance')
def corporate_finance(payload:dict):
    from corporate import run
    try:return run(payload)
    except (ValueError,TypeError,KeyError,ArithmeticError,IndexError) as e:raise HTTPException(400,str(e))

@app.get('/api/corporate-benchmark')
def corporate_benchmark():
    return FileResponse(ROOT/'validation'/'Corporate_Finance_Benchmark.xlsx',filename='Corporate_Finance_Benchmark.xlsx')

@app.post('/api/environmental-markets')
def environmental_markets(payload:dict,request:Request):
    from environmental import workbench
    try:
        result=workbench(payload)
        return save_vertical(payload,result,request,"vppa") if payload.get("mode","calculate")=="calculate" else result
    except (ValueError,TypeError,KeyError,ArithmeticError,IndexError) as e:raise HTTPException(400,str(e))


def save_vertical(payload,result,request,vertical):
    if last_run.enabled() and (payload.get('save_last_run') or getattr(request.state,'login_id',None)):
        try:result['last_run_saved']=last_run.save(payload,result,getattr(request.state,'login_id',None),vertical)
        except (OSError,ValueError,TypeError,KeyError) as e:result['last_run_warning']='Calculated but save failed: '+str(e)
    return result
