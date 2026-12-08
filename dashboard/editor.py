"""Authenticated local administrator settings (single-container deployment only)."""
import hashlib, json, re, threading
from pathlib import Path
import local_settings as ls
import parts_v4 as tracker

LOCK=threading.Lock()

def revision(cfg):
    return hashlib.sha256(json.dumps(cfg,sort_keys=True).encode()).hexdigest()

def get_settings(config):
    cfg=ls.read_json(config)
    saved=ls.credentials(config.parent)
    return {'config':cfg,'revision':revision(cfg),'credentials':{k:bool(saved.get(k)) for k in ls.KEYS},
            'categories':tracker.CATEGORIES,'conditions':tracker.CONDITIONS,
            'scan':ls.read_json(config.parent/'scan-status.json',{}),
            'request':ls.read_json(config.parent/'scan-request.json',{})}

def validate_cfg(cfg):
    if not isinstance(cfg,dict) or not all(isinstance(cfg.get(k),list) for k in ('sources','watches','queries')):
        raise ValueError('Sources, watches and queries must be arrays.')
    if any(len(cfg[k])>1000 for k in ('sources','watches','queries')): raise ValueError('Too many configuration entries.')
    for s in cfg['sources']:
        if not isinstance(s,dict): raise ValueError('Invalid source.')
        if s.get('type') in ('csv','json_feed') and s.get('path'):
            path=Path(s['path'])
            if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0]!='private-feeds':
                raise ValueError('Local catalog paths must be inside private-feeds/.')
        if s.get('type') not in ('demo_csv','demo_html') and 'fixtures' in s: raise ValueError('Fixtures are for demo sources only.')
        if s.get('token_env') and s['token_env']!='PARTS_API_TOKEN': raise ValueError('Generic API tokens must use PARTS_API_TOKEN.')
        if s.get('type')=='keepa' and s.get('key_env','KEEPA_API_KEY')!='KEEPA_API_KEY': raise ValueError('Keepa key environment name is fixed.')
        if s.get('type')=='ebay' and (s.get('client_id_env','EBAY_CLIENT_ID')!='EBAY_CLIENT_ID' or s.get('client_secret_env','EBAY_CLIENT_SECRET')!='EBAY_CLIENT_SECRET'): raise ValueError('eBay credential variable names are fixed.')
    for w in cfg['watches']:
        if not isinstance(w,dict) or not all(isinstance(w.get(k),str) and w[k].strip() for k in ('id','name','source','product_id','category')): raise ValueError('Every watch needs an ID, name, source, listing ID and category.')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',w['id']): raise ValueError('Watch IDs may contain letters, numbers, hyphens and underscores.')
        source=next((s for s in cfg['sources'] if s['id']==w['source']),{})
        if source.get('type')=='keepa' and not re.fullmatch(r'[A-Z0-9]{10}',w['product_id']): raise ValueError('Enter a valid ten-character Amazon ASIN.')
        if source.get('type')=='ebay' and not re.fullmatch(r'v1\|\d+\|\d+',w['product_id']): raise ValueError('Enter the eBay Browse REST item ID (v1|item|variation).')
        if source.get('type') in ('jsonld','json_api') and not tracker.safe_url(w.get('url')): raise ValueError('Exact page/API watches require an HTTPS URL.')
    tracker.validate(cfg)
    json.dumps(cfg,allow_nan=False)

def save(config, payload):
    with LOCK:
        current=ls.read_json(config)
        if payload.get('revision')!=revision(current): raise ValueError('Configuration changed. Reload settings before saving.')
        cfg=payload['config']; validate_cfg(cfg)
        # Disabling sources removes their history on the next collection cycle.
        old={s['id'] for s in current['sources'] if s.get('enabled')}
        new={s['id'] for s in cfg['sources'] if s.get('enabled')}
        if old-new and payload.get('confirm_disable') is not True: raise ValueError('Confirm removal of disabled sources’ retained data.')
        ls.atomic_json(config,cfg)
        return {'revision':revision(cfg)}

def save_credentials(config,payload):
    with LOCK:
        stored=ls.credentials(config.parent)
        if not isinstance(payload,dict) or set(payload)-set(ls.KEYS): raise ValueError('Unknown credential field.')
        for k,v in payload.items():
            if v is None: stored[k]=''  # explicit override of environment value
            elif isinstance(v,str) and 0<len(v)<=4096 and '\n' not in v and '\r' not in v: stored[k]=v
            else: raise ValueError('Invalid credential value.')
        ls.atomic_json(config.parent/'retailer-credentials.json',stored)
        return {'credentials':{k:bool(stored.get(k)) for k in ls.KEYS}}
