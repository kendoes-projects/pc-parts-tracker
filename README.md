# PC Parts Tracker v4 — adaptive collection

A local Python price and inventory tracker for PC parts. V4 adds an opt-in
Playwright rendering fallback to the existing v3 HTTPS/HTML, API and feed engine.

## Run offline first

Python 3.10+; all default sources are fictional local fixtures.

```powershell
py -3 -m pip install -r requirements.txt
py -3 -m unittest -v
py -3 parts_v4.py once
Start-Process .\data\dashboard-v4.html
py -3 parts_v4.py watch
```

In Docker: copy .env.example to .env, create private-feeds, then run
`docker compose up -d --build`. Default Docker is static/API/feed only.
The watcher runs every 30 minutes, discovery every six hours; edit config to change
the intervals. The report is a local HTML file, not a running web service.
Keep the host awake. SQLite retains price history independently from v3.

## Adaptive behavior

1. Existing configured API/feed sources continue to use their own adapters.
2. For an approved HTML source, request the exact HTTPS page and check robots,
   host, cooldown and request limits.
3. Parse JSON-LD first, then use configured XPath selectors as appropriate.
4. Only if required fields are absent, an explicit rendering marker is present,
   and browser access is separately authorized, render the snapshot in Chromium.
   The same policy applies to catalog pages with no product cards or explicit
   empty-results signal. Search pagination remains bounded.
5. Validate the rendered result using the same selectors, SKU, price, condition
   and currency rules. Never treat ambiguous data as a reason to launch a browser.
6. Persist extraction statistics in SQLite; after two actual browser failures
   for a source and task type, skip rendering for six hours. Skipped attempts
   do not prolong the cooldown. Static extraction remains available.
7. View method counts, outcomes and timing estimates in dashboard-v4.html.

A browser will NOT be used to evade HTTP access denials, rate limits, robots
rules, login forms or recognizable challenge pages. Sources are disabled by
default until authorized; no retailer live integration has been verified.
API/feed sources are independent configured adapters, not automatically mapped
to a different listing or retailer if they fail.

## Enable browser support on a supported host

```powershell
py -3 -m pip install -r requirements-browser.txt
py -3 -m playwright install chromium
```

Copy config-v4.json to config-local.json, remove demo watches and disable demo
sources as desired. Configure the exact permitted HTML host and XPath selectors
following README-v3.md. The example.com source is only a template. After
verifying collection, history retention and browser-rendering permission, enable
the source, set the permission flags, and configure its browser object:

```json
{
  "enabled": false,
  "authorized": false,
  "max_renders_per_cycle": 2,
  "max_subrequests": 4,
  "wait_ms": 1000,
  "resource_prefixes": ["/assets/", "/api/public/"],
  "product": {
    "render_required_xpath": "//*[@id='product-app' and not(*) and not(normalize-space())]"
  },
  "discovery": {
    "render_required_xpath": "//*[@id='catalog-app' and not(*) and not(normalize-space())]"
  }
}
```

This is an illustrative config, not a live retailer profile. Set enabled and
authorized true only when permitted, replace selectors with verified
site-specific signals, and explicitly approve each needed resource directory
(or use an empty list for inline JavaScript). Remove a task section if not
authorized. The marker must identify a known unrendered application shell,
not an arbitrary missing price.

Start with `py -3 parts_v4.py --config config-local.json once`; inspect the
report before continuous monitoring. If Chromium is installed separately,
PARTS_CHROMIUM_PATH may point at its executable.

Browser rendering is deliberately limited: one browser page at a time, up to
two renders per source/cycle by default, no persistent browser session, no
WebSockets or service workers, only same-host explicitly permitted GET text
resources via the existing robots-aware, rate-limited HTTPS client, no direct
external browser requests in the routed page, no cross-host navigation, no
redirects, no credential injection, and no CAPTCHA solving. Some sites need
cross-origin assets, unsupported resource types or interactions; those pages
are not supported by this renderer. Chromium runs with its sandbox enabled.
A sandbox startup failure is reported rather than disabling it.

## Unraid / Docker

Default compose uses 256 MiB RAM and 0.25 CPU; it does not install Chromium.
An optional browser image and override are provided for compatible hosts:

```bash
docker compose -f compose.yaml -f compose.browser.yaml up -d --build
```

The optional override uses 768 MiB RAM, 1 CPU and 256 MiB shared memory.
It runs as a non-root user (UID 10001); ensure that UID can write the mounted
data directory. Chromium requires a host/container policy that supports its
sandbox; verify with a permitted test source before deployment. If the host
policy prevents startup, use the static image or a supported local browser host.
Do not weaken the browser sandbox. The optional Docker image has not been
built or benchmarked in the development environment.

## Other features

All nine hardware categories, exact URL/SKU watches, historical price and
availability tracking, verified identifier comparisons, local alerts, paginated
discovery, and the existing Keepa/eBay/API/CSV/JSON adapter implementations
remain available. See README-v3.md and README-v2.md for source configuration.
Use v4 names in commands and config. No API credentials, private feed data,
or real retailer HTML selectors are included.

## Tests and limitations

Run `python -m unittest -v` for all regression and adaptive tests, then
`python parts_v4.py once` for the offline dashboard. Browser routing tests use
mocked rendering and HTTP, not live retailer websites. A local Chromium launch
failed under the development host sandbox, so successful real browser execution
still needs validation on a compatible target machine. CI runs offline tests.

## Unraid single-container installation (no Compose)

See [UNRAID.md](UNRAID.md) for the native Docker template and local registry build
workflow, including the editable Integrations & settings page, local credentials,
watchlists, discovery rules and manual scan requests. For a separate dashboard container, see [DASHBOARD.md](DASHBOARD.md).
Deployment-specific addresses, ports, registry settings and secrets are local
configuration only.
