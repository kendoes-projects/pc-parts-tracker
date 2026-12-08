"""PC Parts Tracker v4: exact watchlists and keyword discovery. Python 3.10+."""
from dataclasses import dataclass, asdict
import argparse
import base64
import csv
import datetime as dt
import html
import io
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlencode, quote, urlsplit
from urllib.error import HTTPError
import tracker as core
import hybrid_html as hh
import adaptive_browser as adaptive
import local_settings

LOG = logging.getLogger("parts-v4")
CATEGORIES = ("GPUs", "CPUs", "RAM", "Storage", "Motherboards", "Cooling",
              "Server hardware", "Power supplies", "Computer cases")
CONDITIONS = ("new", "used", "refurbished", "open_box", "unknown")
TYPES = ("demo_csv", "csv", "json_feed", "keepa", "ebay", "jsonld", "json_api") + hh.HTML_TYPES
KEEPA_EPOCH = 21564000
UTC = dt.timezone.utc
TOKEN_CACHE = {}


def now():
    return dt.datetime.now(UTC)


def iso(t=None):
    return (t or now()).isoformat()


def safe_url(value):
    value = str(value or "")
    p = urlsplit(value)
    return value if p.scheme == "https" and p.hostname and not (p.username or p.password) else ""


def words(text):
    return re.findall(r"[a-z0-9]+", str(text).lower())


def gtin14(value):
    """Validate actual UPC/EAN/GTIN check digit, normalize to GTIN-14."""
    x = str(value or "").strip()
    if len(x) not in (8, 12, 13, 14) or not x.isdigit() or set(x) == {"0"}:
        return ""
    n = x.zfill(14)
    check = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(n[:-1])))
    return n if (10 - check % 10) % 10 == int(n[-1]) else ""


def condition(value):
    v = str(value or "").lower().strip().replace("-", "_").replace(" ", "_")
    return v if v in CONDITIONS else "unknown"


@dataclass(frozen=True)
class Offer:
    source: str
    id: str
    title: str
    category: str
    condition: str
    cents: int | None
    stock: str
    url: str
    gtin: str = ""
    observed_at: str = ""
    shipping_included: bool = False

    @property
    def key(self):
        return (self.source, self.id, self.condition)

    @property
    def group(self):
        return (self.gtin, self.condition, self.shipping_included) if self.gtin and self.condition != "unknown" else None


def normalize(row, s, default_category=""):
    ident = str(row.get("id") or "").strip()
    title = str(row.get("title") or "").strip()
    if not ident or not title:
        raise core.TrackerError("Offer missing ID/title")
    p = row.get("price")
    currency = row.get("currency")
    if p not in (None, "") and currency != "USD":
        raise core.TrackerError("Only USD offers are supported")
    c = core.cents(p) if p not in (None, "") else None
    av = core.stock(row.get("availability"))
    if av == "unknown" and row.get("availability") in ("in_stock", "out_of_stock", "preorder", "backorder"):
        av = row["availability"]
    category = str(row.get("category") or default_category)
    if category not in CATEGORIES:
        category = default_category if default_category in CATEGORIES else ""
    timestamp = row.get("observed_at") or iso()
    try:
        t = dt.datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
        if not t.tzinfo or t > now() + dt.timedelta(minutes=5):
            raise ValueError
        timestamp = iso(t.astimezone(UTC))
    except (ValueError, TypeError):
        raise core.TrackerError("Invalid observation timestamp")
    return Offer(s["id"], ident, title, category, condition(row.get("condition")), c, av,
                 safe_url(row.get("url")), gtin14(row.get("gtin")), timestamp,
                 row.get("shipping_included") is True or str(row.get("shipping_included")).lower() == "true")


def headers_for(s):
    h = {"Accept": "application/json"}
    if s.get("token_env"):
        token = os.getenv(s["token_env"])
        if not token:
            raise core.TrackerError("Missing source token")
        h[s.get("token_header", "Authorization")] = s.get("token_prefix", "Bearer ") + token
    return h


def keepa_request(s, endpoint, params):
    key = os.getenv(s.get("key_env", "KEEPA_API_KEY"))
    if not key:
        raise core.TrackerError("Missing KEEPA_API_KEY")
    url = "https://api.keepa.com/" + endpoint + "?" + urlencode({"key": key, "domain": 1, "stats": 90, "history": 0, "update": 24, **params})
    data = json.loads(core.request_text(url))
    if data.get("error") or not isinstance(data.get("products"), list):
        raise core.TrackerError("Keepa response lacks product data")
    return data["products"]


