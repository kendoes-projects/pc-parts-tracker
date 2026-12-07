# Local PC Parts Tracker — v0.1

A lightweight, read-only computer parts monitor. It uses Python's standard library, SQLite, a locally generated HTML dashboard, and CSV. No cloud service, AI model, web server, user account, or GPU required. It monitors exact product offers (one watch ID per retailer/variant), not every product across the internet.

## Start on Windows

Install Python 3.10+ and extract this archive. Open PowerShell in the extracted pc-parts-tracker folder.

```powershell
py -3 tracker.py
Start-Process .\data\dashboard.html
py -3 tracker.py --watch
```

The first command runs one poll and exits. The third polls automatically every 30 minutes by default. Ctrl+C stops the watcher. Keep the computer running and awake. For another operating system use `python3 tracker.py`. No pip installation is needed. Refresh the dashboard file manually after a poll.

## Try the offline demo (no internet)

The two product pages in demo/ are deliberately fictional, with realistic JSON-LD structured data. Change the GPU price in demo/gpu.html from 549.99 to 479.99, save it and run the one-poll command again. The terminal should alert for a $70 price drop and that the $500 target is met. For the CPU, change OutOfStock to InStock; a restock alert is generated on transition. Repeated identical successful observations do not repeat price drop/target alerts.

## Add real sources

The shipped watchlist is **offline-only**. No retailer access is enabled by default. Live results require you to obtain a permitted source URL or licensed API endpoint; no API key is bundled. Confirm both automated access and your intended data retention under the provider's terms. Some providers require separate approval even if the data would be publicly visible.

1. Copy a matching item from live-examples.json into watchlist.json and assign a new, unique stable ID.
2. Replace the placeholder URL, name and source. Set the exact model/SKU and target price. Use only an offer for the correct model, variant and condition.
3. Set retention_days (minimum 1) to a period your authorization allows. If less than one day is allowed, or historical price storage is prohibited, do not use this tracker with that source. Set authorized to true only once permission is verified. The bot does not automatically verify contractual rights.
4. For jsonld, inspect the product's HTML for a script with type application/ld+json. The supported schema is a Product object with one explicit Offer containing price, priceCurrency (USD), and availability. If the page includes multiple matching offers, a variant-specific URL and exact SKU are needed, or you need an additional adapter. Remove the sku field only if exactly one Product Offer is present and you have manually confirmed its identity.
5. For json_api, configure dot-separated field paths matching the provider's documentation, including list positions (e.g. data.0.price). The price must be USD dollars, not cents; availability accepts booleans or schema.org-style status strings. API auth is optional and reads a token from an environment variable; set token_header/token_prefix to match provider docs. Omit those token fields for a public documented API. Do not place secrets in URLs. For API credentials, PowerShell: `$env:PARTS_API_TOKEN = "your-token"`. Set token_prefix to an empty string if needed for an X-API-Key header.
6. Run once, check the returned price and stock independently, and only then enable continuous monitoring. Never equate an unknown or inaccessible page with sold-out stock.

Adapter specifics: only HTTPS, no redirects, no browser rendering, no CAPTCHA bypass, no login automation. HTML requests check robots.txt; explicit source permission is still required. Requests are serial, spaced at least three seconds per host, with conservative 15-minute minimum polling and a 20-second request timeout. Access-denied and rate-limit responses trigger at least a one-hour host cooldown (or a longer Retry-After). A restart resets in-memory cooldowns; do not restart to evade them. Source-specific stricter limits still apply. Set the polling interval accordingly. Unknown stock does not trigger alerts. Listings that omit price, multiple offers, non-dollar currencies, or client-rendered-only content are not currently supported.

### Potential provider options to investigate

- Keepa offers an Amazon price-history and tracking API with a subscription. It needs a dedicated adapter because its prices use integer cents and its stock/history fields have specialized semantics. https://keepa.com/api-docs/
- Best Buy has a Products API but its standard developer terms restrict caching to temporary display use for up to 72 hours. It is not enabled for historical tracking here. https://developer.bestbuy.com/legal
- eBay Buy API production use generally requires approval. No eBay adapter is enabled. https://developer.ebay.com/api-docs/buy/static/buy-requirements.html
- For other retailers, prefer their approved feeds, documented APIs, or explicit automated access permission. No unsupported retailer integration is represented as working.

## Docker / Unraid

From the extracted folder on a machine with Docker Compose:

```bash
touch .env
docker compose up -d --build
docker compose logs -f
```

Place API secrets (when needed) in .env and keep it private. The compose config caps the container at 128 MiB RAM and 0.25 CPU; these are configured limits, not benchmark results. It exposes no port. The HTML dashboard and CSV are in the host ./data directory. On Unraid, copy the folder into your appdata share and run the commands there if Compose is available. The directory must be writable by Docker. Stop with `docker compose down`; data remains in ./data. This image build needs network access to pull the base image.

## Storage and tests

- data/prices.sqlite3: local history.
- data/dashboard.html: last successful values, target prices, lowest observed price, recent observations and failed-check indicators.
- data/history.csv: retained records, regenerated every poll.
- Terminal/Docker logs: target, decline and restock alerts. No email/Discord sending is configured.
- Records older than the item's retention_days are pruned each cycle, including when a watch ID is removed from the configuration. This also changes regenerated CSV/HTML. Keep stable IDs when editing targets; use an entirely new ID when changing products. SQLite deletion is logical and backups/logs may retain copies; manage those under source rules too.
- Prices exclude shipping/tax unless your source explicitly includes them. No purchase/checkout functionality.
- The dashboard displays data at last successful observation, not guaranteed live prices.
- `python -m unittest -v` runs offline tests.

## Design

Scheduler -> configured source adapter -> normalized USD cents/availability -> SQLite -> transition alerts + dashboard + CSV.

Only the stock and price collection layer depends on the source, so a later retailer adapter can be added without changing the core database or alerts. Next useful feature: licensed multi-retailer sources and grouping exact part numbers for cross-store comparisons. A local web UI and optional notification channels can follow after the underlying source is verified.
