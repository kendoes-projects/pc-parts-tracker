import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, Input, Label } from "@heroui/react";
import Editor from "./Editor.jsx";
import { api, date, isStale, label, money, offerKey, safeLink } from "./lib.js";
import { DataTable, Empty, Glass, Metric, Pick, Tone } from "./ui.jsx";

const VIEWS = {
  overview: ["Overview", "Monitor prices and availability across your configured sources."],
  watch: ["Watchlist", "Follow specific hardware and target prices."],
  discover: ["Discovery", "Explore products discovered by scheduled category scans."],
  alerts: ["Alerts", "Review recorded price and availability events."],
  sources: ["Source health", "See configured adapters and recorded extraction outcomes."],
  settings: ["Integrations & settings", "Manage live sources, watchlists and scanning."],
};
const FILTERED_VIEWS = ["overview", "watch", "discover"];

const categoriesOf = (d) => [...new Set([...d.offers, ...d.watches].map((o) => o.category).filter(Boolean))].sort();

// Watchlist rows: the latest offer for each watch, or a placeholder until the first scan.
function buildWatches(d) {
  const offers = new Map(d.offers.map((o) => [offerKey(o), o]));
  const states = new Map(d.watch_state.map((w) => [w.watch_id, w]));
  const enabled = new Map(d.sources.map((s) => [s.id, s.enabled]));
  return d.watches.map((w) => {
    const o = offers.get(offerKey(w)) || {
      source: w.source, product_id: w.product_id, condition: w.condition || "new", category: w.category, title: w.name, stock: "unknown",
    };
    const checkStatus = enabled.get(w.source) ? states.get(w.id)?.status || "not checked" : "source disabled";
    return { ...o, watch: { ...w, checkStatus }, title: w.name, category: w.category };
  });
}

function filterItems(items, f) {
  const q = f.query.trim().toLowerCase();
  const out = items.filter(
    (o) =>
      (!q || [o.title, o.source, o.category, o.product_id].some((x) => String(x || "").toLowerCase().includes(q))) &&
      (!f.category || f.category === o.category) &&
      (!f.stock || f.stock === o.stock),
  );
  if (f.sort !== "recent") {
    out.sort((a, b) => (a.cents == null ? (b.cents == null ? 0 : 1) : b.cents == null ? -1 : f.sort === "low" ? a.cents - b.cents : b.cents - a.cents));
  } else {
    out.sort((a, b) => String(b.checked_at || "").localeCompare(String(a.checked_at || "")));
  }
  return out;
}

function ProductCard({ o, onHistory }) {
  const url = safeLink(o.url);
  const shown = isStale(o) ? "stale" : o.stock;
  const watch = o.watch;
  return (
    <Glass className="flex min-w-0 flex-col gap-2 p-5">
      <div>
        <Tone tone={shown}>{label(shown)}</Tone>
      </div>
      <h3 className="break-words text-base font-semibold">{watch?.name || o.title || "Awaiting first scan"}</h3>
      <p className="text-xs text-muted">{[o.source, label(o.condition), o.category].filter(Boolean).join(" · ")}</p>
      <p className="text-2xl font-bold tabular-nums">{money(o.cents)}</p>
      {watch && (
        <p className="text-xs text-muted">
          Target {money(Math.round(Number(watch.target_price) * 100))} · {label(watch.checkStatus)}
        </p>
      )}
      <p className="text-xs text-muted">Observed: {date(o.observed_at)}</p>
      <div className="mt-auto flex flex-wrap items-center gap-3 pt-2">
        {o.product_id && o.source && (
          <Button size="sm" variant="secondary" onPress={() => onHistory(o, watch?.name)}>
            Price history
          </Button>
        )}
        {url && (
          <a className="text-sm text-accent" href={url} target="_blank" rel="noopener noreferrer">
            View listing
          </a>
        )}
      </div>
    </Glass>
  );
}

function Listings({ title, items, limit, onHistory }) {
  return (
    <section>
      <h2 className="mb-3 mt-6 text-lg font-semibold">{title}</h2>
      {!items.length ? (
        <Empty>No matching listings.</Empty>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-3">
          {items.slice(0, limit).map((o) => (
            <ProductCard key={offerKey(o) + (o.watch?.id || "")} o={o} onHistory={onHistory} />
          ))}
        </div>
      )}
      {items.length > limit && (
        <p className="mt-3 text-sm text-muted">
          Showing {limit} of {items.length} matching records. Narrow filters to see others.
        </p>
      )}
    </section>
  );
}

