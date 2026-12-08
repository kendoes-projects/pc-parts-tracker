For the editable dashboard in the single-container Unraid edition, see [UNRAID.md](UNRAID.md). The separate Compose dashboard described below remains read-only.

# Browser dashboard for PC Parts Tracker v4

An optional read-only dashboard service, separate from the existing scraper.
It reads the same SQLite data and configuration; no database migration, external
JavaScript packages, or cloud service is required.

## Unraid installation

From the tracker project directory, create the dashboard credentials file:

    cp -n dashboard.env.example dashboard.env
    chmod 600 dashboard.env
    nano dashboard.env

Set DASHBOARD_PASSWORD to a unique password with at least 16 characters.
The username is tracker. In the existing .env, set DASHBOARD_PORT to an unused, private unprivileged port and DASHBOARD_BIND to your
specific Unraid LAN or VPN interface IP to access the dashboard remotely.
By default the port is published only on localhost. Do not forward this port
to the internet. Use an authenticated encrypted VPN or HTTPS reverse proxy
for remote access; Basic authentication alone does not encrypt credentials.
The dashboard mounts the tracker data and config read-only and exposes only
selected data fields; it does not receive the scraper's API credential env file.

For standard v4:

    docker compose -f compose.yaml -f compose.dashboard.yaml up -d --build

For the browser-enabled v4:

    docker compose -f compose.yaml -f compose.browser.yaml -f compose.dashboard.yaml up -d --build

Open http://YOUR-UNRAID-IP:YOUR-PRIVATE-PORT on the configured private interface and sign in.
The service auto-refreshes every minute; the refresh button reads saved data,
not a new scan. Demo sources stay fictional. Source health shows extraction
attempts and enabled flags, not live container health. New price history comes
from your actual tracker scans.

The separate dashboard UID 10002 needs read/traverse permission for the data and
config files. Do not make appdata world-writable or expose the .env file.
If permissions prevent reading, grant the service read access to this project
only (or run it with the existing tracker UID via a local compose override).
No automatic enabling of live retailer sources, editing watches, or scraper
control endpoints is included. The original report still works.

## Stop just the dashboard

    docker compose -f compose.yaml -f compose.dashboard.yaml stop dashboard

Include compose.browser.yaml in the command for a browser-enabled deployment.
No price history is deleted. To see detailed data or edit watches, continue
using the original config and dashboard-v4.html.