def keepa_offer(product, s, category, cond="new"):
    asin = str(product.get("asin", ""))
    if not re.fullmatch(r"[A-Z0-9]{10}", asin):
        raise core.TrackerError("Invalid ASIN")
    index = {"new": 1, "used": 2, "refurbished": 6}.get(cond)
    if index is None:
        raise core.TrackerError("Keepa supports new, used and refurbished")
    current = product["stats"]["current"][index]
    if type(current) is not int:
        raise core.TrackerError("Invalid Keepa price")
    ts = product.get("lastUpdate")
    if type(ts) is not int or ts < 0:
        raise core.TrackerError("Missing Keepa update timestamp")
    stamp = dt.datetime.fromtimestamp((ts + KEEPA_EPOCH) * 60, UTC)
    if stamp > now()+dt.timedelta(minutes=5):
        raise core.TrackerError("Future Keepa timestamp")
    codes = {x for key in ("upcList", "eanList") for v in (product.get(key) or []) if (x := gtin14(v))}
    return Offer(s["id"], asin, str(product["title"]), category, cond,
                 current if current >= 0 else None,
                 "in_stock" if current >= 0 else "out_of_stock" if current == -1 else "unknown",
                 "https://www.amazon.com/dp/" + asin, next(iter(codes)) if len(codes) == 1 else "",
                 iso(stamp), stamp >= dt.datetime(2026,2,23,tzinfo=UTC))


def ebay_token(s):
    key = s["id"]
    cached = TOKEN_CACHE.get(key)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    client = os.getenv(s.get("client_id_env", "EBAY_CLIENT_ID"))
    secret = os.getenv(s.get("client_secret_env", "EBAY_CLIENT_SECRET"))
    if not client or not secret:
        raise core.TrackerError("Missing eBay production credentials")
    auth = base64.b64encode((client + ":" + secret).encode()).decode()
    data = json.loads(core.request_text("https://api.ebay.com/identity/v1/oauth2/token",
            {"Authorization":"Basic " + auth, "Content-Type":"application/x-www-form-urlencoded"},
            urlencode({"grant_type":"client_credentials","scope":"https://api.ebay.com/oauth/api_scope"}).encode()))
    token = data["access_token"]
    TOKEN_CACHE[key] = (token, time.monotonic() + max(0, int(data["expires_in"]) - 120))
    return token


def ebay_request(s, path, params=None):
    url = "https://api.ebay.com/buy/browse/v1/" + path
    if params:
        url += "?" + urlencode(params)
    return json.loads(core.request_text(url, {"Authorization":"Bearer " + ebay_token(s), "X-EBAY-C-MARKETPLACE-ID":"EBAY_US"}))


def ebay_offer(item, s, category):
    price = item.get("price") or {}
    cond_id = str(item.get("conditionId",""))
    cond = {"1000":"new","2000":"refurbished","2010":"refurbished","2020":"refurbished","2030":"refurbished","2500":"refurbished","3000":"used","4000":"used","5000":"used","6000":"used"}.get(cond_id,"unknown")
    if cond_id=="1500" and "open box" in str(item.get("condition","")).lower(): cond="open_box"
    statuses = {a.get("estimatedAvailabilityStatus") for a in (item.get("estimatedAvailabilities") or [])}
    stock = "in_stock" if statuses & {"IN_STOCK","LIMITED_STOCK"} else "out_of_stock" if statuses == {"OUT_OF_STOCK"} else "unknown"
    if stock=="in_stock" and item.get("itemEndDate"):
        try:
            if dt.datetime.fromisoformat(item["itemEndDate"].replace("Z","+00:00"))<now(): stock="out_of_stock"
        except (ValueError,TypeError): stock="unknown"
    return normalize({"id":item["itemId"],"title":item["title"],"condition":cond,
                      "price":price.get("value"),"currency":price.get("currency"),
                      "availability":stock,"url":item.get("itemWebUrl"),"gtin":item.get("gtin")},s,category)


def feed(s, base):
    if s.get("path"):
        path = base / s["path"]
        if path.stat().st_size > core.MAX_BYTES:
            raise core.TrackerError("Local feed exceeds 5 MB")
        raw = path.read_text(encoding="utf-8-sig")
    else:
        raw = core.request_text(s["url"], headers_for(s))
    if s["type"] in ("csv", "demo_csv"):
        rows = csv.DictReader(io.StringIO(raw))
    else:
        obj = json.loads(raw)
        rows = core.lookup(obj, s["items_path"]) if s.get("items_path") else obj
        if not isinstance(rows, list):
            raise core.TrackerError("Expected feed array")
    offers = []
    fields = s.get("fields")
    for i, row in enumerate(rows):
        if i >= 10000:
            raise core.TrackerError("Feed exceeds 10,000 rows; narrow the feed")
        try:
            if fields:
                mapped = {}
                for k,v in fields.items():
                    try: mapped[k] = core.lookup(row, v)
                    except (KeyError, IndexError, TypeError, ValueError): pass
                row = mapped
            offers.append(normalize(row,s))
        except (core.TrackerError, KeyError, ValueError, TypeError):
            LOG.warning("%s: skipped malformed feed row %d", s["id"], i + 1)
    keys=set(); conflicts=set()
    for o in offers:
        if o.key in keys: conflicts.add(o.key)
        keys.add(o.key)
    if conflicts:
        LOG.warning("%s: omitted %d duplicate listing keys",s["id"],len(conflicts))
    return [o for o in offers if o.key not in conflicts]


