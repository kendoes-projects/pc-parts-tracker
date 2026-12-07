# PC Parts Tracker v2.0 — local-first

## What is new

- Exact watchlist: one listing per watch ID, source, unique listing ID and condition; alerts for price decrease, target crossing and verified restock.
- Discovery: 9 configurable hardware categories, keyword/exclusion, condition and budget filters. Alerts for locally observed price drops (default 10%) and first observation within configured maximum price.
- Keepa/Amazon: exact ASIN or standard amazon.com product URL, and keyword discovery via documented Keepa API. Paid plan required.
- eBay Browse: exact REST item ID including variation, and fixed-price keyword search; cached application OAuth tokens. Requires approved production access and authorized price retention.
- Generic authorized CSV/JSON catalog feeds, local or remote HTTPS; direct JSON-LD or mapped JSON endpoint watches. These permit additional retailers without writing a custom parser.
- Conservative comparisons by validated GTIN-14 (UPC/EAN normalized), condition and shipping basis, not fuzzy title match. Cross-retailer comparison must be permitted by each source.
- SQLite history, static HTML dashboard with exact watches, discovery candidates, comparisons, alerts, and source health; CSV export.
- Scheduled exact watch checks and slower discovery checks. No GPU or AI model.
- GitHub Actions offline tests; no GitHub connection/push performed.

Version 1 is preserved in tracker.py, watchlist.json and test_tracker.py. **Version 2 uses a separate database** prices-v2.sqlite3; v1 history is not migrated or overwritten. Run the v1 command if you want to access the old history. Use a new directory for v2 or back up your v1 data before upgrading.

## Quick start (Windows)

Extract the archive and open PowerShell within pc-parts-tracker-v2.

    py -3 parts_v2.py once
    Start-Process .\data\dashboard-v2.html
    py -3 parts_v2.py watch

No pip install necessary; Python 3.10+. Ctrl+C stops the process. Default watches poll every 30 minutes; discovery every six hours. Refresh the local dashboard after each check. Linux uses python3 instead of py -3. The bundled data are fictional and work completely offline; no retailer price is bundled as live.

## Tracking a specific product

First try adding a demo item. Existing demo watches include both stores for the GPU and one processor.

    py -3 parts_v2.py add-watch --id memory-a --name "32GB DDR5" --source demo-a --product-id a-RAM --category RAM --target-price 80
    py -3 parts_v2.py once

For live configuration, make a private copy:

    Copy-Item config-v2.json config-local.json

Add an exact Amazon ASIN (replace the placeholder ID with the desired ten-character ASIN; source must be enabled before collection):

    py -3 parts_v2.py --config config-local.json add-watch --id my-gpu --name "My graphics card" --source amazon-keepa --product-id YOUR_ASIN --category GPUs --target-price 500

Alternatively provide a standard US Amazon URL with /dp/ASIN or /gp/product/ASIN in the path instead of --product-id:

    py -3 parts_v2.py --config config-local.json add-watch --id my-gpu --name "My graphics card" --source amazon-keepa --url "https://www.amazon.com/dp/YOUR_REAL_ASIN" --category GPUs --target-price 500

Use ONE of those commands with a real ASIN/URL, not both with the same watch ID. For eBay use the Browse REST ID (e.g. v1|123456789|0; illustrative only). Discovery dashboard includes IDs for copying. Exact eBay URL-to-variation resolution is not implemented. For feed-backed sources use the catalog row's listing ID. For authorized pages/API endpoints, use --url, --sku if supported, optional --gtin for a verified identifier, and choose the appropriate configured source. The direct page/API adapter relies on you verifying the exact product variant and condition; it does not infer condition from website data.

Valid conditions: new, used, refurbished, open_box, unknown. Keepa supports new, used, refurbished. Do not compare an open-box item with a new one. One watch ID per retailer/condition; add another watch for the same product at another retailer. Exact matching across stores requires verified GTIN and comparable shipping treatment. Not all graphics card listings share a GTIN (different brands/variants are distinct). Discovery results are candidate offers, not guarantees of authenticity or bargains.

Run the live configuration with:

    py -3 parts_v2.py --config config-local.json once
    py -3 parts_v2.py --config config-local.json watch

## Enabling live sources

