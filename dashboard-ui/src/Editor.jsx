import { useEffect, useRef, useState } from "react";
import { Button, Chip } from "@heroui/react";
import { api, date } from "./lib.js";
import { Check, Field, Glass, ListField, Pick } from "./ui.jsx";

const sourceNames = {
  "amazon-keepa": "Amazon · Keepa",
  ebay: "eBay · Browse API",
  "best-buy": "Best Buy",
  newegg: "Newegg",
  "micro-center": "Micro Center",
  "bh-photo": "B&H Photo",
  walmart: "Walmart",
  manufacturer: "Manufacturer stores",
};
const isDemo = (s) => s.type.startsWith("demo");
const enabledIds = (cfg) => new Set(cfg.sources.filter((s) => s.enabled).map((s) => s.id));

function scanText(d) {
  const s = d.scan || {};
  const r = d.request || {};
  if (r.requested_at > (s.request || 0)) return "Scan queued";
  if (s.state === "running") return "Scan running since " + date(s.started_at);
  if (s.state === "complete") return "Last scan finished " + date(s.finished_at) + " · " + s.errors + " collection errors";
  return "No scan status recorded yet.";
}

// One retailer source. Its JSON profile is a draft that only changes the config when applied.
function SourceCard({ source, index, edit, say }) {
  const s = source;
  const saved = JSON.stringify(s, null, 2);
  const [text, setText] = useState(saved);
  useEffect(() => setText(saved), [saved]); // resync only when this source's saved JSON changes

  function apply() {
    try {
      const x = JSON.parse(text);
      if (x.id !== s.id || x.type !== s.type) throw new Error("Source ID and adapter type must remain unchanged.");
      edit((c) => {
        c.sources[index] = x;
      });
      say("Profile updated in draft; save to activate.");
    } catch (e) {
      say(e.message, true);
    }
  }

  return (
    <Glass className="grid content-start gap-3 p-4">
      <h3 className="text-base font-semibold">{sourceNames[s.id] || s.id}</h3>
      <Chip size="sm" variant="soft">
        {s.type}
      </Chip>
      <Check label="Enabled" checked={s.enabled} onChange={(v) => edit((c) => (c.sources[index].enabled = v))} />
      {!isDemo(s) && (
        <>
          <Check label="Collection authorized" checked={s.authorized} onChange={(v) => edit((c) => (c.sources[index].authorized = v))} />
          <Check label="Retention authorized" checked={s.history_authorized} onChange={(v) => edit((c) => (c.sources[index].history_authorized = v))} />
          <Check label="Comparison authorized" checked={s.comparison_authorized} onChange={(v) => edit((c) => (c.sources[index].comparison_authorized = v))} />
          <Field label="Retention (hours)" type="number" value={s.retention_hours} onChange={(v) => edit((c) => (c.sources[index].retention_hours = v))} />
        </>
      )}
      {s.type === "html_hybrid" && (
        <>
          <Pick
            label="Extraction strategy"
            options={["auto", "jsonld", "xpath"]}
            value={s.strategy || "auto"}
            onChange={(v) => edit((c) => (c.sources[index].strategy = v))}
          />
          <Check
            label="Browser rendering enabled"
            checked={s.browser?.enabled}
            onChange={(v) =>
              edit((c) => {
                c.sources[index].browser ??= {};
                c.sources[index].browser.enabled = v;
              })
            }
          />
          <Check
            label="Browser rendering authorized"
            checked={s.browser?.authorized}
            onChange={(v) =>
              edit((c) => {
                c.sources[index].browser ??= {};
                c.sources[index].browser.authorized = v;
              })
            }
          />
        </>
      )}
      {!isDemo(s) && (
        <details className="rounded-xl border border-border p-3">
          <summary className="cursor-pointer text-accent">Advanced source profile (JSON)</summary>
          <p className="my-2 text-sm text-muted">
            Edit URLs, field mappings, selectors and approved browser rules; never paste credentials into URLs or this profile.
          </p>
          <textarea
            rows={9}
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="w-full min-w-0 rounded-lg border border-border bg-background p-2 font-mono text-xs"
          />
          <Button size="sm" variant="secondary" className="mt-2" onPress={apply}>
            Apply profile to draft
          </Button>
        </details>
      )}
    </Glass>
  );
}

