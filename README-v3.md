# PC Parts Tracker v3 — hybrid HTTPS + HTML

A self-hosted price and availability monitor for all nine PC hardware categories.
The v3 crawler combines existing authorized API/CSV/JSON feed integrations with
direct HTTPS requests and configurable static HTML extraction. No GPU, browser,
AI service, or paid API is required for a permitted static HTML source.

## Quick start (Windows PowerShell)

Extract the ZIP, then open a terminal in the extracted folder.

```powershell
py -3 -m pip install -r requirements.txt
py -3 -m unittest -v
py -3 parts_v3.py once
Start-Process .\data\dashboard-v3.html
py -3 parts_v3.py watch
```

Python 3.10+ is required. The last command runs continuously, checking exact
watchlists every 30 minutes and category discovery every six hours by default.
Ctrl+C stops it. The dashboard is a local static report, not a live web server;
refresh after each scan. Alerts are written to SQLite, the report and the
terminal. No automatic buying or external messaging is included.

For a long-running Windows service, use Task Scheduler with the project's full
working directory and the watch command; keep the PC awake. Or run on Unraid.

## Docker / Unraid

In the extracted folder on a Docker host:

```bash
mkdir -p private-feeds
cp .env.example .env
docker compose up -d --build
docker compose logs -f
```

The service has a restart policy and a 256 MiB memory / 0.25 CPU limit; no GPU
is required. These limits are starter settings, not measured live benchmarks.
Data is persisted in the host's `data/` directory. Open
`data/dashboard-v3.html` locally. Use a private config by setting
`PARTS_CONFIG=./config-local.json` in .env. Stop with `docker compose down`.
Change the config on the host, not inside the read-only container mount;
restart after replacing the file to ensure the new mount is picked up.

## How the hybrid system works

| Method | Uses |
|---|---|
| Keepa / eBay adapters | Credentialed provider APIs, subject to approval |
| CSV / JSON feeds | Authorized catalog files or HTTPS feeds |
| JSON API | Authorized specific HTTPS JSON product endpoint |
| JSON-LD | Structured product and offer metadata on a page |
| HTML XPath | Precise selectors for the raw HTML title, price, stock, currency, condition and optional SKU/GTIN |
| HTML discovery | Configured catalog/search cards, same-host pagination, keyword filters |

HTML is a content format; HTTPS is the encrypted transport used to retrieve both
HTML and JSON. The HTML hybrid adapter's auto strategy prefers a single,
unambiguous Product/Offer JSON-LD object, and falls back to configured XPath
when usable metadata is absent or incomplete. Conflicting offers or wrong
SKUs are rejected rather than guessed. For product pages with unsuitable
structured data, explicitly select the xpath strategy and validate selectors.
No JavaScript is executed; client-rendered-only pages need an approved data
feed or a separate browser integration (not provided).

The demo configuration exercises both methods and two pages of catalog results
using fictional offline fixtures. It does not make network requests. The
remaining demo catalogs cover all nine hardware categories.

## Enable an authorized HTML source

1. Verify the site's permission for automated collection, local historical
   retention, and comparison (if desired). Check source-specific conditions.
   A public page or permissive robots.txt is not itself authorization.
2. Copy `config-v3.json` to `config-local.json`. Disable demo sources and
   remove their watches if you no longer want fictional data mixed in.
3. Copy the disabled `authorized-html` source in the config for each approved
   exact hostname. Set its unique ID, `origin`, and permitted retention hours.
   The example.com source is a template, not an actual retailer integration.
4. Set `authorized`, `history_authorized`, and `enabled` to true only
   after confirming permission. Keep `comparison_authorized` false unless
   cross-source comparison is also permitted.
5. Inspect a permitted HTML sample and configure the actual XPath rules.
   Remove the discovery block if only product-page monitoring is authorized.
6. Run a single scan with the new config, inspect the report, then run watch.