All external sources are disabled in config-v2.json. No credentials, authorization or live network access is bundled. Before enabling a source confirm the provider authorizes automated collection, caching/historical price tracking, display and the intended personal/private use. The config requires enabled, authorized and history_authorized to be true for non-demo sources. Set retention_hours to a duration your agreement allows (1–8760); do not use this history-based engine if history storage is prohibited. These switches are an acknowledgement, not permission granted by the program. comparison_authorized is additionally required for cross-provider comparisons. Do not use it if terms restrict comparisons or resorting.

### Amazon via Keepa (paid)

Register at https://keepa.com/api and read https://keepa.com/api-docs/ and https://keepa.com/api-docs/product-search.html. Set KEEPA_API_KEY in your local environment. Enable source amazon-keepa after reviewing your agreement and retention rights. Example PowerShell (use your real credential locally):

    $env:KEEPA_API_KEY = "YOUR_REAL_KEY"

Both exact /product and keyword /search use domain=1, stats=90, history=0 and update=24 to reduce request cost/size. Exact lookups use one ASIN; keyword searches request up to 20 results for the first query term. Keepa reports cached observations and provider timestamps. The engine marks stale data after 24 hours and does not trigger alerts from stale data. It reads NEW, USED and REFURBISHED price series; negative -1 is out of stock, other negative values unknown. Prices are integer cents. According to Keepa's product docs, those price types reflect landing price (including shipping) for entries from Feb 23, 2026 onward; no tax guarantee. See https://keepa.com/api-docs/product-object.html. Do not treat old observations as live checkout prices.

Keepa keyword search costs 10 tokens per query plus optional costs. Nine discovery queries every 6 hours are 90 base tokens per cycle (360/day at four cycles), exact polling is additional; confirm your plan and quota. Rate-limit responses pause that host for at least one hour and honor longer Retry-After. No automated purchases.

### eBay

Register https://developer.ebay.com/ and follow https://developer.ebay.com/api-docs/buy/static/buy-requirements.html. Production Buy API access can require approvals; having a developer key is not sufficient. Read https://developer.ebay.com/support/api-license-agreement and obtain any needed price retention/comparison approvals. The program requests app tokens via the documented client credentials grant and caches until shortly before expiry. Set EBAY_CLIENT_ID and EBAY_CLIENT_SECRET locally. Only US-deliverable fixed-price keyword results are requested; exact watches use the Browse REST item ID. Search may omit explicit availability: this is marked unknown (not in stock), and cannot trigger an in-stock alert. Used condition is distinct from new; finer grades of used/refurbished are currently grouped by broad condition and must be verified manually. The source stays disabled unless you authorize collection and retention; comparisons are disabled unless additionally permitted.

### Other retailers and generic feeds

| Retailer | Confirmed access path / limitation | v2 approach |
| --- | --- | --- |
| Best Buy | Products API; standard API terms limit caching to temporary display use (not historical price analysis). https://developer.bestbuy.com/legal | Disabled; only use separately authorized catalog/price data with explicit history rights. |
| Newegg | Affiliate program advertises detailed catalog and RSS; access application required. https://promotions.newegg.com/affiliate_program/affiliate.html | Configure approved catalog CSV/JSON feed. RSS is not implemented. |
| Micro Center | Site terms permit transitory personal viewing under standard license. https://www.microcenter.com/site/customer-support/terms-conditions-site.aspx | Disabled; obtain separate automated collection/retention permission, then configure a supplied feed. No verified public shopping API. |
| B&H Photo | Affiliate program exists; public catalog feed schema and tracking permission not verified. https://www.bhphotovideo.com/c/find/shared/affiliates.jsp | Disabled until approved feed/rights. |
| Walmart | Developer/affiliate onboarding; feed access restricted. https://walmart.io/ and https://walmart.io/termsandcondition | Approved export/feed or licensed normalized API; official signed Walmart integration not implemented. Seller marketplace APIs are not shopping APIs. |
| Manufacturer stores | Depends on manufacturer, site terms and product catalog | Approved CSV/JSON feed or exact product page/API. |