def collect_watch(s, w, base, feeds):
    typ = s["type"]
    ident, cat, cond = w["product_id"], w["category"], w.get("condition","new")
    if typ in hh.HTML_TYPES:
        row=feeds[s["id"]].exact(w.get("url") or ident,cat,w.get("sku"))
        o=normalize(row,s,cat)
        if o.id!=ident or o.condition!=cond:
            raise core.TrackerError("HTML watch identity or condition mismatch")
        return o
    if typ in ("csv","demo_csv","json_feed"):
        return next((x for x in feeds[s["id"]] if x.id == ident and x.condition == cond), None)
    if typ == "keepa":
        if not re.fullmatch(r"[A-Z0-9]{10}", ident):
            raise core.TrackerError("Supply an exact Amazon ASIN")
        xs = keepa_request(s,"product",{"asin":ident})
        product = next((p for p in xs if p.get("asin")==ident),None)
        return keepa_offer(product,s,cat,cond) if product else None
    if typ == "ebay":
        product = ebay_request(s,"item/"+quote(ident,safe=""))
        offer = ebay_offer(product,s,cat)
        if offer.id != ident or offer.condition != cond or "FIXED_PRICE" not in product.get("buyingOptions",[]):
            raise core.TrackerError("eBay listing identity/condition/format mismatch")
        return offer
    if typ in ("jsonld","json_api"):
        item = dict(w, adapter=typ, source=s["id"], url=w["url"])
        item.update({k:s[k] for k in ("token_env","token_header","token_prefix","fields") if k in s})
        amount, av = core.fetch(item,base)
        return Offer(s["id"],ident,w["name"],cat,cond,amount,av,safe_url(w.get("product_url", w["url"] if typ=="jsonld" else "")),gtin14(w.get("gtin")),iso(),False)
    raise core.TrackerError("Unsupported watch source")


def matches(offer, q):
    if offer.category and offer.category != q["category"]:
        return False
    title = set(words(offer.title))
    if not any(set(words(term)) <= title for term in q["terms"]):
        return False
    if any(set(words(term)) <= title for term in q.get("exclude_terms", []) if words(term)):
        return False
    return offer.condition in q.get("conditions",["new"]) and offer.cents is not None and offer.stock != "out_of_stock" and (q.get("max_price") is None or offer.cents <= core.cents(q["max_price"]))


def discover(s,q,feeds):
    typ = s["type"]
    if typ in ("csv","demo_csv","json_feed"):
        records = feeds[s["id"]]
    elif typ in hh.HTML_TYPES:
        records=[normalize(row,s,q["category"]) for row in feeds[s["id"]].search(q)]
    elif typ == "keepa":
        records=[]
        for term in q["terms"][:1]:
            for product in keepa_request(s,"search",{"type":"product","term":term}):
                for cond in q.get("conditions",["new"]):
                    try: records.append(keepa_offer(product,s,q["category"],cond))
                    except (core.TrackerError, KeyError, TypeError, IndexError, ValueError, OverflowError): pass
    elif typ == "ebay":
        records=[]
        for term in q["terms"][:1]:
            result=ebay_request(s,"item_summary/search",{"q":term,"filter":"buyingOptions:{FIXED_PRICE},deliveryCountry:US","limit":20})
            for item in result.get("itemSummaries",[]):
                if "FIXED_PRICE" in item.get("buyingOptions",[]):
                    try: records.append(ebay_offer(item,s,q["category"]))
                    except (core.TrackerError, KeyError, TypeError, ValueError): pass
    else:
        return []
    return [x for x in records if matches(x,q)][:q.get("limit",20)]


