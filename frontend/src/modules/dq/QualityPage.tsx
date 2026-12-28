import { useMemo, useState } from "react";
import { Link } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { post } from "../../lib/api";
import { ago, dqCanCheck, pl } from "../../lib/format";
import { useCatalog, useDomains, useDqDetailsRuns, useDqOverview, useDqRollups, useProducts } from "../../lib/queries";
import type { DqRollup } from "../../lib/types";
import { Empty, PageHeader, RunStatusPill } from "../../ui/bits";
import { CountUp, ScoreRing, TrendLine, band, pct } from "../../ui/Quality";
import { errorText, useToast } from "../../ui/Toast";

/** Every table with DQX checks, worst score first, so the tables that need attention are on top. */
export function QualityPage() {
  const q = useDqOverview();
  const rows = q.data ?? [];
  const scored = rows.filter(r => r.score !== null);
  const poor = scored.filter(r => r.score! < 80).length;
  const look = scored.filter(r => r.score! >= 80 && r.score! < 95).length;
  const waiting = rows.reduce((n, r) => n + r.suggested, 0);

  return (
    <>
      <PageHeader title="Data quality" hint="Databricks DQX checks on each table, and the share of rows that pass them. Worst first." />

      <dl className="m-0 grid gap-3 grid-stats">
        <Stat label="Tables checked" value={scored.length} />
        <Stat label="Poor (under 80%)" value={poor} tone={poor ? "text-red-800" : undefined} />
        <Stat label="Worth a look (80–95%)" value={look} tone={look ? "text-amber-900" : undefined} />
        <Stat label="Suggestions to review" value={waiting} />
      </dl>

      <Rollups />

      <section className="card overflow-hidden" aria-labelledby="dq-tables">
        <h2 id="dq-tables" className="sr-only">Tables with checks</h2>
        {q.isLoading ? <p role="status" className="hint m-0 px-5 py-8">Loading…</p>
          : q.error ? <Empty title="Couldn't load data quality">{q.error.message}</Empty>
          : !rows.length ? (
            <Empty title="No tables have checks yet">
              Open a Databricks table in <Link to="/catalog">Data discovery</Link>, go to its Quality tab and choose Suggest checks.
              DQX looks at the data and proposes checks; a data steward accepts them and runs them.
            </Empty>
          ) : (
            <ul className="m-0 list-none divide-y divide-slate-100 p-0">
              {rows.map(r => {
                const name = r.full_name.split(".").pop()!;
                const b = r.score !== null ? band(r.score) : null;
                return (
                  <li key={`${r.source_system_id}:${r.full_name}`} className="flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-4">
                    <ScoreRing score={r.score} label={r.active ? "Not run yet" : "No checks on"} />
                    <div className="min-w-[200px] flex-1">
                      <div className="text-[15px] font-semibold break-all">
                        {r.table_id ? <Link to={`/catalog/${r.table_id}?tab=quality`} className="hit">{name}</Link> : name}</div>
                      <div className="mono truncate text-xs text-muted" title={r.full_name}>{r.full_name}</div>
                      {!r.table_id && <div className="text-xs text-muted">No longer in the catalog</div>}
                    </div>
                    <div className="min-w-[160px] text-[13px] text-slate-700">
                      {r.score !== null ? <>
                        <div className="font-semibold" style={{ color: b!.text }}>{pct(r.score)} pass · {b!.name}</div>
                        <div className="text-muted">{(r.rows_failed ?? 0).toLocaleString()} of {(r.rows_checked ?? 0).toLocaleString()} rows fail · {ago(r.checked_at)}</div>
                      </> : <div className="text-muted">Not run yet</div>}
                    </div>
                    <div className="w-[110px]"><TrendLine values={r.history.length > 1 ? r.history : []} label={`${name} score trend`} /></div>
                    <div className="min-w-[120px] text-right text-[13px]">
                      <div>{pl(r.active, "check")} on</div>
                      {r.suggested > 0 && <div className="font-medium text-sky-800">{pl(r.suggested, "suggestion")}</div>}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
      </section>

      <SizeAndFreshness />
    </>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className="card px-5 py-4">
      <dt className="text-[13px] text-muted">{label}</dt>
      <dd className={`m-0 mt-1 text-2xl font-semibold tabular-nums ${tone ?? "text-slate-900"}`}><CountUp value={value} /></dd>
    </div>
  );
}

/** Score per data product and per line of business, from their tables' latest check runs. */
function Rollups() {
  const r = useDqRollups().data;
  const products = useProducts().data ?? [];
  const domains = useDomains().data ?? [];
  if (!r) return null;
  const rows = (items: { id: number; name: string; sub?: string }[], map: Record<string, DqRollup>) =>
    items.map(i => ({ ...i, r: map[String(i.id)] })).filter(x => x.r?.tables)
      .sort((a, b) => (a.r.score ?? 101) - (b.r.score ?? 101) || a.name.localeCompare(b.name));
  const byProduct = rows(products.map(p => ({ id: p.id, name: p.name })), r.products);
  const byDomain = rows(domains.map(d => ({ id: d.id, name: d.name, sub: d.path.length > 1 ? d.path.slice(0, -1).join(" › ") : undefined })), r.domains);
  if (!byProduct.length && !byDomain.length) return null;
  const List = ({ id, title, items, hint }: { id: string; title: string; hint: string; items: ReturnType<typeof rows> }) => (
    <section className="card overflow-hidden" aria-labelledby={id}>
      <div className="border-b border-slate-100 px-5 py-4">
        <h2 id={id} className="m-0 text-base font-semibold">{title}</h2>
        <p className="hint m-0 mt-0.5">{hint}</p>
      </div>
      {!items.length ? <p className="hint m-0 px-5 py-4">None yet.</p> : (
        <ul className="m-0 list-none divide-y divide-slate-100 p-0">
          {items.map(x => (
            <li key={x.id} className="flex items-center gap-4 px-5 py-3">
              <ScoreRing score={x.r.score} size={44} label="Not checked" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-semibold">{x.name}</span>
                {x.sub && <span className="block truncate text-xs text-muted">{x.sub}</span>}
                <span className="block text-xs text-muted">{x.r.tables_checked} of {pl(x.r.tables, "table")} checked
                  {x.r.worst && x.r.worst.score < 100 && <> · lowest <Link to={`/catalog/${x.r.worst.table_id}?tab=quality`} className="hit">{x.r.worst.name}</Link> ({pct(x.r.worst.score)})</>}</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <List id="dq-products" title="By data product" items={byProduct} hint="Share of checked rows that pass, across the product's tables." />
      <List id="dq-domains" title="By domain" items={byDomain} hint="Includes every level below each domain." />
    </div>
  );
}

/** Size, rows and last data change, read for a whole Databricks schema in one run. */
export function SizeAndFreshness() {
  const { allowed } = useSession();
  const qc = useQueryClient();
  const toast = useToast();
  const tables = useCatalog("").data ?? [];
  const runs = useDqDetailsRuns().data ?? [];
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);
  const schemas = useMemo(() => {
    const m = new Map<string, { source_system_id: number; container: string; schema_name: string; label: string; n: number }>();
    for (const t of tables) {
      if (!dqCanCheck(t.source_type) || t.asset_type === "report") continue;
      const k = `${t.source_system_id}|${t.container}|${t.schema_name}`;
      const e = m.get(k) ?? { source_system_id: t.source_system_id, container: t.container, schema_name: t.schema_name, label: `${t.container}.${t.schema_name} (${t.source_name})`, n: 0 };
      e.n++; m.set(k, e);
    }
    return [...m.entries()].sort((a, b) => a[1].label.localeCompare(b[1].label));
  }, [tables]);
  const going = runs.find(r => r.status === "running");
  const start = async () => {
    const s = schemas.find(([k]) => k === pick)?.[1];
    if (!s) return;
    setBusy(true);
    try {
      await post("/api/dq/details", { source_system_id: s.source_system_id, container: s.container, schema_name: s.schema_name });
      toast(`Reading size and freshness of ${pl(s.n, "table")}. It takes a few minutes.`);
    } catch (e) { toast(errorText(e), true); }
    finally { setBusy(false); qc.invalidateQueries({ queryKey: ["dq-details-runs"] }); }
  };
  if (!schemas.length) return null;
  return (
    <section className="card overflow-hidden" aria-labelledby="dq-fresh">
      <div className="border-b border-slate-100 px-5 py-4">
        <h2 id="dq-fresh" className="m-0 text-base font-semibold">Size and freshness</h2>
        <p className="hint m-0 mt-0.5">Size, rows and when each table's data last changed, for Discover and the table pages. Every DQX run also updates its own table.</p>
      </div>
      <div className="flex flex-wrap items-end gap-3 px-5 py-4">
        <label className="flex min-w-[240px] flex-1 flex-col gap-1.5"><span className="label">Databricks schema</span>
          <select className="input" value={pick} onChange={e => setPick(e.target.value)} disabled={!allowed("dq.manage")}>
            <option value="">Choose</option>
            {schemas.map(([k, s]) => <option key={k} value={k}>{s.label} · {pl(s.n, "table")}</option>)}
          </select></label>
        <button type="button" className="btn btn-secondary" disabled={!pick || busy || !!going || !allowed("dq.manage")} onClick={start}>
          {going ? "Updating…" : "Update now"}</button>
        {!allowed("dq.manage") && <p className="hint m-0 basis-full">Admins and data engineers can update a whole schema.</p>}
      </div>
      {runs.length > 0 && (
        <ul className="m-0 list-none divide-y divide-slate-100 border-t border-slate-100 p-0 text-[13px]">
          {runs.slice(0, 4).map(r => (
            <li key={r.id} className="flex flex-wrap items-center gap-3 px-5 py-2.5">
              <RunStatusPill status={r.status} />
              <span className="mono min-w-0 flex-1 truncate">{(r.table_full_name ?? "").replace(/\.\*$/, "")}</span>
              <span className="min-w-0 basis-full text-slate-700 sm:basis-auto">{r.status === "running" ? `started ${ago(r.started_at)}` : r.message}</span>
              {r.run_url && <a href={r.run_url} target="_blank" rel="noreferrer">Databricks</a>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
