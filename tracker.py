"""Local computer parts tracker. Python 3.10+, standard library only."""
import datetime as dt
import email.utils
import gzip
from html.parser import HTMLParser
import json
import os
import time
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser

AGENT = "LocalPartsTracker/1.0"
MAX_BYTES = 5 * 1024 * 1024
UTC = dt.timezone.utc


class TrackerError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(NoRedirect())
COOLDOWNS = {}
LAST_REQUEST = {}
ROBOTS = {}


def request_text(url, headers=None, payload=None, *, return_mime=False):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise TrackerError("Live sources must use an HTTPS URL without inline credentials")
    host = parts.netloc.lower()
    now = time.monotonic()
    if COOLDOWNS.get(host, 0) > now:
        raise TrackerError("Source is cooling down after a rate limit or access block")
    wait = LAST_REQUEST.get(host, 0) + 3 - now
    if wait > 0:
        time.sleep(wait)
    LAST_REQUEST[host] = time.monotonic()
    try:
        with OPENER.open(Request(url, data=payload, headers={"User-Agent": AGENT, "Accept-Encoding": "gzip", **(headers or {})}), timeout=20) as response:
            raw = (gzip.GzipFile(fileobj=response).read(MAX_BYTES + 1) if response.headers.get("Content-Encoding", "").lower() == "gzip" else response.read(MAX_BYTES + 1))
            if len(raw) > MAX_BYTES:
                raise TrackerError("Response exceeds 5 MB limit")
            value=raw.decode(response.headers.get_content_charset() or "utf-8", errors="replace")
            return (value,response.headers.get_content_type()) if return_mime else value
    except HTTPError as exc:
        if exc.code in (401, 403, 429):
            delay = 3600
            try:
                retry = exc.headers.get("Retry-After", "")
                delay = max(delay, int(retry))
            except ValueError:
                try:
                    delay = max(delay, (email.utils.parsedate_to_datetime(retry) - dt.datetime.now(UTC)).total_seconds())
                except (ValueError, TypeError, OverflowError):
                    pass
            COOLDOWNS[host] = time.monotonic() + delay
        raise
    except URLError as exc:
        raise TrackerError("Network request failed") from exc


def check_robots(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise TrackerError("Live sources must use HTTPS without inline credentials")
    root = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    cached = ROBOTS.get(root)
    if not cached or time.monotonic() - cached[0] > 3600:
        parser = RobotFileParser()
        try:
            parser.parse(request_text(root).splitlines())
        except HTTPError as exc:
            if exc.code not in (404, 410):
                raise TrackerError("Could not verify crawler directives") from exc
            parser.parse(["User-agent: *", "Disallow:"])
        cached = (time.monotonic(), parser)
        ROBOTS[root] = cached
    parser = cached[1]
    if not parser.can_fetch(AGENT, url):
        raise TrackerError("robots.txt disallows this URL")
    delay = parser.crawl_delay(AGENT) or parser.crawl_delay("*") or 0
    rate = parser.request_rate(AGENT) or parser.request_rate("*")
    if rate:
        delay = max(delay, rate.seconds / rate.requests)
    wait = LAST_REQUEST.get(parts.netloc.lower(), 0) + delay - time.monotonic()
    if wait > 0:
        time.sleep(wait)


class StructuredHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.active = False
        self.blocks = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type", "").split(";")[0].strip().lower() == "application/ld+json":
            self.active = True
            self.blocks.append("")

    def handle_data(self, data):
        if self.active:
            self.blocks[-1] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False


def nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from nodes(child)


def has_type(node, name):
    kinds = node.get("@type", [])
    if isinstance(kinds, str):
        kinds = [kinds]
    return any(str(k).rstrip("/").split("/")[-1] == name for k in kinds)


def cents(value):
    if isinstance(value, bool):
        raise TrackerError("Invalid price")
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > 1000000:
            raise ValueError
        amount = number * 100
        if amount != amount.to_integral_value():
            raise ValueError
        return int(amount)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise TrackerError("Price must be a nonnegative decimal with up to two decimal places") from exc


def stock(value):
    if isinstance(value, bool):
        return "in_stock" if value else "out_of_stock"
    key = str(value).rstrip("/").split("/")[-1].lower().replace("_", "").replace(" ", "")
    return {
        "instock": "in_stock", "outofstock": "out_of_stock", "soldout": "out_of_stock",
        "discontinued": "out_of_stock", "preorder": "preorder", "backorder": "backorder",
        "limitedavailability": "in_stock",
    }.get(key, "unknown")


def observation(price, currency, availability):
    if currency != "USD":
        raise TrackerError("Only explicit USD prices are supported in this version")
    return cents(price), stock(availability)


def parse_product(source, expected_sku=None):
    parser = StructuredHTML()
    parser.feed(source)
    candidates = []
    for raw in parser.blocks:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for product in nodes(obj):
            if not has_type(product, "Product"):
                continue
            if expected_sku is not None and str(product.get("sku")) != str(expected_sku):
                continue
            offers = product.get("offers", [])
            if isinstance(offers, dict):
                offers = [offers]
            for offer in offers:
                if isinstance(offer, dict) and has_type(offer, "Offer") and "price" in offer:
                    candidates.append(offer)
    if len(candidates) != 1:
        raise TrackerError("Expected exactly one matching Product Offer; specify SKU or use a variant-specific page")
    offer = candidates[0]
    return observation(offer.get("price"), offer.get("priceCurrency"), offer.get("availability"))


def lookup(obj, path):
    for piece in path.split("."):
        obj = obj[int(piece)] if isinstance(obj, list) else obj[piece]
    return obj


def fetch(item, base):
    mode = item["adapter"]
    if mode == "demo_html":
        return parse_product((base / item["file"]).read_text(encoding="utf-8"), item.get("sku"))
    url = item["url"]
    if mode == "jsonld":
        check_robots(url)
        return parse_product(request_text(url), item.get("sku"))
    if mode == "json_api":
        headers = {"Accept": "application/json"}
        if item.get("token_env"):
            token = os.getenv(item["token_env"])
            if not token:
                raise TrackerError("API token environment variable is missing")
            headers[item.get("token_header", "Authorization")] = item.get("token_prefix", "Bearer ") + token
        data = json.loads(request_text(url, headers))
        fields = item["fields"]
        return observation(lookup(data, fields["price"]), lookup(data, fields["currency"]), lookup(data, fields["availability"]))
    raise TrackerError("Unknown adapter")


def money(amount):
    return f"${Decimal(amount) / 100:,.2f}"

