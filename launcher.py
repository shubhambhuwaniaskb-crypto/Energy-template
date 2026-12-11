"""Start RenewableEGrid, wait for its API, then open the browser."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
ENV = ROOT / '.venv'
PY = ENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
LOG = ROOT / 'startup.log'

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--check', action='store_true', help='Check startup and exit')
    parser.add_argument('--use-current-python', action='store_true', help='Use preinstalled dependencies')
    args = parser.parse_args()
    os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
    os.environ.setdefault('OMP_NUM_THREADS','1')
    print('RenewableEGrid | Local web application', flush=True)
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        raise RuntimeError('Please install Python 3.12 (recommended), 3.11 or 3.13.')
    if args.use_current_python:
        interpreter = sys.executable
    else:
        if not PY.exists():
            print('Creating a Python environment...', flush=True)
            subprocess.run([sys.executable, '-m', 'venv', str(ENV)], check=True)
        interpreter = str(PY)
    probe = [interpreter, '-c', 'import fastapi, uvicorn, numpy, scipy, numba, pypdf, pptx']
    if subprocess.run(probe).returncode:
        print('Installing required packages. Internet access is needed for this step.', flush=True)
        subprocess.run([interpreter, '-m', 'pip', 'install', '-r', str(ROOT / 'requirements.txt')], check=True)
        subprocess.run(probe, check=True)
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', 8000))
        except OSError:
            sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    print('Starting local server...', flush=True)
    with LOG.open('w', encoding='utf-8') as log:
        server = subprocess.Popen([interpreter, '-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', str(port)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f'Server exited with code {server.returncode}.')
                try:
                    with opener.open(url + '/api/defaults', timeout=2) as response:
                        data = json.load(response)
                    if not {'inputs','market'} <= data.keys():
                        raise ValueError('Unexpected API response')
                    with opener.open(url, timeout=2) as response:
                        if response.status == 200 and b'RenewableEGrid' in response.read():
                            break
                except (OSError, ValueError):
                    pass
                time.sleep(.5)
            else:
                raise RuntimeError('The web server did not become ready. Check startup.log.')
            print(f'READY: {url}', flush=True)
            if args.check:
                return
            print('Keep this window open. Press Ctrl+C to stop RenewableEGrid.', flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            if server.wait() != 0:
                raise RuntimeError('The web server stopped unexpectedly.')
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill(); server.wait()

if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nRenewableEGrid stopped.')
    except Exception as e:
        print(f'\nStartup failed: {e}', file=sys.stderr)
        if LOG.exists():
            print(LOG.read_text(encoding='utf-8', errors='replace')[-5000:], file=sys.stderr)
        sys.exit(1)