def validate(cfg):
    sources = {}
    for s in cfg["sources"]:
        if not s.get("id") or s["id"] in sources or s["type"] not in TYPES:
            raise core.TrackerError("Invalid/duplicate source ID or type")
        sources[s["id"]] = s
        if s.get("enabled",False) and s["type"] not in ("demo_csv","demo_html"):
            if s.get("authorized") is not True or s.get("history_authorized") is not True:
                raise core.TrackerError("Live source requires collection AND retention permission: " + s["id"])
        if s["type"] in hh.HTML_TYPES:
            hh.validate_profile(s)
            adaptive.validate(s)
        r=s.get("retention_hours")
        if not isinstance(r,int) or not 1<=r<=8760:
            raise core.TrackerError("Set source retention_hours (1–8760)")
    ids=set()
    for w in cfg["watches"]:
        if not w.get("product_id") or w["id"] in ids or w["source"] not in sources or w["category"] not in CATEGORIES or w.get("condition","new") not in CONDITIONS:
            raise core.TrackerError("Invalid/duplicate watch")
        ids.add(w["id"])
        core.cents(w["target_price"])
        source=sources[w["source"]]
        if source["type"] in hh.HTML_TYPES:
            if hh.clean_url(w.get("url") or w["product_id"],hh.origin(source["origin"]))!=w["product_id"]:
                raise core.TrackerError("HTML watch product_id must be canonical product URL")
    ids=set()
    for q in cfg["queries"]:
        if q["id"] in ids or q["category"] not in CATEGORIES or not q.get("terms") or any(not words(t) for t in q["terms"]) or not 1<=q.get("limit",20)<=50:
            raise core.TrackerError("Invalid/duplicate discovery query")
        if any(c not in CONDITIONS for c in q.get("conditions",["new"])):
            raise core.TrackerError("Invalid discovery condition")
        if any(x not in sources for x in q.get("sources",[])):
            raise core.TrackerError("Unknown discovery source")
        if q.get("max_price") is not None:
            core.cents(q["max_price"])
        if not 0<q.get("min_drop_percent",10)<=100:
            raise core.TrackerError("Invalid min_drop_percent")
        ids.add(q["id"])
    for key,minimum in (("watch_minutes",15),("discovery_minutes",60)):
        n=cfg.get(key,minimum)
        if not isinstance(n,int) or n<minimum:
            raise core.TrackerError(key+" below safe minimum")
    return sources


