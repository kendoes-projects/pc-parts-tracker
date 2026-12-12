"""Bounded HTTPS + JSON-LD/XPath crawler. No external API keys required for permitted HTML sources."""
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, urljoin, quote_plus

from lxml import html, etree
import tracker as core

LOG = logging.getLogger("parts-html")
HTML_TYPES = ("html_hybrid", "demo_html")
MAX_PAGES = 5
MAX_CYCLE_PAGES = 40


def origin(url):
    try:
        p = urlsplit(url)
        if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (None,443):
            raise ValueError
        return p.hostname.lower()
    except (ValueError, AttributeError, TypeError):
        raise core.TrackerError("Only approved HTTPS host URLs are allowed")


def clean_url(url, host, relative_to=None):
    absolute = urljoin(relative_to, url) if relative_to else url
    if origin(absolute) != host:
        raise core.TrackerError("Cross-host/cross-scheme link refused")
    p = urlsplit(absolute)
    return urlunsplit(("https", host, p.path or "/", p.query, ""))


CHALLENGE_TITLES = ("access denied", "verify you are human", "just a moment", "captcha", "request blocked", "security check", "robot check", "too many requests")


def challenge(doc):
    # Explicit access-block signals only; a login form is not a block.
    title = " ".join(doc.xpath("//title/text()")).lower()
    return any(x in title for x in CHALLENGE_TITLES) or bool(doc.xpath("//iframe[contains(@src,'captcha')] | //*[@id='captcha' or @id='challenge-form']"))


def tree(markup):
    if not isinstance(markup,str) or len(markup.encode("utf-8")) > core.MAX_BYTES:
        raise core.TrackerError("HTML exceeds size limit")
    try:
        doc = html.fromstring(markup, parser=html.HTMLParser(no_network=True, recover=True))
    except (etree.ParserError, ValueError) as exc:
        raise core.TrackerError("Unparseable HTML") from exc
    if challenge(doc):
        raise core.TrackerError("Access challenge detected; source paused")
    return doc


def get(node, expression, required=False):
    if not expression:
        if required:
            raise core.TrackerError("Missing required XPath rule")
        return None
    try:
        result = node.xpath(expression)
    except etree.XPathError as exc:
        raise core.TrackerError("Invalid XPath rule") from exc
    if not isinstance(result,list):
        result = [result]
    texts = []
    for value in result:
        if isinstance(value,etree._Element):
            value = " ".join(value.itertext())
        if isinstance(value,(str,int,float)) and not isinstance(value,bool):
            value = " ".join(str(value).split())
            if value:
                texts.append(value)
    if len(set(texts)) > 1:
        raise core.TrackerError("Ambiguous field: XPath returned conflicting values")
    if not texts and required:
        raise core.TrackerError("Required HTML field missing")
    return texts[0] if texts else None


def usd_price(raw):
    if raw is None:
        return None
    text = str(raw).strip()
    m = re.fullmatch(r"(?:USD\s*)?\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?",text,re.I)
    if not m:
        raise core.TrackerError("Ambiguous or unsupported price format (requires one USD amount)")
    amount = m.group(1).replace(",","") + "." + (m.group(2) or "0")
    core.cents(amount)
    return amount


def condition(raw):
    if not raw:
        return "unknown"
    text = str(raw).rstrip("/").split("/")[-1].lower()
    return {"newcondition":"new","new":"new","usedcondition":"used","used":"used",
            "refurbishedcondition":"refurbished","refurbished":"refurbished",
            "open box":"open_box","open_box":"open_box","open-box":"open_box"}.get(text,"unknown")


def availability(raw, mapping):
    if raw is None:
        return "unknown"
    text = str(raw).strip()
    return mapping.get(text.lower(), core.stock(text))


def product_nodes(markup):
    parser = core.StructuredHTML()
    parser.feed(markup)
    items=[]
    for block in parser.blocks:
        try: value=json.loads(block)
        except json.JSONDecodeError: continue
        items.extend(node for node in core.nodes(value) if core.has_type(node,"Product"))
    return items


