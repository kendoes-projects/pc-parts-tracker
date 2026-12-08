"""Private persistent configuration and credential helpers; never committed data."""
import json, os, tempfile, time
from pathlib import Path

KEYS = ('KEEPA_API_KEY', 'EBAY_CLIENT_ID', 'EBAY_CLIENT_SECRET', 'PARTS_API_TOKEN')

def read_json(path, default=None):
    try: return json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        if default is not None: return default
        raise

def atomic_json(path, value):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix='.'+path.name+'-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, indent=2, allow_nan=False); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)

def credentials(folder):
    return read_json(Path(folder)/'retailer-credentials.json', {})

def apply_credentials(folder, original):
    saved = credentials(folder)
    for key in KEYS:
        value = saved.get(key, original.get(key))
        if value: os.environ[key] = value
        else: os.environ.pop(key, None)

def request_scan(folder):
    p = Path(folder)/'scan-request.json'
    current = read_json(p, {})
    now = time.time()
    if now - current.get('requested_at', 0) < 60:
        raise ValueError('A scan was recently requested; wait at least one minute.')
    atomic_json(p, {'requested_at': now})
    return now
