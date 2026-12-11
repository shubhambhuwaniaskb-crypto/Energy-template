"""Fail closed when the AI provider's HTTPS endpoint cannot be reached."""
import time, threading, urllib.request, urllib.error
from starlette.responses import JSONResponse, HTMLResponse
from starlette.concurrency import run_in_threadpool
from ai_tender import NoRedirect
LOCK=threading.Lock(); last=0.; ok=False

def reachable():
    global last,ok
    with LOCK:
        now=time.monotonic()
        if last and now-last<15:return ok
        try:
            with urllib.request.build_opener(NoRedirect()).open('https://api.openai.com/v1/models',timeout=5) as r:ok=200<=r.status<300
        except urllib.error.HTTPError as e:ok=e.code in (401,403,429)
        except OSError:ok=False
        last=time.monotonic();return ok

class OnlineGate:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        path=scope['path']
        if path=='/healthz' or path.startswith('/static/') or path=='/auth/logout':return await self.app(scope,receive,send)
        if not await run_in_threadpool(reachable):
            if path.startswith('/api/') or path=='/auth/me':r=JSONResponse({'detail':'Internet connection to the AI service is required. Reconnect and retry.'},503)
            else:r=HTMLResponse('<!doctype html><meta charset="utf-8"><title>RenewableEGrid Pro</title><body style="font:17px system-ui;background:#eef4f3;padding:10vh 12vw;color:#173b38"><h1>Reconnect to continue</h1><p>RenewableEGrid Pro requires an internet connection to the AI service.</p><a href="/">Retry connection</a></body>',503)
            return await r(scope,receive,send)
        if path=='/api/online-status':return await JSONResponse({'online':True})(scope,receive,send)
        return await self.app(scope,receive,send)
