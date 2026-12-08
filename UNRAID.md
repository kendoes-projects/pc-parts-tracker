# Unraid single-container installation

The app and scraper now run in one non-root container, using the existing SQLite
database on a persistent, writable /data volume. The dashboard includes authenticated configuration editing; SQLite remains
read-only from the dashboard process. Both services share a container filesystem, unlike
the older separate dashboard service. No Compose plugin is required.

Build the image on your Unraid server from source with:

    docker build -f Dockerfile.unraid -t YOUR_PRIVATE_REGISTRY/pc-parts-tracker:latest .
    docker push YOUR_PRIVATE_REGISTRY/pc-parts-tracker:latest

For a lighter image without Chromium, add `--build-arg WITH_BROWSER=0`.
The default browser image still requires a host supporting Chromium's sandbox;
browser rendering is opt-in for authorized sources and is not a way to bypass
restrictions. Neither image requires a GPU.

In the Unraid Docker tab, add a container from the built image. Select your
private repository, bridge networking and a writable persistent host path mapped
to /data. The directory must be accessible to UID 10001. Set DASHBOARD_PORT to
an unused unprivileged TCP port and map a private-interface host port to it.
Set DASHBOARD_PASSWORD to a unique secret of at least 16 characters. Keep any
credentials in local settings, never in source control. Provide the optional
retailer credentials as environment variables only if you have authorized
access. Use a private network or encrypted VPN/HTTPS proxy; Basic authentication
does not encrypt HTTP credentials. Do not forward the dashboard to the internet.

The first start creates /data/config-v4.json only if absent, using fictional
demo sources. Edit that persistent file and /data/private-feeds for authorized
live data, or open Integrations & settings in the WebUI. The UI can edit watches,
queries, source profiles, authorization flags, intervals, and the supported
API credentials. Save settings and click Scan now; scans run serially in the
existing worker and are limited to one manual request per minute. Provider
limits and authorization still apply. Keep a backup of your settings and database, and stop the existing
scraper before switching to the new single-container architecture (never run
two writers against the same database). No PostgreSQL service is needed.

Updating: build and push the new image, then Edit → Apply in the Unraid Docker
tab. The running container does not change until recreated. Check the logs and
WebUI. Keep the previous image tag and an offline backup for rollback.

No deployment-specific host address, registry endpoint, port number, credentials,
or private template belongs in the public repository. Configure these locally.

Credentials entered through the UI are saved in a separate owner-readable
file in the persistent data directory, not encrypted at rest. They override
existing supported environment variables and are never returned by the settings
API. Existing environment variables still work unless explicitly overridden.
Use a trusted encrypted connection for editing. Disabling a source deletes its
retained observations on the next scan; the UI requires confirmation. Generic
HTML/API profiles need provider-specific permitted URLs and selectors; no new
retailer adapter or live credential testing has been added in this release.
Scan now is a real collection run, not a quota-free connection test.
