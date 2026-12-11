"""Windows desktop shortcut target. No console. Starts a loopback-only server."""
import os, sys, time, socket, subprocess, json, urllib.request, webbrowser, secrets
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ['LOCALAPPDATA'])/'RenewableEGridPro'/'data'
DATA.mkdir(parents=True,exist_ok=True)
STATE=DATA/'desktop_port.json'
INSTANCE_FILE=DATA/'instance_id'
if not INSTANCE_FILE.exists(): INSTANCE_FILE.write_text(secrets.token_hex(16))
INSTANCE=INSTANCE_FILE.read_text().strip()
LOG=DATA/'startup.log'

def probe(port):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/healthz',timeout=1) as r:
            info=json.load(r)
            return info.get('desktop_instance')==INSTANCE and info.get('build')=='3.0.1-ero-hotfix.3'
    except Exception:return False

def open_window(url):
    edge=next((p for p in [Path(os.environ.get('PROGRAMFILES(X86)','C:/Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe',Path(os.environ.get('PROGRAMFILES','C:/Program Files'))/'Microsoft/Edge/Application/msedge.exe',Path(os.environ['LOCALAPPDATA'])/'Microsoft/Edge/Application/msedge.exe'] if p.exists()),None)
    if edge:
        subprocess.Popen([str(edge),f'--app={url}',f'--user-data-dir={DATA / "window-profile"}','--no-first-run','--disable-sync'],creationflags=subprocess.CREATE_NO_WINDOW)
    else:webbrowser.open(url)

def main():
    # Windows named mutex prevents competing shortcut launches during setup.
    import ctypes
    k=ctypes.WinDLL('kernel32',use_last_error=True);k.CreateMutexW.restype=ctypes.c_void_p;k.CreateMutexW.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p]
    mutex=k.CreateMutexW(None,False,'Local\\RenewableEGridProDesktop')
    if not mutex:raise RuntimeError('Could not acquire launch lock')
    k.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32];k.ReleaseMutex.argtypes=[ctypes.c_void_p];k.CloseHandle.argtypes=[ctypes.c_void_p]
    wait=k.WaitForSingleObject(mutex,120000)
    if wait not in (0,0x80):raise RuntimeError('Another launch is still in progress.')
    try:
        try:port=int(json.loads(STATE.read_text())['port'])
        except Exception:port=0
        if port and probe(port):open_window(f'http://127.0.0.1:{port}/');return
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        env=dict(os.environ,REG_LOCAL_AUTH='1',REG_HOSTED='0',REG_DATA_DIR=str(DATA),REG_DESKTOP_HOST=f'127.0.0.1:{port}',REG_DESKTOP_INSTANCE=INSTANCE,PYTHONUTF8='1',PYTHONIOENCODING='utf-8',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',NUMBA_CACHE_DIR=str(DATA/'cache'))
        exe=Path(sys.executable).with_name('python.exe')
        with LOG.open('w',encoding='utf-8') as f:
            server=subprocess.Popen([str(exe),'-m','uvicorn','app:app','--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=f,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(240):
            if server.poll() is not None:raise RuntimeError('Model server could not start. See '+str(LOG))
            if probe(port):break
            time.sleep(.5)
        else:
            server.terminate();raise RuntimeError('Model server startup timed out. See '+str(LOG))
        STATE.write_text(json.dumps({'port':port,'pid':server.pid}));open_window(f'http://127.0.0.1:{port}/')
    finally:k.ReleaseMutex(mutex);k.CloseHandle(mutex)

if __name__=='__main__':
    try:main()
    except Exception as e:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,str(e),'RenewableEGrid Pro – startup error',0x10)
