"""Local computer parts tracker. Python 3.10+, standard library only."""
import argparse
import csv
import datetime as dt
import email.utils
import html
import gzip
import io
from html.parser import HTMLParser
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.robotparser import RobotFileParser

LOG = logging.getLogger("parts")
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


def load_config(path):
    config = json.loads(path.read_text(encoding="utf-8"))
    interval = config.get("interval_minutes", 30)
    if not isinstance(interval, int) or interval < 15:
        raise TrackerError("interval_minutes must be an integer >= 15")
    ids = set()
    for item in config["items"]:
        if not item["id"] or item["id"] in ids:
            raise TrackerError("Every watch item needs a unique, stable ID")
        ids.add(item["id"])
        if item["adapter"] not in ("demo_html", "jsonld", "json_api"):
            raise TrackerError("Unsupported adapter")
        if item["adapter"] != "demo_html" and item.get("authorized") is not True:
            raise TrackerError("Live source requires explicit authorization confirmation")
        retention = item.get("retention_days")
        if not isinstance(retention, int) or retention < 1:
            raise TrackerError("Set retention_days >= 1 according to source permission")
        cents(item["target_price"])
    return config


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS observations (
        id INTEGER PRIMARY KEY, watch_id TEXT NOT NULL, name TEXT NOT NULL,
        source TEXT NOT NULL, checked_at TEXT NOT NULL, price_cents INTEGER NOT NULL,
        availability TEXT NOT NULL, url TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS watch_time ON observations(watch_id, checked_at, id)")
    return db


def money(amount):
    return f"${Decimal(amount) / 100:,.2f}"


def record(db, item, value, now):
    amount, availability = value
    previous = db.execute("SELECT price_cents, availability FROM observations WHERE watch_id=? ORDER BY checked_at DESC,id DESC LIMIT 1", (item["id"],)).fetchone()
    db.execute("INSERT INTO observations(watch_id,name,source,checked_at,price_cents,availability,url) VALUES (?,?,?,?,?,?,?)",
               (item["id"], item["name"], item["source"], now.isoformat(), amount, availability, item.get("product_url", item.get("url", "") if item["adapter"] == "jsonld" else "")))
    target = cents(item["target_price"])
    alerts = []
    if availability == "in_stock":
        if previous is None or previous[1] != "in_stock":
            if previous is not None:
                alerts.append("BACK IN STOCK")
            if amount <= target:
                alerts.append("TARGET MET")
        else:
            if amount < previous[0]:
                alerts.append(f"PRICE DROP {money(previous[0] - amount)}")
            if previous[0] > target >= amount:
                alerts.append("TARGET MET")
    return alerts


def prune(db, items, now):
    # Remove observations for removed sources as well as expired records.
    ids = [item["id"] for item in items]
    if ids:
        db.execute("DELETE FROM observations WHERE watch_id NOT IN (" + ",".join("?" for _ in ids) + ")", ids)
    else:
        db.execute("DELETE FROM observations")
    for item in items:
        cutoff = (now - dt.timedelta(days=item["retention_days"])).isoformat()
        db.execute("DELETE FROM observations WHERE watch_id=? AND checked_at < ?", (item["id"], cutoff))
    db.commit()


def report(db, items, failures, folder):
    folder.mkdir(parents=True, exist_ok=True)
    records = db.execute("SELECT watch_id,name,source,checked_at,price_cents,availability,url FROM observations ORDER BY checked_at DESC,id DESC").fetchall()
    # CSV is regenerated, so deleted/expired observations are not retained here.
    with (folder / "history.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["watch_id","name","source","checked_at_utc","price_usd","availability","url"])
        for row in records:
            writer.writerow([*row[:4], f"{Decimal(row[4])/100:.2f}", *row[5:]])
    esc = lambda value: html.escape(str(value), quote=True)
    def link(url):
        return f'<a href="{esc(url)}">Product</a>' if urlsplit(url).scheme == "https" else ""
    rows = []
    for item in items:
        data = [r for r in records if r[0] == item["id"]]
        latest = data[0] if data else None
        status = "Check failed; last known value" if item["id"] in failures else "Checked"
        if latest is None:
            status = "No observation"
        rows.append("<tr>" + "".join(f"<td>{v}</td>" for v in [
            esc(item["name"]), esc(item["source"]), money(latest[4]) if latest else "—",
            esc(latest[5]) if latest else "—", money(cents(item["target_price"])),
            money(min(r[4] for r in data)) if data else "—", esc(latest[3]) if latest else "—",
            esc(status), link(latest[6]) if latest else ""]) + "</tr>")
    hist = "".join("<tr>" + "".join(f"<td>{v}</td>" for v in [esc(r[1]),esc(r[2]),esc(r[3]),money(r[4]),esc(r[5])]) + "</tr>" for r in records[:200])
    document = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Local Parts Tracker</title><style>body{font:16px system-ui;background:#101820;color:#e7edf3;max-width:1250px;margin:30px auto;padding:0 16px}h1{margin-bottom:5px}a{color:#7fd3ff}.scroll{overflow:auto;border:1px solid #34475a;border-radius:10px}table{border-collapse:collapse;width:100%;white-space:nowrap}td,th{padding:12px;text-align:left;border-bottom:1px solid #34475a}th{background:#202e3b;color:#a9c4db}small,p{color:#afbccb}</style>
<h1>Local Parts Tracker</h1><p>Local snapshot • USD before shipping and tax • timestamps in UTC • refresh this file after each poll</p>
<h2>Watchlist</h2><div class="scroll"><table><thead><tr><th>Part</th><th>Source</th><th>Price</th><th>Availability</th><th>Target</th><th>Observed low</th><th>Checked UTC</th><th>Status</th><th>Link</th></tr></thead><tbody>""" + "".join(rows) + """</tbody></table></div>
<h2>Recent observations</h2><p>Latest 200; <a href="history.csv">export all retained observations as CSV</a>. Demo data is fictional.</p>
<div class="scroll"><table><thead><tr><th>Part</th><th>Source</th><th>Checked UTC</th><th>Price</th><th>Availability</th></tr></thead><tbody>""" + hist + "</tbody></table></div></html>"
    (folder / "dashboard.html").write_text(document, encoding="utf-8")


def run_cycle(db, config, base, folder):
    items = config["items"]
    now = dt.datetime.now(UTC)
    prune(db, items, now)
    failures = set()
    for item in items:
        try:
            value = fetch(item, base)
            alerts = record(db, item, value, dt.datetime.now(UTC))
            db.commit()
            LOG.info("%s | %s | %s | %s", item["name"], item["source"], money(value[0]), value[1])
            for message in alerts:
                LOG.warning("ALERT: %s | %s", item["name"], message)
        except HTTPError as exc:
            failures.add(item["id"])
            LOG.warning("%s: HTTP %s (no fabricated price)", item["name"], exc.code)
        except (TrackerError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            failures.add(item["id"])
            # No raw URLs, response bodies or credentials in logs.
            LOG.warning("%s: %s", item["name"], str(exc) if isinstance(exc, TrackerError) else type(exc).__name__)
    report(db, items, failures, folder)
    return len(failures)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--config", type=Path, default=Path("watchlist.json"))
    args.add_argument("--data", type=Path, default=Path("data"))
    args.add_argument("--watch", action="store_true", help="Poll continuously; default is one cycle")
    opts = args.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db = connect(opts.data / "prices.sqlite3")
    try:
        while True:
            config = load_config(opts.config)
            failures = run_cycle(db, config, opts.config.resolve().parent, opts.data)
            if not opts.watch:
                return 1 if failures else 0
            time.sleep(config["interval_minutes"] * 60)
    except KeyboardInterrupt:
        LOG.info("Stopped")
        return 0
    except (TrackerError, OSError, ValueError, KeyError) as exc:
        LOG.error("Configuration error: %s", str(exc) if isinstance(exc, TrackerError) else type(exc).__name__)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