function HistoryPanel({ history, onClose }) {
  const points = history.points;
  const vals = points.map((x) => x.cents);
  const lo = vals.length ? Math.min(...vals) : 0;
  const hi = vals.length ? Math.max(...vals) : 0;
  const xs = vals.map((_, i) => 78 + (vals.length === 1 ? 310 : (i * 620) / (vals.length - 1)));
  const ys = vals.map((v) => (hi === lo ? 110 : 20 + ((hi - v) * 180) / (hi - lo)));
  return (
    <div id="history-panel" className="mt-5">
      <Glass className="p-5">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-xs font-bold tracking-[0.18em] text-accent">PRICE HISTORY</p>
            <h2 className="text-lg font-semibold">{history.name}</h2>
          </div>
          <Button variant="secondary" onPress={onClose}>
            Close
          </Button>
        </div>
        <p className="text-sm text-muted">{history.note}</p>
        {vals.length > 0 && (
          <>
            <svg viewBox="0 0 720 230" role="img" aria-label={`Price history, minimum ${money(lo)}, maximum ${money(hi)}`} className="block h-auto max-h-64 w-full">
              {[0, 1, 2, 3, 4].map((i) => {
                const y = 20 + i * 45;
                return (
                  <g key={i}>
                    <line x1="78" x2="698" y1={y} y2={y} stroke="var(--color-border)" />
                    <text x="5" y={y + 4} fill="var(--color-muted)" fontSize="12">
                      {money(hi - ((hi - lo) * i) / 4)}
                    </text>
                  </g>
                );
              })}
              {vals.length > 1 && (
                <polyline points={xs.map((x, i) => `${x},${ys[i]}`).join(" ")} fill="none" stroke="var(--color-accent)" strokeWidth="3" />
              )}
              <circle cx={xs.at(-1)} cy={ys.at(-1)} r="5" fill="var(--color-accent)" />
            </svg>
            <div className="mt-3 flex flex-wrap gap-5 text-sm text-muted">
              <span>Low: {money(lo)}</span>
              <span>High: {money(hi)}</span>
              <span>Latest: {money(vals.at(-1))}</span>
              <span>Last observed: {date(points.at(-1).observed_at)}</span>
            </div>
          </>
        )}
      </Glass>
    </div>
  );
}

