export const money = (c) =>
  c == null ? "—" : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(c / 100);
export const date = (x) => (x ? new Date(x).toLocaleString() : "Never");
export const label = (s) => String(s || "unknown").replaceAll("_", " ");
export const offerKey = (o) => JSON.stringify([o.source, o.product_id, o.condition || "new"]);
export const isStale = (o) => !o.observed_at || Date.now() - Date.parse(o.observed_at) > 86400000;

export function safeLink(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" && !u.username && !u.password ? u.href : null;
  } catch {
    return null;
  }
}

// Every dashboard request goes through here: JSON in, JSON out, errors as Error messages.
export async function api(path, { method = "GET", body, csrf, fallback = "Request failed" } = {}) {
  const init = { method, cache: "no-store" };
  if (body !== undefined) {
    init.headers = { "Content-Type": "application/json", ...(csrf ? { "X-Tracker-CSRF": csrf } : {}) };
    init.body = JSON.stringify(body);
  }
  const r = await fetch(path, init);
  const json = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(json.error || fallback);
  return json;
}
