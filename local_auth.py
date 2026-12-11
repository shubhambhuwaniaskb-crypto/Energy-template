"""Local desktop sign-in. Accounts are scoped to the current Windows user."""
import hashlib, hmac, html, os, re, secrets, sqlite3, time
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import parse_qs
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse, JSONResponse
from starlette.requests import Request

COOKIE='reg_desktop_session'
DATA=Path(os.environ.get('REG_DATA_DIR', str(Path.home()/'.renewableegrid')))
SESSIONS={}
ATTEMPTS={}

@contextmanager
def db():
    DATA.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DATA/'accounts.sqlite3',timeout=10)
    try:
        with c:
            c.execute('CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, salt TEXT NOT NULL, pw TEXT NOT NULL, admin INTEGER NOT NULL)')
            yield c
    finally:
        c.close()

def digest(p,s):return hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(s),600000).hex()
def user_valid(u,p):return bool(re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,31}',u)) and 10<=len(p)<=256

def add_user(u,p,first=False):
    if not user_valid(u,p):raise ValueError('Login ID: 3–32 letters, digits, dots, underscores or hyphens. Password: 10–256 characters.')
    salt=secrets.token_hex(16); pw=digest(p,salt)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if first and c.execute('SELECT 1 FROM users LIMIT 1').fetchone():raise ValueError('Administrator already exists.')
        c.execute('INSERT INTO users VALUES(?,?,?,?)',(u,salt,pw,int(first)))

def page(title,body):
    return HTMLResponse('''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>RenewableEGrid Pro</title><style>*{box-sizing:border-box}body{margin:0;background:#eef3f2;font:16px system-ui;color:#203c3b;display:grid;min-height:100vh;place-items:center}main{background:white;border:1px solid #dbe5e2;border-radius:20px;padding:36px;width:min(480px,94vw);box-shadow:0 14px 50px #163d3210}h1{font-size:24px}p{color:#536c69;line-height:1.5}label{display:block;font-size:14px;font-weight:600;margin:15px 0 6px}input{width:100%;padding:12px;border:1px solid #b6cac5;border-radius:8px;font:inherit}button{border:0;background:#087c69;color:white;padding:13px 20px;border-radius:8px;font:600 15px system-ui;margin-top:20px;width:100%;cursor:pointer}.error{color:#a02525}a{color:#087c69}.brand{font-weight:700;letter-spacing:1px;color:#087c69;font-size:13px}</style><main><div class="brand">RENEWABLEEGRID PRO · DESKTOP</div><h1>'''+html.escape(title)+'</h1>'+body+'</main></html>',headers={'Cache-Control':'no-store'})

def login_page(first,error=''):
    return page('Create administrator' if first else 'Sign in', ('<p>Create your first local account. Keep your password safe.</p>' if first else '<p>Sign in to restore your last successful model run.</p>')+('<p class="error">'+html.escape(error)+'</p>' if error else '')+'<form method="post" action="'+('/auth/setup' if first else '/auth/login')+'"><label for="u">Login ID</label><input id="u" name="username" required maxlength="32" autocomplete="username" autofocus><label for="p">Password</label><input id="p" name="password" type="password" required maxlength="256" '+('minlength="10" autocomplete="new-password"' if first else 'autocomplete="current-password"')+'><button>'+('Create account' if first else 'Sign in')+'</button></form>')

async def form(req):
    if int(req.headers.get('content-length','0'))>4096:raise ValueError('Form too large.')
    b=await req.body()
    if len(b)>4096:raise ValueError('Form too large.')
    q=parse_qs(b.decode('utf-8'));return {k:v[0] for k,v in q.items()}

def logged_in(u,admin):
    tok=secrets.token_urlsafe(32); SESSIONS[tok]=(u,bool(admin),time.monotonic()+12*3600)
    r=RedirectResponse('/',303);r.set_cookie(COOKIE,tok,httponly=True,samesite='strict',path='/');return r

class LocalGate:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        req=Request(scope,receive);path=req.url.path;method=req.method
        async def respond(r):return await r(scope,receive,send)
        host=req.headers.get('host',''); expected=os.environ.get('REG_DESKTOP_HOST')
        if expected and host!=expected:return await respond(PlainTextResponse('Invalid host',403))
        if method not in ('GET','HEAD','OPTIONS'):
            origin=req.headers.get('origin');referer=req.headers.get('referer','')
            if (origin and origin!=f'http://{host}') or (not origin and referer and not referer.startswith(f'http://{host}/')) or req.headers.get('sec-fetch-site')=='cross-site':return await respond(PlainTextResponse('Cross-origin request blocked',403))
        if path=='/healthz':return await self.app(scope,receive,send)
        now=time.monotonic();tok=req.cookies.get(COOKIE,''); session=SESSIONS.get(tok)
        if session and session[2]<now:SESSIONS.pop(tok,None);session=None
        if path in ('/auth/login','/auth/setup'):
            with db() as c:first=not bool(c.execute('SELECT 1 FROM users LIMIT 1').fetchone())
            if method=='GET':return await respond(login_page(first))
            if method!='POST':return await respond(PlainTextResponse('Method not allowed',405))
            try:
                d=await form(req);u=d.get('username','').strip().lower();p=d.get('password','')
                if path=='/auth/setup' and first:
                    add_user(u,p,True);return await respond(logged_in(u,True))
                key='local'; recent=[t for t in ATTEMPTS.get(key,[]) if now-t<60]; ATTEMPTS[key]=recent
                if len(recent)>=8:raise ValueError('Too many attempts. Try again in one minute.')
                recent.append(now)
                with db() as c:row=c.execute('SELECT salt,pw,admin FROM users WHERE id=?',(u,)).fetchone()
                if len(p)>256:raise ValueError('Invalid login ID or password.')
                if not row or not hmac.compare_digest(digest(p,row[0]),row[1]):raise ValueError('Invalid login ID or password.')
                ATTEMPTS.pop(key,None);return await respond(logged_in(u,row[2]))
            except (ValueError,sqlite3.IntegrityError,UnicodeError) as e:return await respond(login_page(first,str(e)))
        if not session:
            return await respond(RedirectResponse('/auth/login',303) if not path.startswith('/api/') else JSONResponse({'detail':'Sign in required. Reopen the application and sign in.'},401))
        scope.setdefault('state',{})['login_id']=session[0]
        if path=='/auth/logout' and method=='POST':
            SESSIONS.pop(tok,None);r=RedirectResponse('/auth/login',303);r.delete_cookie(COOKIE);return await respond(r)
        if path=='/auth/me':
            return await respond(JSONResponse({'id':session[0],'admin':session[1]},headers={'Cache-Control':'no-store'}))
        if path=='/auth/accounts':
            if not session[1]:return await respond(PlainTextResponse('Administrator only',403))
            msg=''
            if method=='POST':
                try:
                    d=await form(req);add_user(d.get('username','').strip().lower(),d.get('password',''));msg='Account created.'
                except (ValueError,sqlite3.IntegrityError,UnicodeError) as e:msg='Could not create account: '+str(e)
            with db() as c: ids=c.execute('SELECT id,admin FROM users ORDER BY id').fetchall()
            return await respond(page('Manage local accounts','<p><a href="/">← Back to workspace</a></p><p>'+html.escape(msg)+'</p><p>'+', '.join(html.escape(u)+(' (administrator)' if a else '') for u,a in ids)+'</p><form method="post"><label>New login ID</label><input name="username" required maxlength="32"><label>Initial password</label><input name="password" required type="password" minlength="10" maxlength="256"><button>Add account</button></form>'))
        return await self.app(scope,receive,send)