Example extractor profile (illustrative selectors, not a real store):
```json
{
  "id": "my-authorized-store",
  "type": "html_hybrid",
  "enabled": false,
  "authorized": false,
  "history_authorized": false,
  "comparison_authorized": false,
  "retention_hours": 24,
  "origin": "https://example.com",
  "strategy": "auto",
  "max_cycle_pages": 20,
  "product_fields": {
    "title": "//h1/text()",
    "price": "//*[@id='price']/text()",
    "availability": "//*[@id='stock']/text()",
    "currency": "//meta[@itemprop='priceCurrency']/@content",
    "condition": "//meta[@itemprop='itemCondition']/@content",
    "sku": "//meta[@itemprop='sku']/@content"
  }
}
```
Selectors must yield one unambiguous value. Optional product_defaults or
discovery.defaults should only contain facts independently confirmed for that
specific source (for example, all listings are new and priced in USD). Missing
stock is unknown, not assumed available. Configure availability_map for
source-specific exact text labels, mapping lower-case labels to in_stock,
out_of_stock, preorder, backorder or unknown. Never assume a price range or
a different condition refers to the watched product. Only USD is supported.

## Watch a specific product URL

Example using the offline demo source; for an actual approved source use its
configured source ID and exact product URL instead.

```powershell
py -3 parts_v3.py add-watch --id gpu-example --name "Demo RTX 5070" --source demo-html --category GPUs --url "https://demo.invalid/product/gpu" --sku GPU-H --target-price 475
```

Run with `--config config-local.json` before the subcommand for private settings.
The URL (without fragment, retaining query parameters) is the listing ID.
If an SKU is supplied it must match real extracted SKU. Watch condition defaults
to new; use --condition used/refurbished/open_box if appropriate.

## Discovery and pagination

Configure `discovery.search_url` with an optional `{query}` placeholder,
which is filled with the first keyword phrase of each category query.
`cards_xpath` selects elements and `fields` maps their relative XPath rules
(title, price, URL, availability, currency, condition; GTIN optional).
`next_xpath` reads a single next-page URL; discovery follows it only on the
same approved host. Set `empty_xpath` to an explicit no-results element so
a genuinely empty search is distinguished from a broken selector. Other
configured terms are used for local matching. A missing card layout, ambiguous
fields, unsupported price, cross-host link or failed request is reported
instead of inventing a value. Exact product-page observations take precedence
over discovery cards for already watched HTML listings.

The config includes defaults for all nine categories. Restrict a query's
sources list if a shop only sells some categories; narrow queries or page
limits to fit the request budget. Maximum five pages per search, up to 100
cards per page, and up to 40 distinct page fetches per source/cycle. Repeated
pages are cached briefly in memory. Errors on a capped search retain prior
observations until retention expires; they are not proof of a stock change.

## HTTP safeguards

HTTPS only, exact host scope, no redirects, no login/CAPTCHA bypass, no
stealth or proxy rotation. The HTTP client checks robots directives for HTML
requests, uses a named user agent, waits at least three seconds between requests
to the same host (longer if recognized robots rate/delay requires it), has a
20-second timeout and a 5 MB response size cap. On HTTP 401/403/429 it observes
a cooldown (at least an hour, longer if Retry-After requires it). Recognizable
challenge page titles pause that source. These are safeguards, not a guarantee
that any retailer allows collection. Source rights and site-specific rules
must still be checked before activation. No real retailer selectors or live
credentials are included.

## Existing integrations and migration

All v2 API and feed adapters, SKU/condition matching, GTIN comparison,
SQLite price history, discovery and alerts remain available. Read README-v2.md
for detailed source configuration and credential requirements. Replace its
v2 filenames and command names with v3 for this release. Amazon (Keepa),
eBay, and the feed placeholders for Best Buy, Newegg, Micro Center, B&H,
Walmart and manufacturer stores remain disabled by default. No live credentials
or authorization were verified. The v3 ZIP does not automatically activate
any retailer and contains no secrets. Use approved feeds or real verified
HTML profiles when available.

V3 uses new database/report filenames, so it will not overwrite V2 history.
To preserve v2 watches, merge the source and watch settings into the v3
config. Keep your old database separately (migration is not automatic).

## Tests

`python -m unittest -v` runs the v1/v2 regression tests and v3 HTML tests.
The sample scan is fully offline; HTTPS behavior is tested with mocks.
CI runs all tests and a sample scan. GitHub-safe defaults ignore .env,
private feeds, config-local.json, and generated data. Never commit secrets
or private retailer data. No GitHub repository is modified by this package.