For each approved feed, configure a source with type csv or json_feed, url (remote HTTPS) or path (local export; replace manually or arrange an approved download workflow), retention_hours, and authorization flags. Optional fields mapping maps normalized field names to provider field paths (e.g. price: salePrice). For JSON feed use items_path when array nested. CSV files may be up to 5 MB and 10,000 rows; if provider feed larger, obtain an appropriately scoped export. Generic feed authentication can use token_env, token_header, token_prefix; do not use secrets in URLs. Direct jsonld and json_api sources support exact watch only. JSON-LD requires one matching explicit Offer, currency USD and no client-side rendering. Generic API fields are defined on source, with price/currency/availability field paths.

Normalized CSV header:

    id,title,category,condition,price,currency,availability,url,gtin,shipping_included,observed_at

See demo/catalog-a.csv. Only actual USD dollars are accepted for price; blank means unknown. Availability may be in_stock, out_of_stock, preorder, backorder, boolean JSON or schema.org-style strings. Missing observed_at uses retrieval time; configure provider timestamps when data are cached. Use category names exactly as in config. If category unknown, leave blank and keyword filtering will classify candidate queries. GTIN optional; invalid/ambiguous identifiers are not used to compare. shipping_included must be explicit true; false means base price or unknown shipping. Feed rows with repeated (source ID, listing ID, condition) are skipped as ambiguous.

## Discovery tuning

Each query has category, terms (alternative phrases; all words within one phrase required), exclude_terms, conditions, max_price (null = unlimited), min_drop_percent (default 10), limit (1-50) and optional sources array. Local feeds match all alternative terms; Keepa/eBay issue one upstream search for the FIRST term per query and filter returned results locally. Add separate queries for additional search terms. These are not exhaustive catalog crawls. Example query:
    {"id":"rtx-5070","category":"GPUs","terms":["RTX 5070"],"exclude_terms":["for parts","broken","repair"],"conditions":["new"],"max_price":500,"min_drop_percent":10,"limit":20,"sources":["amazon-keepa"]}

Max price filters candidates before recording their discovery state; discovery drop alerts compare previous observed qualifying in-stock offers. A budget match alone is not evidence of an unusually good deal. Price-drop history is based on observed polls, not guaranteed historical market lows.

## Docker / Unraid

From the extracted directory:

    mkdir -p private-feeds
    cp .env.example .env
    docker compose up -d --build
    docker compose logs -f

For live config copy config-v2.json to config-local.json and set PARTS_CONFIG=./config-local.json in .env; configure local credentials via environment. The container reads the selected config via read-only bind mount. Recreate the container after editing config via atomic file replacements on host: docker compose up -d --force-recreate. Data persists in ./data. Stop via docker compose down. No ports exposed. Open dashboard-v2.html via your file share. The 128 MiB/0.25-core settings are configured limits, not measured benchmarks. Docker image build was not exercised in this environment.

## Safety, retention, and limitations

- Live webpage extraction checks robots.txt; all HTTP requests are serial with a three-second host delay, no redirect following, bounded response size, timeouts, and cooldown on authentication/permission/rate-limit responses. No CAPTCHA bypass, account scraping or proxy rotation.
- The public example config contains only fictional data. Keep config-local.json, .env, private-feeds and data directory private; they are gitignored. Avoid posting database exports and logs publicly.
- Removing/disabling a source deletes its v2 rows on the next poll. Other rows expire according to retention_hours. SQLite deletes are logical; backups and runtime logs may retain residual copies, and retention enforcement requires periodic operation. Manage them appropriately, including when revoking a source. Never set retention beyond the actual license.
- Watch alerts print to logs and appear in the dashboard; no email/Discord delivery. New offers aren't automatically purchased.
- Price comparison is USD only, same valid GTIN & condition & shipping basis, fresh known stock, explicitly approved sources. Shipping/tax and seller reputation may differ. The dashboard is a local file, not a live hosted UI.
- Live APIs were tested with mocked representative payloads; no API credentials were supplied, so real provider responses, regional availability and account permissions have not been verified.
- Offline tests: python -m unittest -v. The shipped CI workflow runs these and the demo without credentials. No GitHub repo was created or modified.

## Development

parts_v2.py is the new main module; tracker.py provides shared HTTP, JSON-LD and utility functions and preserves v1 CLI. Add new source adapters as functions returning the normalized Offer dataclass, then add tests and documentation. Add official license only after choosing one. To publish, create a public repository and commit the source, example config, demo fixtures, tests and CI (not user data).
