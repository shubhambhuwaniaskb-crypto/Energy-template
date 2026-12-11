"""Local PDF intake. Explicitly mapped tender families; unknown texts never auto-approve."""
import base64, io, re, hashlib
from copy import deepcopy
from pypdf import PdfReader
from tender import DEFAULT_TENDER
SOURCES={'FDRE-IX':'https://www.seci.co.in/tender-details/Ymd_','FDRE-X':'https://www.seci.co.in/tender-details/Ymp-'}
REFS={'FDRE-IX':'0006/26-27','FDRE-X':'0012/26-27'}

def peak_case(kind='FDRE-IX'):
    if kind not in SOURCES:raise ValueError('Unknown tender preset')
    bid=100; hs=[18,19,20,21]
    t={**deepcopy(DEFAULT_TENDER),'name':'SECI '+kind,'source':SOURCES[kind], 'enabled':True,'confirmed':False,'contract_id':kind,'bid_min':50,'bid_max':750 if kind=='FDRE-IX' else 600,'storage_required':True,'daily_hours':4,'green_cap_pct':5,'green_purchase_pct':5,'export_mw':bid,'merchant_daily_guard':True,'peak_hours':hs,'rules':[dict(name='Monthly peak delivery (RfS 8.2)',period='monthly',scope='peak',basis='scope_capacity',threshold_pct=90,multiplier=1.5,hard=True)]}
    return dict(cost_mode='detailed',project='SECI '+kind+' | Screening case',bid_mw=bid,solar_mwp=320,wind_mw=0,bess_mwh=650,bess_hours=4,years=25,tariff=6.,dispatch_mode='scheduled',annual_cuf=0,annual_min=[100.]*25,annual_max=[100.]*25,min_profile=[100. if h in hs else 0. for h in range(24)],max_profile=[100. if h in hs else 0. for h in range(24)],annual_profile_mode='fixed_hourly',penalty_mode='block',merchant_enabled=True,price_mode='annual',construction_months=18,debt_pct=80.,tender_rules=t)

def intake(documents):
    if not isinstance(documents,list) or not 1<=len(documents)<=8:raise ValueError('Upload 1–8 searchable PDF files.')
    files=[]; hits=[]; ids=set(); total=0; amendments=set(); primary=set()
    patterns={'Peak supply':r'\b(?:4|four)\s+hours\b.{0,220}(?:peak|buying entity)|peak.{0,160}\b4\s+hours','Shortfall tolerance':r'(?:shortfall.{0,170}10\s*%|10\s*%.{0,100}shortfall)','Penalty rate':r'1\.5\s*[x×]\s*PPA\s+tariff','External RE procurement':r'(?:up to\s+5\s*%\s+renewable energy|5\s*%.{0,100}renewable energy)','PPA tenure':r'(?:period of|term of)\s+25\s+years','Commissioning':r'(?:18\s*\(eighteen\)\s*months|18\s+months)','Bid security':r'earnest money deposit\s*=|performance bank guarantee\s*=','Connectivity':r'additional connectivity.{0,180}contracted capacity','Mandatory storage':r'ESS shall mandatorily constitute part'}
    for d in documents:
        name=str(d.get('name','document.pdf'))[:160]
        try: raw=base64.b64decode(d['base64'],validate=True)
        except Exception:raise ValueError('Invalid PDF upload.')
        total+=len(raw)
        if total>30*1024*1024:raise ValueError('Total PDF size exceeds 30 MB.')
        if not raw.startswith(b'%PDF-'):raise ValueError('Only PDF documents are accepted.')
        try:r=PdfReader(io.BytesIO(raw)); count=len(r.pages)
        except Exception as e:raise ValueError('Cannot open PDF: '+str(e)[:120])
        if r.is_encrypted or count>350:raise ValueError('Encrypted PDFs or more than 350 pages per file are not supported.')
        pages=[]
        for p in r.pages:
            pages.append(re.sub(r'\s+',' ',p.extract_text() or '').strip())
        header=' '.join(pages[:3]); match=[k for k,v in REFS.items() if v in header and re.search(r'FDRE\s*[-–]\s*'+k.split('-')[1]+r'\b',header,re.I)]
        ids.update(match)
        is_amend=bool(re.search(r'amendment\s*[-–]?\s*0?1\b',pages[0],re.I));
        if match:
            (amendments if is_amend else primary).update(match)
        files.append(dict(name=name,pages=count,text_pages=sum(len(p)>50 for p in pages),sha256=hashlib.sha256(raw).hexdigest(),kind='Amendment 01' if is_amend else 'Tender / supporting document',matched=match))
        for label,pattern in patterns.items():
            for i,p in enumerate(pages):
                m=re.search(pattern,p,re.I)
                if m:
                    hits.append(dict(field=label,file=name,page=i+1,excerpt=p[max(0,m.start()-45):m.end()+65][:350]));break
    kind=next(iter(ids)) if len(ids)==1 else None
    ready=bool(kind and kind in primary and all(f['text_pages']>0 and f['matched']==[kind] for f in files))
    warnings=['Screening only: verify the final RfS, PPA, PSA, all amendments and buyer schedule.','Generation, market prices, site costs and finance are client assumptions, not extracted from the tender.','PDF text extraction is rule-based; scanned pages, table interpretation and novel amendments require review.']
    if kind=='FDRE-IX' and kind not in amendments:warnings.append('July 2026 Amendment 01 is applied from the built-in reviewed preset; verify against uploaded final documents.')
    if kind=='FDRE-X' and kind not in amendments:warnings.append('Upload Amendment 01 and confirm PPA scheduling provisions.')
    if not ready:warnings.append('Unrecognised, mixed, amendment-only or unreadable file set. No automatic scenario is applied.')
    return dict(recognized=kind,ready=ready,files=files,evidence=hits,warnings=warnings,inputs=peak_case(kind) if ready else None)