def jsonld_fields(markup, expected_sku=None):
    items = product_nodes(markup)
    if not items:
        return None
    if expected_sku:
        items = [p for p in items if str(p.get("sku","")) == expected_sku]
        if not items:
            raise core.TrackerError("Structured product SKU does not match watch")
    if len(items) != 1:
        raise core.TrackerError("Ambiguous structured Product objects")
    p=items[0]
    offers=p.get("offers")
    if isinstance(offers,dict): offers=[offers]
    if not offers:
        return None
    if not isinstance(offers,list) or len(offers)!=1 or not isinstance(offers[0],dict):
        raise core.TrackerError("Ambiguous structured offers")
    o=offers[0]
    if not core.has_type(o,"Offer"):
        raise core.TrackerError("Structured offer is not an exact single Offer")
    row=dict(title=p.get("name"), sku=p.get("sku"), price=o.get("price"),
             currency=o.get("priceCurrency"), availability=o.get("availability"),
             condition=o.get("itemCondition") or p.get("itemCondition"),
             gtin=p.get("gtin14") or p.get("gtin13") or p.get("gtin12") or p.get("gtin8") or p.get("gtin"))
    if row["currency"] not in (None,"USD"):
        raise core.TrackerError("Non-USD structured offer")
    # With no price, this may be an out-of-stock offer; allow selector fallback only when
    # required price/currency/title or condition fields are missing, not when ambiguous.
    if not row["title"] or not row["currency"] or not row["condition"] or (row["price"] is None and core.stock(row["availability"])!="out_of_stock"):
        return None
    return row


def xpath_fields(node, selectors, defaults):
    # Never override extracted values with defaults.
    row=dict(defaults)
    for field, expr in selectors.items():
        value=get(node,expr)
        if value is not None:
            row[field]=value
    return row


