"""Private, single-tenant pilot gate. Not a multi-tenant licensing system."""
import os, base64, secrets, asyncio
from starlette.responses import PlainTextResponse, JSONResponse

class PilotGate:
    def __init__(self, app, username=None, password=None, limit=32*1024*1024):
        self.app=app; self.username=username; self.password=password; self.limit=limit; self.active_jobs=0
        if username is not None and (not username or not password or password=='REPLACE_WITH_A_UNIQUE_RANDOM_PASSWORD' or len(password)<16 or ':' in username):
            raise RuntimeError('Private hosting requires REG_CLIENT_USER and a password of at least 16 characters.')
    async def __call__(self, scope, receive, send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        headers=dict(scope.get('headers',[])); method=scope['method']; path=scope['path']
        async def reject(code,msg,extra=None):
            response=JSONResponse({'detail':msg},status_code=code,headers=extra) if path.startswith('/api/') else PlainTextResponse(msg,status_code=code,headers=extra)
            await response(scope,receive,send)
        if self.username is not None and path!='/healthz':
            try:
                h=headers.get(b'authorization',b'').decode('ascii'); scheme,token=h.split(' ',1)
                supplied=base64.b64decode(token,validate=True); expected=f'{self.username}:{self.password}'.encode('utf-8')
                ok=scheme.lower()=='basic' and secrets.compare_digest(supplied,expected)
            except (ValueError,UnicodeError):ok=False
            if not ok:return await reject(401,'Authentication required.',{'WWW-Authenticate':'Basic realm="RenewableEGrid", charset="UTF-8"','Cache-Control':'no-store'})
            # Require same-origin browser requests for mutations. Non-browser API clients may omit Origin.
            if method not in ('GET','HEAD','OPTIONS') and b'origin' in headers:
                allowed=os.getenv('REG_WEB_ORIGIN','').encode()
                if not allowed or headers[b'origin']!=allowed:return await reject(403,'Cross-origin request blocked.')
        if method in ('POST','PUT','PATCH'):
            try:length=int(headers.get(b'content-length',b'0'))
            except ValueError:return await reject(400,'Invalid Content-Length.')
            if length<0 or length>self.limit:return await reject(413,'Request exceeds 32 MiB limit.')
            # Bound chunked requests as well; replay once for FastAPI.
            data=bytearray()
            while True:
                event=await receive()
                if event['type']=='http.disconnect':return
                data.extend(event.get('body',b''))
                if len(data)>self.limit:return await reject(413,'Request exceeds 32 MiB limit.')
                if not event.get('more_body',False):break
            body=bytes(data); consumed=False
            async def replay():
                nonlocal consumed
                if consumed:return await receive()
                consumed=True;return {'type':'http.request','body':body,'more_body':False}
        else:replay=receive
        async def secure_send(event):
            if event['type']=='http.response.start':
                event['headers']=list(event.get('headers',[]))+[(b'cache-control',b'no-store'),(b'x-content-type-options',b'nosniff'),(b'x-frame-options',b'DENY'),(b'referrer-policy',b'no-referrer')]
            await send(event)
        heavy=path in ('/api/run','/api/capacity','/api/reverse-solver','/api/stress','/api/tender-intake','/api/cxo','/api/dispatch-lab','/api/battery-optimize','/api/generation-compare','/api/generation-audit','/api/ai-tender','/api/advanced-workbench','/api/ci-banking','/api/corporate-finance','/api/environmental-markets') and method=='POST'
        if heavy and self.active_jobs>=1:return await reject(429,'A calculation is already running. Retry after it completes.',{'Retry-After':'10'})
        if heavy:self.active_jobs+=1
        try:return await self.app(scope,replay,secure_send)
        finally:
            if heavy:self.active_jobs-=1

def configure(app):
    hosted=os.getenv('REG_HOSTED','0')=='1'
    if hosted:
        if not os.getenv('REG_WEB_ORIGIN','').startswith('https://'):raise RuntimeError('Hosted mode requires REG_WEB_ORIGIN=https://your-domain')
        app.add_middleware(PilotGate,username=os.getenv('REG_CLIENT_USER',''),password=os.getenv('REG_CLIENT_PASSWORD',''))
    else:app.add_middleware(PilotGate)