export default function App() {
  const [view, setView] = useState("overview");
  const [data, setData] = useState(null);
  const [status, setStatus] = useState("Loading tracker data…");
  const [filters, setFilters] = useState({ query: "", category: "", stock: "", sort: "recent" });
  const [history, setHistory] = useState(null);
  const requestId = useRef(0);
  const scrollPending = useRef(false);

  const load = useCallback(async () => {
    try {
      const d = await api("/api/overview", { fallback: "Unable to read tracker data" });
      setData(d);
      const cats = categoriesOf(d);
      setFilters((f) => (cats.includes(f.category) ? f : { ...f, category: "" }));
      setStatus(
        (d.ready ? "Updated " + new Date().toLocaleTimeString() : "Waiting for the tracker’s first scan") +
          " · " + d.watch_minutes + " min watch / " + d.discovery_minutes + " min discovery · demo listings are fictional; prices may be stale.",
      );
    } catch (e) {
      setStatus(e.message + "; retry after the tracker starts.");
    }
  }, []);

  useEffect(() => {
    load();
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (history && scrollPending.current) {
      scrollPending.current = false;
      document.getElementById("history-panel")?.scrollIntoView({ behavior: "smooth" });
    }
  }, [history]);

  const model = useMemo(() => {
    if (!data) return null;
    return { watches: buildWatches(data), discovery: data.offers.filter((o) => o.discovered), categories: categoriesOf(data) };
  }, [data]);

  function selectView(v) {
    setView(v);
    requestId.current++;
    setHistory(null);
  }

  async function showHistory(o, name) {
    const id = ++requestId.current;
    const title = name || o.title || o.product_id;
    scrollPending.current = true;
    setHistory({ name: title, points: [], note: "Loading saved observations…" });
    try {
      const points = await api("/api/history?" + new URLSearchParams({ source: o.source, product_id: o.product_id, condition: o.condition || "new" }), {
        fallback: "History unavailable",
      });
      if (id !== requestId.current) return;
      setHistory({
        name: title,
        points,
        note: points.length ? `${points.length} retained priced observation${points.length === 1 ? "" : "s"} · chronological order (equal sample spacing)` : "No priced observations yet.",
      });
    } catch (e) {
      if (id === requestId.current) setHistory((h) => ({ ...h, note: e.message }));
    }
  }

  const filtered = (items) => filterItems(items, filters);
  const showFilters = FILTERED_VIEWS.includes(view);

  function renderContent() {
    if (view === "overview")
      return (
        <>
          <Listings title="Your watchlist" items={filtered(model.watches)} limit={8} onHistory={showHistory} />
          <Listings title="Discovery candidates" items={filtered(model.discovery)} limit={12} onHistory={showHistory} />
        </>
      );
    if (view === "watch")
      return (
        <>
          <Button variant="secondary" onPress={() => selectView("settings")}>
            Manage watchlist
          </Button>
          <Listings title="Tracked products" items={filtered(model.watches)} limit={100} onHistory={showHistory} />
        </>
      );
    if (view === "discover")
      return <Listings title="Discovery candidates" items={filtered(model.discovery)} limit={100} onHistory={showHistory} />;
    if (view === "alerts")
      return (
        <>
          <h2 className="mb-3 mt-6 text-lg font-semibold">Latest events</h2>
          {data.alerts.length ? (
            <DataTable head={["Time", "Source", "Watch / query", "Event"]} rows={data.alerts.map((a) => [date(a.checked_at), a.source, a.watch_id, a.message])} />
          ) : (
            <Empty>No recorded alerts yet.</Empty>
          )}
        </>
      );
    if (view === "sources")
      return (
        <>
          <h2 className="mb-3 mt-6 text-lg font-semibold">Configured sources</h2>
          <DataTable head={["Source", "Adapter", "Enabled"]} rows={data.sources.map((s) => [s.id, s.type, s.enabled ? "Yes" : "No"])} />
          <h2 className="mb-3 mt-6 text-lg font-semibold">Adaptive collection statistics</h2>
          {data.methods.length ? (
            <DataTable
              head={["Source", "Scope", "Method", "Outcome", "Attempts", "Avg ms"]}
              rows={data.methods.map((m) => [m.source, m.scope, m.method, m.outcome, m.attempts, m.avg_ms])}
            />
          ) : (
            <Empty>No method observations yet.</Empty>
          )}
        </>
      );
    return null;
  }

  return (
    <div className="grid min-h-screen grid-cols-1 md:grid-cols-[220px_minmax(0,1fr)]">
      <aside className="glass glass-sidebar flex flex-col gap-8 p-4 md:min-h-screen">
        <div className="flex items-center gap-3">
          <span className="grid size-10 place-items-center rounded-xl bg-accent font-extrabold text-accent-foreground">PT</span>
          <div>
            <strong>Parts Tracker</strong>
            <small className="block text-[10px] tracking-widest text-muted">LOCAL MONITOR</small>
          </div>
        </div>
        <nav aria-label="Dashboard" className="grid gap-1">
          {Object.entries(VIEWS).map(([id, [name]]) => (
            <Button key={id} variant={view === id ? "secondary" : "ghost"} className="justify-start" onPress={() => selectView(id)}>
              {name}
            </Button>
          ))}
        </nav>
        <footer className="mt-auto text-sm text-muted">
          Local dashboard
          <br />
          <small>Local storage · USD</small>
        </footer>
      </aside>

      <main className="mx-auto w-full max-w-[1500px] p-5 md:p-8">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-xs font-bold tracking-[0.18em] text-accent">HARDWARE INTELLIGENCE</p>
            <h1 className="text-3xl font-bold">{VIEWS[view][0]}</h1>
            <p className="text-muted">{VIEWS[view][1]}</p>
          </div>
          <Button variant="secondary" onPress={() => load()}>
            Refresh data
          </Button>
        </header>

        <p role="status" className="glass my-4 p-3 text-sm text-muted">
          {status}
        </p>

        {model && (
          <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Metric name="Tracked watches" value={data.watches.length} />
            <Metric name="Observed offers" value={data.counts.offers || 0} />
            <Metric name="In stock (last observation)" value={data.counts.in_stock || 0} />
            <Metric name="Retained alerts" value={data.counts.alerts || 0} />
          </section>
        )}

        {showFilters && model && (
          <section className="mt-4 flex flex-wrap gap-3">
            <div className="grid min-w-[155px] flex-1 gap-1">
              <Label>Search products</Label>
              <Input type="search" placeholder="e.g. RTX 5070" aria-label="Search products" value={filters.query} onChange={(e) => setFilters({ ...filters, query: e.target.value })} />
            </div>
            <Pick
              label="Category"
              value={filters.category}
              options={[{ value: "", label: "All categories" }, ...model.categories.map((c) => ({ value: c, label: c }))]}
              onChange={(v) => setFilters({ ...filters, category: v })}
            />
            <Pick
              label="Availability"
              value={filters.stock}
              options={[
                { value: "", label: "Any stock" },
                { value: "in_stock", label: "In stock" },
                { value: "out_of_stock", label: "Out of stock" },
                { value: "unknown", label: "Unknown" },
              ]}
              onChange={(v) => setFilters({ ...filters, stock: v })}
            />
            <Pick
              label="Sort"
              value={filters.sort}
              options={[
                { value: "recent", label: "Recently checked" },
                { value: "low", label: "Lowest price" },
                { value: "high", label: "Highest price" },
              ]}
              onChange={(v) => setFilters({ ...filters, sort: v })}
            />
          </section>
        )}

        <div className="mt-2">
          {view === "settings" ? <Editor onSaved={load} /> : model && renderContent()}
        </div>

        {history && <HistoryPanel history={history} onClose={() => selectView(view)} />}
      </main>
    </div>
  );
}