export default function Editor({ onSaved }) {
  const [state, setState] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [msg, setMsg] = useState({ text: "Changes stay on this server. Save settings before requesting a scan.", bad: false });
  const [scanLine, setScanLine] = useState("");
  const [inputs, setInputs] = useState({});
  const [cleared, setCleared] = useState({});
  const baseline = useRef(new Set());

  async function load() {
    try {
      const d = await api("/api/settings", { fallback: "Settings unavailable" });
      baseline.current = enabledIds(d.config);
      setState(d);
      setScanLine(scanText(d));
      setLoadError("");
    } catch {
      setLoadError("Settings editing is only available in the single-container Unraid build.");
    }
  }

  useEffect(() => {
    load();
  }, []);

  const say = (text, bad = false) => setMsg({ text, bad });
  const edit = (fn) =>
    setState((s) => {
      const next = structuredClone(s);
      fn(next.config);
      return next;
    });

  function reload() {
    if (!window.confirm("Discard unsaved settings changes?")) return;
    setState(null);
    load();
  }

  async function checkScan() {
    try {
      const d = await api("/api/settings", { fallback: "Status unavailable" });
      setScanLine(scanText(d));
    } catch (e) {
      say(e.message, true);
    }
  }

  async function scanNow() {
    try {
      await api("/api/scan", { method: "POST", body: {}, csrf: state.csrf });
      say("Scan requested. The tracker will process it after any active scan finishes.");
      checkScan();
    } catch (e) {
      say(e.message, true);
    }
  }

  async function saveCredentials() {
    try {
      const payload = {};
      for (const k of Object.keys(state.credentials)) {
        if (cleared[k]) payload[k] = null;
        else if (inputs[k]) payload[k] = inputs[k];
      }
      if (!Object.keys(payload).length) throw new Error("Enter a credential or select clear.");
      const r = await api("/api/credentials", { method: "POST", body: payload, csrf: state.csrf });
      setState((s) => ({ ...s, credentials: r.credentials }));
      setInputs({});
      setCleared({});
      say("Credentials saved locally. Request a scan to use them.");
    } catch (e) {
      say(e.message, true);
    }
  }

  async function save() {
    try {
      const cfg = structuredClone(state.config);
      for (const w of cfg.watches) {
        const source = cfg.sources.find((s) => s.id === w.source);
        const typed = (w.product_id || "").trim();
        if (source?.type === "keepa" && (typed.startsWith("https://") || (!typed && w.url))) {
          const u = new URL(typed || w.url);
          const m = u.pathname.match(/\/(?:dp|gp\/product)\/([A-Z0-9]{10})(?:\/|$)/);
          if (!["www.amazon.com", "amazon.com"].includes(u.hostname) || !m) throw new Error("Use a standard Amazon.com product URL or ASIN.");
          w.product_id = m[1];
        } else if (["jsonld", "json_api", "html_hybrid"].includes(source?.type)) {
          if (!w.url && typed.startsWith("https://")) w.url = typed;
          if (!typed && w.url) w.product_id = source.type === "html_hybrid" ? w.url : w.id;
        }
      }
      const disabled = [...baseline.current].filter((id) => !cfg.sources.some((s) => s.id === id && s.enabled));
      let confirmDisable = false;
      if (disabled.length) {
        confirmDisable = window.confirm(
          "Disabling " + disabled.join(", ") + " will remove their retained offers, price history and alerts at the next scan. Continue?",
        );
        if (!confirmDisable) return;
      }
      const r = await api("/api/settings", {
        method: "POST",
        csrf: state.csrf,
        body: { revision: state.revision, config: cfg, confirm_disable: confirmDisable },
        fallback: "Save failed",
      });
      setState((s) => ({ ...s, config: cfg, revision: r.revision }));
      baseline.current = enabledIds(cfg);
      say("Settings saved. Request Scan now to collect with the new settings.");
      onSaved?.();
    } catch (e) {
      say(e.message, true);
    }
  }

  function disableDemo() {
    if (!window.confirm("Remove demo watches and disable fictional sources in the draft?")) return;
    edit((c) => {
      const ids = new Set(c.sources.filter(isDemo).map((s) => s.id));
      c.sources.forEach((s) => {
        if (ids.has(s.id)) s.enabled = false;
      });
      c.watches = c.watches.filter((w) => !ids.has(w.source));
    });
    say("Demo sources disabled in draft. Save to apply.");
  }

  if (loadError) return <Glass className="p-5 text-muted">{loadError}</Glass>;
  if (!state) return <p className="p-5 text-muted">Loading private settings…</p>;

  const c = state.config;

  return (
    <div className="grid gap-4">
      <Glass className="sticky top-2 z-10 flex flex-wrap gap-2 bg-surface p-3">
        <Button variant="primary" onPress={save}>
          Save settings
        </Button>
        <Button variant="secondary" onPress={scanNow}>
          Scan now
        </Button>
        <Button variant="secondary" onPress={reload}>
          Reload settings
        </Button>
      </Glass>
      <p role="status" className={`px-1 text-sm ${msg.bad ? "text-danger" : "text-accent"}`}>
        {msg.text}
      </p>

      <Glass className="grid gap-3 p-5">
        <h2 className="text-lg font-semibold">Collection schedule</h2>
        <p className="text-sm text-muted">Minimum: 15 minutes for watches, 60 minutes for discovery. Manual scans share the regular worker.</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Watch interval (minutes)" type="number" value={c.watch_minutes} onChange={(v) => edit((x) => (x.watch_minutes = v))} />
          <Field label="Discovery interval (minutes)" type="number" value={c.discovery_minutes} onChange={(v) => edit((x) => (x.discovery_minutes = v))} />
        </div>
        <p className="text-sm text-muted">{scanLine}</p>
        <div>
          <Button variant="secondary" size="sm" onPress={checkScan}>
            Check scan status
          </Button>
        </div>
      </Glass>

      <Glass className="grid gap-3 p-5">
        <h2 className="text-lg font-semibold">Retailer integrations</h2>
        <p className="text-sm text-muted">
          Turn on only sources you have approval to collect and retain. Disabling a source removes its stored observations on the next scan. Catalog profiles require actual provider URLs, feed files and site-specific fields.
        </p>
        <div>
          <Button variant="danger-soft" size="sm" onPress={disableDemo}>
            Disable demo sources &amp; remove demo watches
          </Button>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {c.sources.map((s, i) => (
            <SourceCard key={i} source={s} index={i} edit={edit} say={say} />
          ))}
        </div>
      </Glass>

      <Glass className="grid gap-3 p-5">
        <h2 className="text-lg font-semibold">Private API credentials</h2>
        <p className="text-sm text-muted">
          Write-only values. Existing Docker environment credentials still work unless overridden here. Stored locally as a restricted file, not encrypted at rest. Use HTTPS or a trusted private tunnel.
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          {Object.entries(state.credentials).map(([k, stored]) => (
            <div key={k} className="grid content-start gap-2">
              <Field
                label={k + (stored ? " · saved in UI" : "")}
                type="password"
                autoComplete="new-password"
                disabled={!!cleared[k]}
                value={inputs[k] || ""}
                onChange={(v) => setInputs((x) => ({ ...x, [k]: v }))}
              />
              <Check label={"Clear / override existing " + k} checked={!!cleared[k]} onChange={(v) => setCleared((x) => ({ ...x, [k]: v }))} />
            </div>
          ))}
        </div>
        <div>
          <Button variant="primary" onPress={saveCredentials}>
            Save credentials
          </Button>
        </div>
      </Glass>

      <Glass className="grid gap-3 p-5">
        <h2 className="text-lg font-semibold">Watchlist</h2>
        <p className="text-sm text-muted">
          Add Amazon ASINs or standard Amazon product URLs, eBay Browse listing IDs, approved product URLs, and feed IDs. Update targets or remove watches without editing files.
        </p>
        {c.watches.map((w, i) => (
          <details key={i} className="rounded-xl border border-border p-3">
            <summary className="cursor-pointer text-accent break-all">{`${w.name} · ${w.source} · $${w.target_price}`}</summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <Field label="Name" value={w.name} onChange={(v) => edit((x) => (x.watches[i].name = v))} />
              <Field label="Watch ID" value={w.id} onChange={(v) => edit((x) => (x.watches[i].id = v))} />
              <Pick label="Source" options={c.sources.map((s) => s.id)} value={w.source} onChange={(v) => edit((x) => (x.watches[i].source = v))} />
              <Field label="Listing ID / ASIN / canonical URL" value={w.product_id} onChange={(v) => edit((x) => (x.watches[i].product_id = v))} />
              <Pick label="Category" options={state.categories} value={w.category} onChange={(v) => edit((x) => (x.watches[i].category = v))} />
              <Pick label="Condition" options={state.conditions} value={w.condition || "new"} onChange={(v) => edit((x) => (x.watches[i].condition = v))} />
              <Field label="Target price (USD)" type="number" value={w.target_price} onChange={(v) => edit((x) => (x.watches[i].target_price = v))} />
              <Field label="Product/API URL (for page/API adapters)" value={w.url} onChange={(v) => edit((x) => (x.watches[i].url = v))} />
              <Field label="SKU (optional)" value={w.sku} onChange={(v) => edit((x) => (x.watches[i].sku = v))} />
            </div>
            <Button
              size="sm"
              variant="danger-soft"
              className="mt-3"
              onPress={() => {
                if (!window.confirm("Remove this watch?")) return;
                edit((x) => x.watches.splice(i, 1));
                say("Watch removed from draft; save to apply.");
              }}
            >
              Remove watch
            </Button>
          </details>
        ))}
        <div>
          <Button
            variant="primary"
            onPress={() =>
              edit((x) => {
                const source = x.sources.find((s) => s.id === "amazon-keepa") || x.sources[0];
                x.watches.push({ id: "watch-" + Date.now(), name: "New watch", source: source.id, product_id: "", category: "GPUs", condition: "new", target_price: 100 });
              })
            }
          >
            Add product watch
          </Button>
        </div>
      </Glass>

      <Glass className="grid gap-3 p-5">
        <h2 className="text-lg font-semibold">Discovery queries</h2>
        <p className="text-sm text-muted">
          Edit keywords, categories, maximum prices, source scope and exclusions. Each query searches its selected live sources on the discovery schedule.
        </p>
        {c.queries.map((q, i) => (
          <details key={i} className="rounded-xl border border-border p-3">
            <summary className="cursor-pointer text-accent break-all">{`${q.category} · ${q.terms.join(", ")}`}</summary>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <Field label="Query ID" value={q.id} onChange={(v) => edit((x) => (x.queries[i].id = v))} />
              <Pick label="Category" options={state.categories} value={q.category} onChange={(v) => edit((x) => (x.queries[i].category = v))} />
              <ListField label="Search phrases (comma separated)" items={q.terms} onChange={(v) => edit((x) => (x.queries[i].terms = v))} />
              <ListField label="Exclude phrases (comma separated)" items={q.exclude_terms || []} onChange={(v) => edit((x) => (x.queries[i].exclude_terms = v))} />
              <Field label="Maximum price (blank = unlimited)" type="number" value={q.max_price} onChange={(v) => edit((x) => (x.queries[i].max_price = v))} />
              <Field label="Result limit" type="number" value={q.limit} onChange={(v) => edit((x) => (x.queries[i].limit = v))} />
              <Field label="Price drop alert (%)" type="number" value={q.min_drop_percent ?? 10} onChange={(v) => edit((x) => (x.queries[i].min_drop_percent = v))} />
              <ListField label="Source IDs (comma separated, blank = all)" items={q.sources || []} onChange={(v) => edit((x) => (x.queries[i].sources = v))} />
              <ListField
                label="Conditions (new, used, refurbished, open_box, unknown)"
                items={q.conditions || ["new"]}
                onChange={(v) => edit((x) => (x.queries[i].conditions = v))}
              />
            </div>
            <Button size="sm" variant="danger-soft" className="mt-3" onPress={() => edit((x) => x.queries.splice(i, 1))}>
              Remove query
            </Button>
          </details>
        ))}
        <div>
          <Button
            variant="primary"
            onPress={() =>
              edit((x) =>
                x.queries.push({
                  id: "query-" + Date.now(),
                  category: "GPUs",
                  terms: ["graphics card"],
                  conditions: ["new"],
                  limit: 20,
                  max_price: null,
                  exclude_terms: ["for parts", "broken"],
                }),
              )
            }
          >
            Add discovery query
          </Button>
        </div>
      </Glass>

      <div>
        <Button variant="primary" onPress={save}>
          Save all settings
        </Button>
      </div>
    </div>
  );
}