class HTMLSession:
    def __init__(self, source, base):
        self.s=source
        self.base=Path(base)
        self.host=origin(source["origin"])
        self.cache={}
        self.count=0
        self.max_pages=source.get("max_cycle_pages",20)
        self.paused=False

    def url(self,url, relative_to=None):
        return clean_url(url,self.host,relative_to)

    def fetch(self,url):
        url=self.url(url)
        if self.paused:
            raise core.TrackerError("HTML source paused for this cycle")
        if url in self.cache:
            return self.cache[url]
        if self.count>=self.max_pages:
            raise core.TrackerError("HTML per-source page budget exhausted")
        self.count+=1
        if self.s["type"]=="demo_html":
            name=self.s["fixtures"].get(url)
            if not name:
                raise core.TrackerError("No local fixture for demo URL")
            p=self.base/name
            if p.stat().st_size>core.MAX_BYTES:
                raise core.TrackerError("Fixture too large")
            raw=p.read_text(encoding="utf-8")
        else:
            # Same HTTPS host + robots authorization + bounded HTTP request.
            core.check_robots(url)
            raw=core.request_text(url,{"Accept":"text/html,application/xhtml+xml"})
        try:
            doc=tree(raw)
        except core.TrackerError as exc:
            if "challenge" in str(exc).lower():
                self.paused=True
                if self.s["type"]!="demo_html":
                    core.COOLDOWNS[urlsplit(url).netloc.lower()]=time.monotonic()+3600
            raise
        # Keep small cache only to prevent redundant requests and stay within RAM limit.
        if len(self.cache)>=4:
            self.cache.pop(next(iter(self.cache)))
        self.cache[url]=(raw,doc)
        return raw,doc

    def normalize_fields(self,row,url,category,expected_sku=None):
        if expected_sku and str(row.get("sku") or "")!=expected_sku:
            raise core.TrackerError("Product SKU mismatch or missing SKU")
        currency=row.get("currency")
        if currency!="USD":
            raise core.TrackerError("HTML offer must have verified USD currency")
        cond=condition(row.get("condition"))
        if cond=="unknown":
            raise core.TrackerError("HTML offer condition cannot be verified")
        stock=availability(row.get("availability"),self.s.get("availability_map",{}))
        price=usd_price(row.get("price"))
        if price is None and stock!="out_of_stock":
            raise core.TrackerError("No unambiguous price observed")
        if not row.get("title"):
            raise core.TrackerError("Product title missing")
        return dict(id=url,title=str(row["title"]),category=category,condition=cond,
                    availability=stock,price=price,currency=currency,url=url,
                    gtin=row.get("gtin"),shipping_included=row.get("shipping_included",False))

    def exact(self,url,category,expected_sku=None):
        url=self.url(url)
        raw,doc=self.fetch(url)
        strategy=self.s.get("strategy","auto")
        row=None
        if strategy in ("auto","jsonld"):
            row=jsonld_fields(raw,expected_sku)
        if row is None and strategy in ("auto","xpath"):
            row=xpath_fields(doc,self.s.get("product_fields",{}),self.s.get("product_defaults",{}))
        if row is None:
            raise core.TrackerError("No usable structured Product offer")
        return self.normalize_fields(row,url,category,expected_sku)

    def discovery_document(self,url,raw,doc,profile):
        return doc

    def search(self,query):
        profile=self.s.get("discovery")
        if not profile:
            raise core.TrackerError("No discovery profile configured")
        start=profile["search_url"].replace("{query}",quote_plus(query["terms"][0]))
        current=self.url(start)
        seen=set()
        products={}
        conflicts=set()
        for _ in range(profile.get("max_pages",2)):
            if current in seen:
                raise core.TrackerError("Pagination loop detected")
            seen.add(current)
            raw,doc=self.fetch(current)
            doc=self.discovery_document(current,raw,doc,profile)
            try:
                cards=doc.xpath(profile["cards_xpath"])
            except etree.XPathError as exc:
                raise core.TrackerError("Invalid cards XPath") from exc
            if not isinstance(cards,list) or not all(isinstance(card,etree._Element) for card in cards):
                raise core.TrackerError("Cards XPath must select elements")
            if not cards:
                empty_xpath=profile.get("empty_xpath")
                if empty_xpath and doc.xpath(empty_xpath):
                    break
                raise core.TrackerError("No product cards found; profile may have changed")
            if len(cards)>profile.get("max_cards_per_page",50):
                raise core.TrackerError("Page exceeds configured product-card budget")
            bad=0
            for card in cards:
                try:
                    row=xpath_fields(card,profile["fields"],profile.get("defaults",{}))
                    url=self.url(row["url"],current)
                    normalized=self.normalize_fields(row,url,query["category"])
                    key=(normalized["id"],normalized["condition"])
                    prior=products.get(key)
                    if prior and prior!=normalized:
                        conflicts.add(key)
                    products[key]=normalized
                except (core.TrackerError, KeyError, ValueError, TypeError):
                    bad+=1
            if bad==len(cards):
                raise core.TrackerError("All product cards failed validation")
            if bad:
                LOG.warning("%s: skipped %s malformed product cards",self.s["id"],bad)
            next_link=get(doc,profile.get("next_xpath"))
            if not next_link:
                break
            current=self.url(next_link,current)
        return [row for key,row in products.items() if key not in conflicts]


def validate_profile(s):
    origin(s["origin"])
    if s.get("strategy","auto") not in ("auto","jsonld","xpath"):
        raise core.TrackerError("Invalid HTML extraction strategy")
    budget=s.get("max_cycle_pages",20)
    if type(budget) is not int or not 1<=budget<=MAX_CYCLE_PAGES:
        raise core.TrackerError("HTML max_cycle_pages must be between 1 and 40")
    p=s.get("discovery")
    if p:
        if not 1<=p.get("max_pages",2)<=MAX_PAGES or not 1<=p.get("max_cards_per_page",50)<=100:
            raise core.TrackerError("HTML discovery page/card limit invalid")
        clean_url(p["search_url"].replace("{query}","test"),origin(s["origin"]))
        if not p.get("cards_xpath") or not p.get("fields",{}).get("url"):
            raise core.TrackerError("HTML discovery requires cards and URL XPath")
    if s["type"]=="demo_html" and not s.get("fixtures"):
        raise core.TrackerError("Demo HTML source requires fixtures")
