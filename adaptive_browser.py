"""Opt-in, bounded browser rendering and persistent method statistics."""
from __future__ import annotations
import datetime as dt
import logging
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from lxml import etree
import hybrid_html as hh
import tracker as core

LOG = logging.getLogger("adaptive")
UTC = dt.timezone.utc
METHODS = ("jsonld", "xpath", "browser", "api", "feed", "https")

class Skipped(core.TrackerError):
    """No browser attempt was made."""


class Incomplete(core.TrackerError):
    """Data is absent, not contradictory or access denied."""


def utc():
    return dt.datetime.now(UTC)


def init_db(db):
    db.execute("""CREATE TABLE IF NOT EXISTS method_attempts(
      id INTEGER PRIMARY KEY, source TEXT NOT NULL, scope TEXT NOT NULL,
      method TEXT NOT NULL, outcome TEXT NOT NULL, elapsed_ms INTEGER NOT NULL,
      checked_at TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS method_recent ON method_attempts(source,scope,method,id)")


class Memory:
    def __init__(self, db, source):
        self.db, self.source = db, source

    def record(self, scope, method, outcome, start):
        self.db.execute("INSERT INTO method_attempts(source,scope,method,outcome,elapsed_ms,checked_at) VALUES(?,?,?,?,?,?)",
                        (self.source,scope,method,outcome,round((time.monotonic()-start)*1000),utc().isoformat()))

    def cooldown(self, scope):
        rows = self.db.execute("""SELECT outcome,checked_at FROM method_attempts WHERE source=? AND scope=? AND method='browser' AND outcome IN ('success','failure')
                                   ORDER BY id DESC LIMIT 2""",(self.source,scope)).fetchall()
        return len(rows)==2 and all(r[0]=="failure" for r in rows) and utc()-dt.datetime.fromisoformat(rows[0][1]) < dt.timedelta(hours=6)


def profile(source, scope):
    b=source.get("browser", {})
    return b.get(scope,{}) if b.get("enabled") is True else {}


def validate(source):
    b=source.get("browser")
    if b is None: return
    if not isinstance(b,dict): raise core.TrackerError("Browser config must be an object")
    if b.get("enabled") is not True: return
    if source["type"]!="html_hybrid" or not all(source.get(x) is True for x in ("authorized","history_authorized","enabled")) or b.get("authorized") is not True:
        raise core.TrackerError("Browser rendering requires explicit collection, history and browser permission")
    for key,low,high,default in (("max_renders_per_cycle",1,5,2),("max_subrequests",0,10,4),("wait_ms",250,5000,1000)):
        n=b.get(key,default)
        if type(n) is not int or not low<=n<=high: raise core.TrackerError("Invalid browser budget: "+key)
    if not any(b.get(scope) for scope in ("product","discovery")):
        raise core.TrackerError("Browser requires a product or discovery rendering profile")
    for scope in ("product","discovery"):
        p=b.get(scope)
        if not p: continue
        if not isinstance(p,dict) or not isinstance(p.get("render_required_xpath"),str) or not p["render_required_xpath"].strip():
            raise core.TrackerError("Browser requires explicit rendering-marker XPath")
        try: etree.XPath(p["render_required_xpath"])
        except etree.XPathError as e: raise core.TrackerError("Invalid rendering marker XPath") from e
    prefixes=b.get("resource_prefixes",[])
    if not isinstance(prefixes,list) or len(prefixes)>10 or any(not isinstance(p,str) or not p.startswith("/") or not p.endswith("/") or p.startswith("//") or "?" in p or "#" in p or ".." in p or p=="/" for p in prefixes):
        raise core.TrackerError("Use explicit same-host resource directory prefixes, not '/'")

def needs_render(doc, p):
    if not p: return False
    try: return bool(doc.xpath(p["render_required_xpath"]))
    except etree.XPathError as e: raise core.TrackerError("Invalid rendering marker") from e


def blocked(doc):
    # Explicit challenge/access signals are terminal; never use rendering to bypass.
    title=" ".join(doc.xpath("//title/text()")).lower()
    if any(x in title for x in ("access denied","verify you are human","just a moment","captcha","request blocked","security check","robot check","sign in","log in","login","too many requests")):
        return True
    return bool(doc.xpath("//input[@type='password'] | //iframe[contains(@src,'captcha')] | //*[@id='captcha' or @id='challenge-form']"))


def render_snapshot(url, raw, source):
    """Run JS on the already approved HTTPS snapshot, with no direct page network.
    Only explicitly configured same-host text asset paths can use the HTTP client.
    """
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError as exc:
        raise core.TrackerError("Install optional browser requirements and Chromium") from exc
    validate(source)
    b=source["browser"]
    if b.get("enabled") is not True: raise core.TrackerError("Browser rendering disabled")
    host=hh.origin(source["origin"])
    max_requests=b.get("max_subrequests",4)
    allowed=b.get("resource_prefixes",[])
    count=0
    fatal=[]
    main_done=False
    try:
        with sync_playwright() as pw:
            # No persistent profile, cookies, user-agent masking or sandbox bypass.
            import os
            kwargs={"headless":True,"chromium_sandbox":True}
            if os.getenv("PARTS_CHROMIUM_PATH"):
                kwargs["executable_path"]=os.environ["PARTS_CHROMIUM_PATH"]
            browser=pw.chromium.launch(**kwargs)
            try:
                ctx=browser.new_context(user_agent=core.AGENT,service_workers="block",accept_downloads=False)
                try:
                    if not hasattr(ctx,"route_web_socket"):
                        raise core.TrackerError("Browser requires WebSocket blocking support")
                    ctx.route_web_socket("**/*",lambda ws: ws.close())
                    def route_handler(route):
                        nonlocal count,main_done
                        req=route.request
                        try:
                            target=hh.clean_url(req.url,host)
                        except core.TrackerError:
                            route.abort();return
                        if req.method!="GET":
                            route.abort();return
                        if req.resource_type=="document":
                            if not main_done and target==url:
                                main_done=True
                                route.fulfill(status=200,headers={"content-type":"text/html; charset=utf-8","content-security-policy":"default-src 'none'; script-src 'self' 'unsafe-inline'; connect-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'self'; form-action 'none'; frame-src 'none'; worker-src 'none'"},body=raw)
                            else: route.abort()
                            return
                        if fatal or req.resource_type not in ("script","xhr","fetch","stylesheet") or not any(urlsplit(target).path.startswith(p) for p in allowed) or count>=max_requests:
                            route.abort();return
                        count+=1
                        try:
                            core.check_robots(target)
                            body,mime=core.request_text(target,{"Accept":"*/*"},return_mime=True)
                            if mime not in ("application/javascript","text/javascript","application/ecmascript","text/ecmascript","application/json","text/plain","text/css","application/ld+json") and not mime.endswith("+json"):
                                route.abort();return
                            route.fulfill(status=200,content_type=mime+"; charset=utf-8",body=body)
                        except HTTPError as exc:
                            if exc.code in (401,403,429): fatal.append("Asset access denied or rate limited")
                            route.abort()
                        except core.TrackerError as exc:
                            fatal.append(str(exc))
                            route.abort()
                    ctx.route("**/*",route_handler)
                    page=ctx.new_page()
                    page.goto(url,wait_until="domcontentloaded",timeout=30000)
                    page.wait_for_timeout(b.get("wait_ms",1000))
                    if fatal: raise core.TrackerError("Browser stopped: "+fatal[0])
                    if page.url!=url: raise core.TrackerError("Browser navigation changed product URL")
                    rendered=page.content()
                    if len(rendered.encode("utf-8"))>core.MAX_BYTES: raise core.TrackerError("Rendered DOM exceeds limit")
                    doc=hh.tree(rendered)
                    if blocked(doc): raise core.TrackerError("Browser encountered access challenge; source paused")
                    return rendered,doc
                finally: ctx.close()
            finally: browser.close()
    except Error as exc:
        raise core.TrackerError("Browser launch/render failed; verify Chromium installation and sandbox support") from exc


class AdaptiveSession(hh.HTMLSession):
    def __init__(self, source, base, memory, renderer=render_snapshot):
        super().__init__(source,base)
        self.memory=memory
        self.renderer=renderer
        self.renders=0
        self.rendered={}
    
    def fetch(self,url):
        start=time.monotonic()
        try:
            raw,doc=super().fetch(url)
            if blocked(doc):
                self.paused=True
                core.COOLDOWNS[self.host]=time.monotonic()+3600
                raise core.TrackerError("Access challenge detected; source paused")
        except Exception:
            self.memory.record("transport","https","failure",start)
            raise
        self.memory.record("transport","https","success",start)
        return raw,doc

    def _fallback(self,url,raw,doc,scope):
        p=profile(self.s,scope)
        if not needs_render(doc,p):
            raise Incomplete("Static fields missing; no authorized JavaScript rendering marker")
        if self.paused or core.COOLDOWNS.get(self.host,0)>time.monotonic():
            raise Skipped("Source paused; browser not attempted")
        if self.memory.cooldown(scope):
            raise Skipped("Browser cooling down after two failures")
        if url in self.rendered: return self.rendered[url]
        if self.renders>=self.s["browser"].get("max_renders_per_cycle",2):
            raise Skipped("Browser page budget exhausted")
        self.renders+=1
        try:
            value=self.renderer(url,raw,self.s)
        except core.TrackerError as exc:
            if "challenge" in str(exc).lower():
                self.paused=True
                core.COOLDOWNS[self.host]=time.monotonic()+3600
            raise
        if blocked(value[1]):
            self.paused=True
            core.COOLDOWNS[self.host]=time.monotonic()+3600
            raise core.TrackerError("Browser access challenge; source paused")
        self.rendered[url]=value
        return value

    def _extract(self,raw,doc,url,category,sku,scope,record=True):
        strategy=self.s.get("strategy","auto")
        attempts=[]
        if strategy in ("auto","jsonld"):
            attempts.append(("jsonld",lambda: hh.jsonld_fields(raw,sku)))
        if strategy in ("auto","xpath"):
            attempts.append(("xpath",lambda: hh.xpath_fields(doc,self.s.get("product_fields",{}),self.s.get("product_defaults",{}))))
        for method,extract in attempts:
            start=time.monotonic()
            try:
                row=extract()
                if row is None: raise Incomplete("No structured data")
                # Explicit contradictory fields are errors, never fallback signals.
                if sku and row.get("sku") and str(row["sku"])!=sku: raise core.TrackerError("Product SKU mismatch")
                if row.get("currency") and row["currency"]!="USD": raise core.TrackerError("Non-USD offer")
                if row.get("condition") and hh.condition(row["condition"])=="unknown": raise core.TrackerError("Unsupported condition")
                if row.get("price") is not None: hh.usd_price(row["price"])
                if not row.get("title") or not row.get("currency") or not row.get("condition") or (sku and not row.get("sku")) or (row.get("price") is None and hh.availability(row.get("availability"),self.s.get("availability_map",{}))!="out_of_stock"):
                    raise Incomplete("Required product fields absent")
                result=self.normalize_fields(row,url,category,sku)
            except Incomplete:
                if record:self.memory.record(scope,method,"incomplete",start)
                continue
            except Exception:
                if record:self.memory.record(scope,method,"failure",start)
                raise
            if record:self.memory.record(scope,method,"success",start)
            return result
        raise Incomplete("Required product fields absent")

    def exact(self,url,category,expected_sku=None):
        url=self.url(url)
        raw,doc=self.fetch(url)
        try:
            return self._extract(raw,doc,url,category,expected_sku,"product")
        except Incomplete:
            if not needs_render(doc,profile(self.s,"product")): raise
        start=time.monotonic()
        try:
            r,d=self._fallback(url,raw,doc,"product")
            result=self._extract(r,d,url,category,expected_sku,"product",record=False)
        except Skipped:
            self.memory.record("product","browser","skipped",start)
            raise
        except Exception:
            self.memory.record("product","browser","failure",start)
            raise
        self.memory.record("product","browser","success",start)
        return result

    def discovery_document(self,url,raw,doc,p):
        cards=doc.xpath(p["cards_xpath"])
        if cards or (p.get("empty_xpath") and doc.xpath(p["empty_xpath"])):
            self.memory.record("discovery","xpath","success",time.monotonic())
            return doc
        self.memory.record("discovery","xpath","incomplete",time.monotonic())
        if not needs_render(doc,profile(self.s,"discovery")): return doc
        start=time.monotonic()
        try:
            _,d=self._fallback(url,raw,doc,"discovery")
            if not d.xpath(p["cards_xpath"]) and not (p.get("empty_xpath") and d.xpath(p["empty_xpath"])):
                raise Incomplete("Rendered catalog still has no results")
        except Skipped:
            self.memory.record("discovery","browser","skipped",start)
            raise
        except Exception:
            self.memory.record("discovery","browser","failure",start)
            raise
        self.memory.record("discovery","browser","success",start)
        return d