def connect(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path)
    db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS samples(
      id INTEGER PRIMARY KEY, source TEXT, product_id TEXT, condition TEXT, title TEXT, category TEXT,
      cents INTEGER, stock TEXT, url TEXT, gtin TEXT, observed_at TEXT, checked_at TEXT, shipping INTEGER,
      UNIQUE(source,product_id,condition,observed_at,cents,stock));
    CREATE INDEX IF NOT EXISTS sample_key ON samples(source,product_id,condition,checked_at);
    CREATE TABLE IF NOT EXISTS current_offers(
      source TEXT, product_id TEXT, condition TEXT, title TEXT, category TEXT, cents INTEGER,
      stock TEXT, url TEXT, gtin TEXT, observed_at TEXT, checked_at TEXT, shipping INTEGER,
      PRIMARY KEY(source,product_id,condition));
    CREATE TABLE IF NOT EXISTS discovery_hits(query_id TEXT, source TEXT, product_id TEXT, condition TEXT,
      checked_at TEXT, PRIMARY KEY(query_id,source,product_id,condition));
    CREATE TABLE IF NOT EXISTS watch_state(watch_id TEXT PRIMARY KEY, source TEXT, product_id TEXT, condition TEXT,
      checked_at TEXT, status TEXT, cents INTEGER, stock TEXT, target INTEGER);
    CREATE TABLE IF NOT EXISTS discovery_state(query_id TEXT, source TEXT, product_id TEXT, condition TEXT,
      checked_at TEXT, cents INTEGER, stock TEXT, PRIMARY KEY(query_id,source,product_id,condition));
    CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, watch_id TEXT, source TEXT, product_id TEXT,
      checked_at TEXT, message TEXT);
    """)
    adaptive.init_db(db)
    return db


def fresh(offer):
    return now()-dt.datetime.fromisoformat(offer.observed_at)<=dt.timedelta(hours=24)


def save_offer(db,o):
    params=(o.source,o.id,o.condition,o.title,o.category,o.cents,o.stock,o.url,o.gtin,o.observed_at,iso(),int(o.shipping_included))
    # Same provider timestamp means unchanged remote data; local feeds use fetch time.
    if not db.execute("SELECT 1 FROM samples WHERE source=? AND product_id=? AND condition=? AND observed_at=? AND cents IS ? AND stock=?",(*o.key,o.observed_at,o.cents,o.stock)).fetchone():
        db.execute("INSERT OR IGNORE INTO samples(source,product_id,condition,title,category,cents,stock,url,gtin,observed_at,checked_at,shipping) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",params)
    db.execute("""INSERT INTO current_offers VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
      ON CONFLICT(source,product_id,condition) DO UPDATE SET title=excluded.title,category=excluded.category,
      cents=excluded.cents,stock=excluded.stock,url=excluded.url,gtin=excluded.gtin,observed_at=excluded.observed_at,
      checked_at=excluded.checked_at,shipping=excluded.shipping WHERE excluded.observed_at>=current_offers.observed_at""",params)


def process_watch(db,w,o):
    prev=db.execute("SELECT * FROM watch_state WHERE watch_id=?",(w["id"],)).fetchone()
    target=core.cents(w["target_price"])
    key=(w["source"],w["product_id"],w.get("condition","new"))
    if prev and tuple(prev[k] for k in ("source","product_id","condition"))!=key:
        prev=None
    if o is None or not fresh(o):
        if o is not None: save_offer(db,o)
        status="not returned / failed" if o is None else "stale provider data"
        db.execute("INSERT OR REPLACE INTO watch_state VALUES(?,?,?,?,?,?,?,?,?)",(w["id"],*key,prev["checked_at"] if prev else iso(),status,
                   prev["cents"] if prev else None,prev["stock"] if prev else "unknown",prev["target"] if prev else target))
        return
    old=db.execute("SELECT observed_at FROM current_offers WHERE source=? AND product_id=? AND condition=?",o.key).fetchone()
    if old and old[0]>o.observed_at:
        process_watch(db,w,None)
        return
    save_offer(db,o)
    alerts=[]
    if o.stock=="in_stock" and o.cents is not None:
        if prev and prev["stock"]=="out_of_stock":
            alerts.append("BACK IN STOCK")
        if prev and prev["cents"] is not None and o.cents<prev["cents"]:
            alerts.append("PRICE DROP "+core.money(prev["cents"]-o.cents))
        if o.cents<=target and (not prev or prev["stock"]!="in_stock" or prev["cents"] is None or prev["cents"]>prev["target"] or prev["target"]!=target):
            alerts.append("TARGET MET "+core.money(o.cents))
    for message in alerts:
        db.execute("INSERT INTO alerts(watch_id,source,product_id,checked_at,message) VALUES(?,?,?,?,?)",(w["id"],o.source,o.id,iso(),message))
        LOG.warning("%s: %s",w["name"],message)
    db.execute("INSERT OR REPLACE INTO watch_state VALUES(?,?,?,?,?,?,?,?,?)",(w["id"],*o.key,iso(),"checked",o.cents,o.stock,target))


def process_discovery(db,q,o):
    old=db.execute("SELECT observed_at FROM current_offers WHERE source=? AND product_id=? AND condition=?",o.key).fetchone()
    if old and old[0]>o.observed_at:
        return
    save_offer(db,o)
    if not fresh(o) or o.stock!="in_stock" or o.cents is None:
        return
    previous=db.execute("SELECT cents,stock FROM discovery_state WHERE query_id=? AND source=? AND product_id=? AND condition=?",(q["id"],*o.key)).fetchone()
    target=core.cents(q["max_price"]) if q.get("max_price") is not None else None
    messages=[]
    if target is not None and o.cents<=target and (previous is None or previous[0] is None or previous[0]>target):
        messages.append("DISCOVERY TARGET: "+core.money(o.cents))
    if previous and previous[0] and o.cents<previous[0]:
        drop=100*(previous[0]-o.cents)/previous[0]
        if drop>=q.get("min_drop_percent",10):
            messages.append(f"DISCOVERY DROP: {drop:.1f}% ({core.money(o.cents)})")
    for message in messages:
        db.execute("INSERT INTO alerts(watch_id,source,product_id,checked_at,message) VALUES(?,?,?,?,?)",(q["id"],o.source,o.id,iso(),message))
        LOG.warning("%s / %s: %s",q["id"],o.title,message)
    db.execute("INSERT OR REPLACE INTO discovery_state VALUES(?,?,?,?,?,?,?)",(q["id"],*o.key,iso(),o.cents,o.stock))


def prune(db,sources):
    for table in ("samples","current_offers","discovery_hits","discovery_state","watch_state","alerts","method_attempts"):
        for r in db.execute("SELECT DISTINCT source FROM "+table).fetchall():
            s=sources.get(r[0])
            if s is None or not s.get("enabled",False):
                db.execute("DELETE FROM "+table+" WHERE source=?",(r[0],))
            else:
                cutoff=iso(now()-dt.timedelta(hours=s["retention_hours"]))
                db.execute("DELETE FROM "+table+" WHERE source=? AND checked_at<?",(r[0],cutoff))
    db.commit()


def cycle(db,cfg,base,do_watch=True,do_discovery=True):
    sources=validate(cfg)
    prune(db,sources)
    feeds={}
    errors=[]
    for sid,s in sources.items():
        if not s.get("enabled",False): continue
        if s["type"] in hh.HTML_TYPES:
            feeds[sid]=adaptive.AdaptiveSession(s,base,adaptive.Memory(db,sid))
        elif s["type"] in ("csv","demo_csv","json_feed"):
            try: feeds[sid]=feed(s,base)
            except Exception as exc:
                errors.append(sid+": "+(str(exc) if isinstance(exc,core.TrackerError) else type(exc).__name__))
    if do_watch:
        for w in cfg["watches"]:
            s=sources[w["source"]]
            if not s.get("enabled",False): continue
            started=time.monotonic()
            try: o=collect_watch(s,w,base,feeds)
            except Exception as exc:
                errors.append(w["id"]+": "+(str(exc) if isinstance(exc,core.TrackerError) else type(exc).__name__))
                o=None
            if s["type"] not in hh.HTML_TYPES and s["type"]!="demo_csv":
                adaptive.Memory(db,s["id"]).record("product","feed" if s["type"] in ("csv","json_feed") else "api" if s["type"] in ("keepa","ebay","json_api") else "https","success" if o is not None else "failure",started)
            process_watch(db,w,o)
        db.commit()
    if do_discovery:
        exact_html_keys={(w["source"],w["product_id"],w.get("condition","new")) for w in cfg["watches"] if sources[w["source"]]["type"] in hh.HTML_TYPES}
        for q in cfg["queries"]:
            for sid,s in sources.items():
                if not s.get("enabled",False) or (q.get("sources") and sid not in q["sources"]): continue
                if s["type"] in ("jsonld","json_api") or (s["type"] in hh.HTML_TYPES and not s.get("discovery")): continue
                started=time.monotonic()
                try: found=discover(s,q,feeds)
                except Exception as exc:
                    if s["type"] not in hh.HTML_TYPES and s["type"]!="demo_csv":
                        adaptive.Memory(db,sid).record("discovery","feed" if s["type"] in ("csv","json_feed") else "api","failure",started)
                    errors.append(q["id"]+"/"+sid+": "+(str(exc) if isinstance(exc,core.TrackerError) else type(exc).__name__))
                    continue
                if s["type"] not in hh.HTML_TYPES and s["type"]!="demo_csv":
                    adaptive.Memory(db,sid).record("discovery","feed" if s["type"] in ("csv","json_feed") else "api","success",started)
                db.execute("DELETE FROM discovery_hits WHERE query_id=? AND source=?",(q["id"],sid))
                for o in found:
                    if o.key in exact_html_keys:
                        # Prefer product-page data over potentially cached search-card prices.
                        if not db.execute("SELECT 1 FROM current_offers WHERE source=? AND product_id=? AND condition=?",o.key).fetchone():
                            continue
                    else:
                        process_discovery(db,q,o)
                    db.execute("INSERT OR REPLACE INTO discovery_hits VALUES(?,?,?,?,?)",(q["id"],*o.key,iso()))
        db.commit()
    db.commit()
    for err in errors: LOG.warning("Source check failed: %s",err)
    return errors


def report(db,cfg,folder,errors):
    folder.mkdir(parents=True,exist_ok=True)
    esc=lambda x: html.escape(str(x if x is not None else "—"),quote=True)
    money=lambda x: core.money(x) if x is not None else "—"
    def link(u):
        return '<a href="'+esc(u)+'">View listing</a>' if safe_url(u) else "—"
    def table(head,rows):
        return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in head)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(x)+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>'
    def current(r):
        return (r["source"],r["product_id"],r["condition"])
    rows=db.execute("SELECT * FROM current_offers ORDER BY source, product_id").fetchall()
    lookup={current(r):r for r in rows}
    allowed_comparison={s["id"] for s in cfg["sources"] if s["type"] in ("demo_csv","demo_html") or s.get("comparison_authorized") is True}
    def status(r):
        if not r: return "—"
        return r["stock"]+(" (stale)" if now()-dt.datetime.fromisoformat(r["observed_at"])>dt.timedelta(hours=24) else "")
    watches=[]
    enabled={s["id"] for s in cfg["sources"] if s.get("enabled")}
    for w in cfg["watches"]:
        r=lookup.get((w["source"],w["product_id"],w.get("condition","new")))
        state=db.execute("SELECT * FROM watch_state WHERE watch_id=?",(w["id"],)).fetchone()
        watches.append([esc(w["name"]),esc(w["source"]),esc(w.get("condition","new")),money(r["cents"]) if r else "—",
                        money(core.cents(w["target_price"])),esc(status(r)),esc("source disabled" if w["source"] not in enabled else state["status"] if state else "not checked"),
                        esc(r["observed_at"] if r else "—"),link(r["url"]) if r else "—"])
    hits=db.execute("SELECT * FROM discovery_hits ORDER BY query_id, source").fetchall()
    candidates=[]
    grouped={}
    for hit in hits:
        r=lookup.get(current(hit))
        if not r: continue
        # Compare current value to prior local observed priced sample, not MSRP.
        previous=db.execute("SELECT cents FROM samples WHERE source=? AND product_id=? AND condition=? AND cents IS NOT NULL AND observed_at<? ORDER BY observed_at DESC LIMIT 1",(*current(r),r["observed_at"])).fetchone()
        delta=(previous[0]-r["cents"]) if previous and r["cents"] is not None else None
        candidates.append([esc(hit["query_id"]),esc(r["title"]),esc(r["source"]),esc(r["product_id"]),esc(r["condition"]),money(r["cents"]),
                           esc(status(r)), money(delta) if delta is not None and delta>0 else "—",esc(r["observed_at"]),link(r["url"])])
        if r["source"] in allowed_comparison and r["gtin"] and r["condition"]!="unknown" and r["cents"] is not None and r["stock"]=="in_stock" and "stale" not in status(r):
            grouped.setdefault((r["gtin"],r["condition"],r["shipping"]),{})[current(r)]=r
    # Include exact watch offers, not only discovery results.
    for w in cfg["watches"]:
        r=lookup.get((w["source"],w["product_id"],w.get("condition","new")))
        if r and r["source"] in allowed_comparison and r["gtin"] and r["condition"]!="unknown" and r["cents"] is not None and r["stock"]=="in_stock" and "stale" not in status(r):
            grouped.setdefault((r["gtin"],r["condition"],r["shipping"]),{})[current(r)]=r
    comparisons=[]
    for (gtin,cond,shipping),group in grouped.items():
        if len({r["source"] for r in group.values()})<2: continue
        # No inferred model matches; same GTIN, condition, shipping treatment.
        for r in sorted(group.values(),key=lambda r:r["cents"]):
            comparisons.append([esc(gtin),esc(cond),esc("included" if shipping else "not included/unknown"),esc(r["title"]),esc(r["source"]),money(r["cents"]),link(r["url"])])
    alerts=db.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT 100").fetchall()
    source_rows=[[esc(s["id"]),esc(s["type"]),esc("enabled" if s.get("enabled") else "disabled")] for s in cfg["sources"]]
    page="""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
    <title>PC Parts Tracker v4</title><style>body{font:15px system-ui;background:#101820;color:#ecf3fa;max-width:1400px;margin:30px auto;padding:0 18px}h1{margin-bottom:8px}h2{margin-top:32px}a{color:#8bdcff}.scroll{overflow:auto;border:1px solid #405264;border-radius:8px}table{border-collapse:collapse;width:100%;white-space:nowrap}td,th{padding:10px;text-align:left;border-bottom:1px solid #405264}th{background:#203242}p{color:#b8c9d9}</style>
    <h1>PC Parts Tracker v4</h1><p>Local report • USD • offline demo offers are fictional • data can be stale; verify before buying. Refresh after polling.</p>"""
    page+="<h2>Exact product watchlist</h2>"+table(["Product","Source","Condition","Price","Target","Availability","Check","Provider timestamp UTC","Link"],watches)
    page+="<h2>Discovery candidates</h2><p>Keyword + condition + budget filters. Price drops compared to earlier local observations; a candidate is not necessarily a deal.</p>"+table(["Query","Product","Source","Listing ID","Condition","Price","Availability","Observed drop","Provider timestamp UTC","Link"],candidates)
    page+="<h2>Verified identifier comparisons</h2><p>Only matching valid GTIN, condition and shipping basis from sources explicitly approved for comparison; excludes stale/unknown stock.</p>"+table(["GTIN","Condition","Shipping basis","Product","Source","Price","Link"],comparisons)
    page+="<h2>Alerts</h2>"+table(["Watch ID","Source","Time UTC","Event"],[[esc(r["watch_id"]),esc(r["source"]),esc(r["checked_at"]),esc(r["message"])] for r in alerts])
    stats=db.execute("SELECT source,scope,method,outcome,COUNT(*) AS count,ROUND(AVG(elapsed_ms)) AS avg_ms FROM method_attempts GROUP BY source,scope,method,outcome ORDER BY source,scope,method,outcome").fetchall()
    page+="<h2>Adaptive collection statistics</h2>"+table(["Source","Scope","Method","Outcome","Attempts","Avg ms"],[[esc(x) for x in r] for r in stats])
    page+="<h2>Source health</h2>"+table(["Source","Adapter","Enabled"],source_rows)+"<p>"+esc("; ".join(errors) if errors else "No errors reported on latest cycle")+"</p><p><a href=history-v4.csv>Export retained observation history</a></p></html>"
    (folder/"dashboard-v4.html").write_text(page,encoding="utf-8")
    history=db.execute("SELECT source,product_id,condition,title,category,cents,stock,observed_at,checked_at,gtin,shipping FROM samples ORDER BY checked_at DESC").fetchall()
    def csv_safe(v):
        return "'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v
    with (folder/"history-v4.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.writer(f);writer.writerow(["source","product_id","condition","title","category","price_cents","stock","provider_time_utc","checked_utc","gtin","shipping_included"])
        writer.writerows([[csv_safe(v) for v in r] for r in history])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",type=Path,default=Path("config-v4.json"))
    parser.add_argument("--data",type=Path,default=Path("data"))
    parser.add_argument("--source-base",type=Path,help="Directory for relative fixture and private-feed paths")
    sub=parser.add_subparsers(dest="command")
    sub.add_parser("once")
    sub.add_parser("watch")
    add=sub.add_parser("add-watch",help="Add exact source listing ID to watchlist")
    for flag in ("id","name","source","category","target-price"):
        add.add_argument("--"+flag,required=True)
    add.add_argument("--product-id")
    add.add_argument("--condition",choices=CONDITIONS,default="new")
    add.add_argument("--url")
    add.add_argument("--sku")
    add.add_argument("--gtin")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    cfg=json.loads(args.config.read_text(encoding="utf-8"))
    if args.command=="add-watch":
        w={k:getattr(args,k) for k in ("id","name","source","product_id","category","target_price","condition")}
        if not w["product_id"]:
            source=next((s for s in cfg["sources"] if s["id"]==w["source"]),None)
            if source and source["type"]=="keepa" and args.url:
                p=urlsplit(args.url)
                m=re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)",p.path)
                if p.hostname in ("amazon.com","www.amazon.com") and m:
                    w["product_id"]=m.group(1)
            elif source and source["type"] in hh.HTML_TYPES and args.url:
                w["product_id"]=hh.clean_url(args.url,hh.origin(source["origin"]))
            elif source and source["type"] in ("jsonld","json_api") and args.url:
                w["product_id"]=w["id"]
            if not w["product_id"]:
                raise core.TrackerError("Provide --product-id or a supported exact product URL")
        for k in ("url","sku","gtin"):
            if getattr(args,k): w[k]=getattr(args,k)
        cfg["watches"].append(w)
        validate(cfg)
        tmp=args.config.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg,indent=2)+"\n",encoding="utf-8")
        tmp.replace(args.config)
        print("Watch saved:",w["id"])
        return 0
    validate(cfg)
    db=connect(args.data/"prices-v4.sqlite3")
    next_watch=next_discovery=0
    original_env={k:os.getenv(k) for k in local_settings.KEYS}
    previous_credentials=None
    last_request=0
    last_intervals=None
    managed=os.getenv("TRACKER_EDITABLE")=="1"
    try:
        while True:
            cfg=json.loads(args.config.read_text(encoding="utf-8"))
            if managed:
                local_settings.apply_credentials(args.data,original_env)
                current_credentials=tuple(os.getenv(k) for k in local_settings.KEYS)
                if current_credentials!=previous_credentials:
                    TOKEN_CACHE.clear()
                    previous_credentials=current_credentials
            t=time.monotonic()
            intervals=(cfg.get("watch_minutes",30),cfg.get("discovery_minutes",360))
            if last_intervals and intervals!=last_intervals:
                next_watch=min(next_watch,t+intervals[0]*60)
                next_discovery=min(next_discovery,t+intervals[1]*60)
            last_intervals=intervals
            request=local_settings.read_json(args.data/"scan-request.json",{}).get("requested_at",0) if managed else 0
            manual=request>last_request
            dw=t>=next_watch or manual
            dd=t>=next_discovery or manual
            if not (dw or dd):
                time.sleep(min(2,max(0.1,min(next_watch,next_discovery)-t)) if managed else max(1,min(next_watch,next_discovery)-t))
                continue
            last_request=max(last_request,request)
            if managed: local_settings.atomic_json(args.data/"scan-status.json",{"state":"running","started_at":iso(),"request":last_request})
            errors=cycle(db,cfg,args.source_base.resolve() if args.source_base else args.config.resolve().parent,dw,dd)
            report(db,cfg,args.data,errors)
            if managed: local_settings.atomic_json(args.data/"scan-status.json",{"state":"complete","finished_at":iso(),"errors":len(errors),"request":last_request})
            print("Report:",args.data/"dashboard-v4.html",flush=True)
            if args.command!="watch": return 1 if errors else 0
            if dw: next_watch=time.monotonic()+intervals[0]*60
            if dd: next_discovery=time.monotonic()+intervals[1]*60
    except KeyboardInterrupt:
        return 0
    finally:
        db.close()


if __name__=="__main__":
    try: raise SystemExit(main())
    except (core.TrackerError, OSError, ValueError, KeyError, TypeError) as exc:
        LOG.error("Configuration/startup error: %s",str(exc) if isinstance(exc,core.TrackerError) else type(exc).__name__)
        raise SystemExit(2)
