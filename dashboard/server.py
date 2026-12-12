"""Read-only PC Parts Tracker dashboard. No third-party Python packages."""
import base64
import hmac
import json
import os
import sqlite3
import secrets
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("TRACKER_DB", "/data/prices-v4.sqlite3"))
CONFIG = Path(os.getenv("TRACKER_CONFIG", "/app/config-v4.json"))
DIST = (ROOT / "dist").resolve()  # built by dashboard-ui (npm run build)
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".woff2": "font/woff2", ".png": "image/png"}


def static_file(path):
    """Return (file, content type) for "/" and /assets/* inside DIST, else None."""
    if path == "/":
        rel = "index.html"
    elif path.startswith("/assets/"):
        rel = path[1:]
    else:
        return None
    target = (DIST / rel).resolve()
    if not target.is_relative_to(DIST) or not target.is_file():
        return None
    return target, TYPES.get(target.suffix, "application/octet-stream")


def connect():
    db = sqlite3.connect(DB.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return db


def rows(db, sql, params=()):
    return [dict(row) for row in db.execute(sql, params)]


def config_summary():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    return {
        "sources": [{k: s.get(k) for k in ("id", "type", "enabled")} for s in cfg["sources"]],
        "watches": [{k: w.get(k) for k in ("id", "name", "source", "product_id", "category", "condition", "target_price")} for w in cfg["watches"]],
        "watch_minutes": cfg.get("watch_minutes", 30),
        "discovery_minutes": cfg.get("discovery_minutes", 360),
    }


def overview():
    result = config_summary()
    result.update(watch_state=[], offers=[], alerts=[], methods=[], counts={}, ready=False)
    if not DB.is_file():
        return result
    with closing(connect()) as db:
        db.execute("BEGIN")
        result.update(
            ready=True,
            watch_state=rows(db, "SELECT * FROM watch_state ORDER BY watch_id LIMIT 1000"),
            offers=rows(db, """SELECT o.*, EXISTS(SELECT 1 FROM discovery_hits d
                      WHERE d.source=o.source AND d.product_id=o.product_id AND d.condition=o.condition) AS discovered
                      FROM current_offers o ORDER BY o.checked_at DESC LIMIT 1000"""),
            alerts=rows(db, "SELECT source, product_id, watch_id, checked_at, message FROM alerts ORDER BY id DESC LIMIT 100"),
            methods=rows(db, """SELECT source,scope,method,outcome,COUNT(*) AS attempts,
                        ROUND(AVG(elapsed_ms)) AS avg_ms FROM method_attempts
                        GROUP BY source,scope,method,outcome ORDER BY source,scope,method,outcome LIMIT 1000"""),
            counts=dict(db.execute("""SELECT COUNT(*) AS offers,
                       COALESCE(SUM(stock='in_stock'),0) AS in_stock,
                       (SELECT COUNT(*) FROM alerts) AS alerts,
                       (SELECT COUNT(*) FROM samples) AS samples FROM current_offers""").fetchone()))
    return result


def history(query):
    p = parse_qs(query, max_num_fields=6)
    args = []
    for key in ("source", "product_id", "condition"):
        values = p.get(key, [])
        if len(values) != 1 or not values[0] or len(values[0]) > 2048:
            raise ValueError("Invalid listing key")
        args.append(values[0])
    if not DB.is_file():
        return []
    with closing(connect()) as db:
        return list(reversed(rows(db, """SELECT observed_at,cents,stock FROM samples
            WHERE source=? AND product_id=? AND condition=? AND cents IS NOT NULL
            ORDER BY observed_at DESC,id DESC LIMIT 365""", args)))


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # Drop idle connections so a silent client cannot hold a thread.

    def log_message(self, fmt, *args):
        # No auth headers, query strings or product URLs in access logs.
        pass

    def respond(self, status, body, content_type, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, payload):
        self.respond(status, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def authorized(self):
        value = self.headers.get("Authorization", "")
        expected = "Basic " + base64.b64encode(("tracker:" + self.server.password).encode()).decode()
        return hmac.compare_digest(value.encode(), expected.encode())

    def do_GET(self):
        if not self.authorized():
            self.respond(401, b"Authentication required", "text/plain", {"WWW-Authenticate": 'Basic realm="Parts Tracker", charset="UTF-8"'})
            return
        url = urlsplit(self.path)
        try:
            hit = static_file(url.path)
            if hit:
                self.respond(200, hit[0].read_bytes(), hit[1])
            elif url.path == "/api/overview":
                self.json(200, overview())
            elif url.path == "/api/settings" and getattr(self.server,"editable",False):
                from dashboard import editor
                self.json(200, dict(editor.get_settings(CONFIG), csrf=self.server.csrf))
            elif url.path == "/api/history":
                self.json(200, history(url.query))
            else:
                self.json(404, {"error": "Not found"})
        except ValueError:
            self.json(400, {"error": "Invalid request or configuration"})
        except (sqlite3.Error, OSError, KeyError):
            self.json(503, {"error": "Tracker data temporarily unavailable; refresh after a scan"})

    def do_POST(self):
        if not getattr(self.server,"editable",False):
            self.json(405,{"error":"Read-only dashboard"}); return
        if not self.authorized():
            self.json(401,{"error":"Authentication required"}); return
        origin=self.headers.get("Origin","")
        if not origin or urlsplit(origin).netloc!=self.headers.get("Host") or urlsplit(origin).scheme not in ("http","https") or not hmac.compare_digest(self.headers.get("X-Tracker-CSRF", ""),self.server.csrf):
            self.json(403,{"error":"Same-origin request and session token required"}); return
        try:
            if self.headers.get_content_type()!="application/json": raise ValueError("JSON required")
            n=int(self.headers.get("Content-Length",0))
            if not 0<n<=512*1024: raise ValueError("Invalid request size")
            payload=json.loads(self.rfile.read(n))
            from dashboard import editor
            import local_settings
            if self.path=="/api/settings": result=editor.save(CONFIG,payload)
            elif self.path=="/api/credentials": result=editor.save_credentials(CONFIG,payload)
            elif self.path=="/api/scan":
                with editor.LOCK: result={"requested_at":local_settings.request_scan(CONFIG.parent)}
            else: self.json(404,{"error":"Not found"}); return
            self.json(200,result)
        except Exception as exc:
            # Avoid echoing credentials, URLs or arbitrary provider errors.
            import tracker
            if isinstance(exc,tracker.TrackerError): message="Configuration validation failed. Check fields and authorization flags."
            elif isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError): message=str(exc) if self.path!="/api/credentials" else "Invalid credentials request."
            else: message="Invalid or unavailable settings; no change requested."
            self.json(400,{"error":message[:300]})


def configured_port():
    try:
        port = int(os.environ["DASHBOARD_PORT"])
    except (KeyError, ValueError):
        raise SystemExit("Set DASHBOARD_PORT in your private deployment settings")
    if not 1024 <= port <= 65535:
        raise SystemExit("DASHBOARD_PORT must be an unprivileged TCP port")
    return port


def main():
    password = os.getenv("DASHBOARD_PASSWORD", "")
    if len(password) < 16:
        raise SystemExit("Set DASHBOARD_PASSWORD to a unique password of at least 16 characters")
    with ThreadingHTTPServer(("0.0.0.0", configured_port()), Handler) as server:
        server.password = password
        server.editable = os.getenv("TRACKER_EDITABLE")=="1"
        server.csrf = secrets.token_urlsafe(32)
        print("Dashboard listening on configured port", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
