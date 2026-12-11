"""Local-only last successful full-model run. Atomic compressed snapshot."""
import gzip
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PATH = Path(__file__).resolve().parent / 'saved_runs' / 'last_run.json.gz'
SCHEMA = 1

def enabled():
    return os.getenv('REG_HOSTED') != '1'

def path_for(login_id=None,vertical="utility"):
    if vertical not in ("utility","ci","vppa"):raise ValueError("Invalid saved project vertical")
    filename="last_run.json.gz" if vertical=="utility" else f"last_run_{vertical}.json.gz"
    if login_id:
        import re
        if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,31}",login_id):raise ValueError("Invalid account")
        return Path(os.environ["REG_DATA_DIR"])/"users"/login_id/filename
    return PATH if vertical=="utility" else PATH.with_name(filename)

def save(payload, result, login_id=None,vertical="utility"):
    path=path_for(login_id,vertical)
    summary=(result.get("finance") or result).get("summary",{})
    meta = {'saved_at': datetime.now(timezone.utc).isoformat(),
            'project': payload['inputs'].get('project', 'Untitled'),
            'equity_irr': summary.get('equity_irr'),
            'project_irr': summary.get('project_irr'),
            'tariff': summary.get('tariff'),
            'years': len(result['annual'])}
    snapshot = {'schema': SCHEMA, 'meta': meta, 'inputs': payload['inputs'],
                'generation_csv': payload.get('generation_csv'), 'price_csv': payload.get('price_csv'),
                'generation_name': str(payload.get('generation_name') or 'restored_generation.csv')[:255],
                'price_name': str(payload.get('price_name') or 'restored_prices.csv')[:255],
                'case_label': str(payload.get('case_label') or 'Saved scenario')[:255],
                'result': result,'vertical':vertical,'commercial_payload':{k:v for k,v in payload.items() if k not in ('inputs','generation_csv','price_csv')}}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.last_run_', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as raw:
            with gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=3) as zipped:
                zipped.write(json.dumps(snapshot, allow_nan=False, separators=(',', ':')).encode('utf-8'))
            raw.flush(); os.fsync(raw.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name): os.unlink(name)
    return meta

def load(login_id=None,vertical="utility"):
    path=path_for(login_id,vertical)
    if not path.exists(): return None
    with gzip.open(path, 'rt', encoding='utf-8') as f: snapshot = json.load(f)
    if snapshot.get('schema') != SCHEMA: raise ValueError('Unsupported saved run format')
    return snapshot
