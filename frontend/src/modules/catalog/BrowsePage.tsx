import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { PRODUCT_TYPES, ago, names, pl, platformName } from "../../lib/format";
import { useSession } from "../../app/session";
import { useCatalog, useDomains, useDqScores, useDqStats, useMarkets, useProducts, useSla, useUsage } from "../../lib/queries";
import type { CatalogRow, DqScore, ProductType } from "../../lib/types";
import { ScoreRing } from "../../ui/Quality";
import { Empty, PageHeader, PlatformTile } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { TableCard } from "./TableCard";

/** Wait until typing pauses before searching. */
function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}
const PAGE = 48;
type View = "schemas" | "cards" | "list";
const VIEWS: View[] = ["schemas", "cards", "list"];
const savedView = (): View => { try { const v = localStorage.getItem("mc.browseView") as View; return VIEWS.includes(v) ? v : "schemas"; } catch { return "schemas"; } };
const groupKey = (t: CatalogRow) => `${t.source_system_id}|${t.container}.${t.schema_name}`;

type Kind = "" | "data" | "report";
const typeOf = (t: CatalogRow) => [t.asset_type, t.format].filter(Boolean).join(", ");

// Every verified table, grouped by schema. The search box keeps its text in the URL (?q=), so a search can be shared.
export function BrowsePage() {
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const [source, setSource] = useState("");
  // ?type=report (Home's Reports scope) or ?type=data: reports are Power BI reports, data is everything else
  const [kind, setKind] = useState<Kind>(() => (params.get("type") === "report" || params.get("type") === "data") ? params.get("type") as Kind : "");
  const [view, setView] = useState<View>(savedView);
  const [schema, setSchema] = useState(params.get("schema") ?? "");    // an open schema card: "source id|catalog.schema"
  const [limit, setLimit] = useState(PAGE);
  const dqOn = useSession().moduleOn("dq");
  const dqScores = useDqScores(dqOn).data ?? {};
  const dqStats = useDqStats(dqOn).data ?? {};
  const usage = useUsage().data ?? {};
  const sla = useSla().data ?? {};
  // the sketch's discovery filters: line of business > domain > subdomain, and the product type
  const domains = useDomains().data ?? [];
  const products = useProducts().data ?? [];
  const [lob, setLob] = useState(Number(params.get("lob") ?? 0));
  const [dom, setDom] = useState(Number(params.get("domain") ?? 0));
  const [sub, setSub] = useState(Number(params.get("sub") ?? 0));
  const [ptype, setPtype] = useState<ProductType | "">((params.get("ptype") ?? "") as ProductType | "");
  const [where, setWhere] = useState(Number(params.get("where") ?? 0));    // a region or market id
  const places = useMarkets().data;
  const fid = useId();
  const parentOf = useMemo(() => new Map(domains.map(d => [d.id, d.parent_id])), [domains]);
  const typeOfProduct = useMemo(() => new Map(products.map(p => [p.id, p.product_type])), [products]);
  const up = (id: number) => { const out: number[] = []; for (let c: number | null | undefined = id; c != null && !out.includes(c); c = parentOf.get(c)) out.push(c); return out; };
  const inDomain = sub || dom || lob;
  const pickView = (v: View) => { setView(v); try { localStorage.setItem("mc.browseView", v); } catch { /* private mode */ } };
  const query = useDebounced(q);
  useEffect(() => setLimit(PAGE), [query, source, kind, inDomain, ptype, where, schema]);
  useEffect(() => {   // keep the URL in step, so a search can be shared
    const next: Record<string, string> = {};
    if (query.trim()) next.q = query.trim();
    if (kind) next.type = kind;
    if (lob) next.lob = String(lob);
    if (dom) next.domain = String(dom);
    if (sub) next.sub = String(sub);
    if (ptype) next.ptype = ptype;
    if (where) next.where = String(where);
    if (schema) next.schema = schema;
    setParams(next, { replace: true });
  }, [query, kind, lob, dom, sub, ptype, where, schema]);
  const catalog = useCatalog(query);
  const rows = catalog.data ?? [];
  const sources = useMemo(() => [...new Set(rows.map(t => t.source_name))].sort(), [rows]);
  const isReport = (t: CatalogRow) => t.asset_type === "report";
  const reports = rows.filter(isReport).length;
  // where: a region also finds products tagged only with its markets (same as the Data products page)
  const placeOfProduct = useMemo(() => new Map(products.map(p => [p.id, new Set([...p.regions.map(r => r.id), ...p.markets.map(m => m.id),
    ...p.markets.map(m => m.region_id).filter((x): x is number => x != null)])])), [products]);
  const matches = (t: CatalogRow, skip: "domain" | "type" | "where" | "kind" | "") =>
    (skip === "kind" || !kind || (kind === "report") === isReport(t))
    && (skip === "domain" || !inDomain || t.domains.some(d => d.id != null && up(d.id).includes(inDomain)))
    && (skip === "type" || !ptype || t.data_products.some(p => typeOfProduct.get(p.id) === ptype))
    && (skip === "where" || !where || t.data_products.some(p => placeOfProduct.get(p.id)?.has(where)));
  const ofKind = rows.filter(t => matches(t, ""));
  const shown = ofKind.filter(t => !source || t.source_name === source);
  const groups = useMemo(() => {
    const g = new Map<string, CatalogRow[]>();
    for (const t of shown) g.set(groupKey(t), [...(g.get(groupKey(t)) ?? []), t]);
    return [...g.values()];
  }, [shown]);
  // schema cards: a search shows the matching tables straight away; an open schema shows its own tables
  const openGroup = schema ? groups.find(l => groupKey(l[0]) === schema) ?? null : null;
  const asCards = view === "cards" || (view === "schemas" && (!!query.trim() || !!openGroup));
  const cardRows = view === "schemas" && openGroup && !query.trim() ? openGroup : shown;

  return (
    <>
      <PageHeader title="Data discovery" hint="Tables, views and reports from verified scans, with who owns them and where they come from." />
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="flex h-11 max-w-[560px] flex-[1_1_280px] items-center gap-2 rounded-full border border-field bg-white px-4 field-wrap">
          <span className="text-muted"><Icon.search size={16} /></span>
          <label htmlFor="browse-q" className="sr-only">Search tables</label>
          <input id="browse-q" type="search" value={q} onChange={e => setQ(e.target.value)} placeholder="Search tables and descriptions"
                 className="min-w-0 flex-1 border-0 bg-transparent text-sm outline-none" />
        </div>
        <span className="text-[13px] text-muted" aria-live="polite">
          {view === "schemas" && !query.trim() && !openGroup ? `${pl(groups.length, "schema")}, ${pl(shown.length, "table")}` : pl(asCards ? cardRows.length : shown.length, "result")}</span>
        <div role="group" aria-label="View" className="ml-auto flex gap-1.5">
          <button type="button" className="chip-filter" aria-pressed={view === "schemas"} onClick={() => pickView("schemas")}>Schemas</button>
          <button type="button" className="chip-filter" aria-pressed={view === "cards"} onClick={() => { pickView("cards"); setSchema(""); }}>Tables</button>
          <button type="button" className="chip-filter" aria-pressed={view === "list"} onClick={() => { pickView("list"); setSchema(""); }}>List</button>
        </div>
      </div>

      <div className="grid items-start gap-5 lg:grid-cols-[1fr_280px]">
      <aside aria-label="Filters" className="card flex flex-col gap-4 px-4 py-4 lg:sticky lg:top-[84px] lg:order-2">
        <div className="flex items-center justify-between">
          <h2 className="m-0 text-[15px] font-semibold">Filters</h2>
          {(inDomain || ptype || source || where || kind) && <button type="button" className="btn btn-ghost btn-sm"
            onClick={() => { setLob(0); setDom(0); setSub(0); setPtype(""); setSource(""); setWhere(0); setKind(""); }}>Clear all</button>}
        </div>
        {domains.length > 0 && <>
        <FilterGroup label="Domain">
          <Select id={`${fid}-lob`} label="Line of business" value={lob} onChange={v => { setLob(v); setDom(0); setSub(0); }}
                  options={domains.filter(d => d.level === 1).map(d => [d.id, d.name])} />
          <Select id={`${fid}-dom`} label="Domain" value={dom} disabled={!lob} onChange={v => { setDom(v); setSub(0); }}
                  options={domains.filter(d => lob && d.parent_id === lob).map(d => [d.id, d.name])} />
        </FilterGroup>
        <FilterGroup label="Subdomain">
          <Select id={`${fid}-sub`} label="Subdomain" value={sub} disabled={!dom} onChange={setSub} hideLabel
                  options={domains.filter(d => dom && d.parent_id === dom).map(d => [d.id, d.name])} />
        </FilterGroup>
        </>}
        <FilterGroup label="Source">
          <Radios name={`${fid}-src`} value={source} onChange={setSource}
                  options={[["", "All sources", ofKind.length], ...sources.filter(x => ofKind.some(t => t.source_name === x))
                    .map(x => [x, x, ofKind.filter(t => t.source_name === x).length] as [string, string, number])]} />
        </FilterGroup>
        <FilterGroup label="Analytical (product type)">
          <Radios name={`${fid}-type`} value={ptype} onChange={v => setPtype(v as ProductType | "")}
                  options={[["", "Any type", null], ...Object.entries(PRODUCT_TYPES).map(([k, t]) =>
                    [k, t.label, rows.filter(r => matches(r, "type") && r.data_products.some(p => typeOfProduct.get(p.id) === k)).length] as [string, string, number])]} />
        </FilterGroup>
        {((places?.regions.length ?? 0) + (places?.markets.length ?? 0)) > 0 && <FilterGroup label="Where (region or market)">
          <Select id={`${fid}-where`} label="Where" value={where} onChange={setWhere} hideLabel
                  options={[...(places?.regions ?? []).map(r => [r.id, r.name] as [number, string]),
                            ...(places?.markets ?? []).map(m => [m.id, `${m.name}${m.region_id ? ` (${places?.regions.find(r => r.id === m.region_id)?.name ?? ""})` : ""}`] as [number, string])]} />
        </FilterGroup>}
        {(reports > 0 || kind) && (
          <FilterGroup label="Kind">
            <Radios name={`${fid}-kind`} value={kind} onChange={v => setKind(v as Kind)}
                    options={[["", "Everything", rows.filter(r => matches(r, "kind")).length], ["data", "Data", rows.filter(r => matches(r, "kind") && !isReport(r)).length],
                              ["report", "Reports", rows.filter(r => matches(r, "kind") && isReport(r)).length]]} />
          </FilterGroup>)}
      </aside>
      <div className="flex min-w-0 flex-col gap-5 lg:order-1">
      {!catalog.isLoading && !shown.length && (
        <div className="card">
          {kind === "report" && !q.trim() ? <Empty title="No reports yet">Reports appear after a Power BI source is scanned and verified, under Admin portal, Connectors.</Empty>
            : q.trim() || inDomain || ptype || where || source ? <Empty title={q.trim() ? `Nothing verified matches "${q.trim()}"` : "Nothing matches these filters"}>Try part of the name, or clear the search or filters.</Empty>
            : <Empty title="The catalog is empty">Tables appear here after a scan is verified. Start under Admin portal, Connectors.</Empty>}
        </div>
      )}
      {view === "schemas" && !asCards && shown.length > 0 && (
        <section aria-labelledby="schemas-h" className="flex flex-col gap-4">
          <h2 id="schemas-h" className="sr-only">Schemas</h2>
          <ul className="grid grid-schema-cards m-0 list-none gap-4 p-0">
            {groups.map(list => <SchemaCard key={groupKey(list[0])} list={list} dqOn={dqOn} scores={dqScores} onOpen={() => setSchema(groupKey(list[0]))} />)}
          </ul>
        </section>
      )}
      {asCards && cardRows.length > 0 && (
        <section aria-labelledby="cards-h" className="flex flex-col gap-4">
          {view === "schemas" && openGroup && !query.trim() ? (
            <div className="flex flex-wrap items-center gap-3">
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSchema("")}><Icon.chevronLeft size={15} />All schemas</button>
              <PlatformTile type={openGroup[0].source_type} size={28} />
              <h2 id="cards-h" className="mono m-0 min-w-0 truncate font-sans text-[17px] font-semibold">{openGroup[0].container}.{openGroup[0].schema_name}</h2>
              <span className="text-[13px] text-muted">{openGroup[0].source_name} · {pl(openGroup.length, "table")}</span>
            </div>
          ) : <h2 id="cards-h" className="sr-only">Tables</h2>}
          <ul className="grid grid-table-cards m-0 list-none gap-4 p-0">
            {cardRows.slice(0, limit).map(t => <TableCard key={t.id} t={t} dqOn={dqOn} dq={dqScores[String(t.id)]} stats={dqStats[String(t.id)]} usage={usage[String(t.id)]} sla={sla[String(t.id)]} />)}
          </ul>
          {cardRows.length > limit && (
            <div className="flex items-center justify-center gap-3 text-sm text-muted">
              Showing {limit} of {cardRows.length}
              <button type="button" className="btn btn-secondary" onClick={() => setLimit(limit + PAGE)}>Show {Math.min(PAGE, cardRows.length - limit)} more</button>
            </div>
          )}
        </section>
      )}
      {view === "list" && groups.map(list => {
        const first = list[0];
        return (
          <section key={`${first.source_system_id}-${first.container}-${first.schema_name}`} className="card overflow-hidden">
            <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-4">
              <PlatformTile type={first.source_type} size={34} />
              <div className="min-w-0 flex-1">
                <h2 className="mono m-0 truncate font-sans text-[15px] font-semibold">{first.container}.{first.schema_name}</h2>
                <div className="text-xs text-muted">{first.source_name} · {platformName(first.source_type)}
                  {first.data_products.length > 0 && <> · {first.data_products.map(p => p.name).join(", ")}</>}</div>
              </div>
              <dl className="m-0 flex flex-wrap gap-x-5 gap-y-1 text-xs">
                <div className="flex gap-1.5"><dt className="text-muted">Owner</dt><dd className="m-0 font-medium">{names(first.owners) || <span className="font-normal text-muted">Not assigned</span>}</dd></div>
                <div className="flex gap-1.5"><dt className="text-muted">Steward</dt><dd className="m-0 font-medium">{names(first.stewards) || <span className="font-normal text-muted">Not assigned</span>}</dd></div>
                <div className="text-muted">{pl(list.length, "table")}</div>
              </dl>
            </div>
            <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={`Tables in ${first.container}.${first.schema_name}`}><table className="tbl min-w-[560px]"><caption className="sr-only">{`Tables in ${first.container}.${first.schema_name}`}</caption>
                <thead><tr><th>Table</th><th>Type</th><th className="text-right">Columns</th><th>Scanned</th></tr></thead>
                <tbody>
                  {list.map(t => (
                    <tr key={t.id}>
                      <td><Link to={`/catalog/${t.id}`} className="hit mono font-semibold">{t.table_name}</Link>
                        {t.description && <div className="mt-0.5 max-w-[520px] truncate text-xs text-muted">{t.description}</div>}</td>
                      <td className="text-muted">{typeOf(t) || "—"}</td>
                      <td className="text-right tabular-nums">{t.column_count}</td>
                      <td className="text-muted">{ago(t.scanned_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        );
      })}
      </div>
      </div>
    </>
  );
}

/** One schema as a card: where it lives, what's in it, which data products use it and how its quality looks. */
function SchemaCard({ list, dqOn, scores, onOpen }: { list: CatalogRow[]; dqOn: boolean; scores: Record<string, DqScore>; onOpen: () => void }) {
  const first = list[0];
  const products = [...new Map(list.flatMap(t => t.data_products).map(p => [p.id, p])).values()];
  const reports = list.filter(t => t.asset_type === "report").length;
  const columns = list.reduce((n, t) => n + (t.column_count || 0), 0);
  const measured = list.map(t => scores[String(t.id)]?.score).filter((x): x is number => typeof x === "number");
  const avg = measured.length ? measured.reduce((a, b) => a + b, 0) / measured.length : null;
  const latest = list.reduce((a, t) => (t.scanned_at > a ? t.scanned_at : a), first.scanned_at);
  const domain = list.find(t => t.domains.length)?.domains[0]?.path.join(" › ");
  const owners = names([...new Map(list.flatMap(t => t.owners).map(p => [p.email ?? p.name, p])).values()]);
  return (
    <li className="min-w-0">
      <button type="button" onClick={onOpen} className="card lift flex h-full w-full min-w-0 flex-col gap-3 p-5 text-left text-ink hover:border-slate-300">
        <span className="flex w-full items-start gap-3">
          <PlatformTile type={first.source_type} size={36} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[17px] leading-tight font-semibold tracking-tight">{first.schema_name}</span>
            <span className="mono block truncate text-xs text-muted">{first.container} · {first.source_name}</span>
          </span>
          {dqOn && measured.length > 0 && <ScoreRing score={avg} size={52} />}
        </span>
        <span className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-slate-700">
          <span><b className="font-semibold tabular-nums">{list.length - reports}</b> {list.length - reports === 1 ? "table" : "tables"}</span>
          {reports > 0 && <span><b className="font-semibold tabular-nums">{reports}</b> {reports === 1 ? "report" : "reports"}</span>}
          <span><b className="font-semibold tabular-nums">{columns}</b> columns</span>
          {dqOn && <span className="text-muted">{measured.length ? `${measured.length} of ${list.length} checked` : "Not checked yet"}</span>}
        </span>
        <span className="flex flex-col gap-1">
          {list.slice(0, 4).map(t => (
            <span key={t.id} className="flex min-w-0 items-center gap-2 text-[13px]">
              <span className="shrink-0 text-muted">{t.asset_type === "report" ? <Icon.report size={14} /> : <Icon.table size={14} />}</span>
              <span className="mono truncate">{t.table_name}</span></span>))}
          {list.length > 4 && <span className="text-xs text-muted">and {list.length - 4} more</span>}
        </span>
        <span className="mt-auto flex flex-col gap-1 border-t border-slate-100 pt-3 text-xs text-muted">
          {products.length > 0 && <span className="truncate"><span className="font-medium text-slate-700">Data products</span> {products.map(p => p.name).join(", ")}</span>}
          {domain && <span className="truncate"><span className="font-medium text-slate-700">Domain</span> {domain}</span>}
          <span className="truncate">{owners ? <><span className="font-medium text-slate-700">Owner</span> {owners}</> : "No owner yet"} · scanned {ago(latest)}</span>
        </span>
      </button>
    </li>
  );
}

function FilterGroup({ label, children }: { label: string; children: ReactNode }) {
  return <fieldset className="m-0 flex min-w-0 flex-col gap-2 border-0 border-t border-slate-100 p-0 pt-3">
    <legend className="float-left mb-1 w-full p-0 text-[12.5px] font-semibold text-slate-600">{label}</legend>
    <div className="clear-both flex flex-col gap-2">{children}</div></fieldset>;
}

function Select<T extends string | number>({ id, label, value, options, onChange, disabled = false, hideLabel = false }: {
  id: string; label: string; value: T; options: [T, string][]; onChange: (v: T) => void; disabled?: boolean; hideLabel?: boolean;
}) {
  const numeric = typeof value === "number";
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "text-[12px] text-slate-600"}>{label}</label>
      <select id={id} className="input h-9 py-0 text-[13px]" value={value} disabled={disabled || (!options.length && !value)}
              onChange={e => onChange((numeric ? Number(e.target.value) : e.target.value) as T)}>
        <option value={numeric ? 0 : ""}>{!options.length && !disabled ? "None yet" : "All"}</option>
        {options.map(([v, l]) => <option key={String(v)} value={v}>{l}</option>)}
      </select>
    </div>
  );
}

function Radios({ name, value, options, onChange }: { name: string; value: string; options: [string, string, number | null][]; onChange: (v: string) => void }) {
  return (
    <div className="flex flex-col gap-0.5">
      {options.map(([v, l, n]) => (
        <label key={v || "all"} className={`flex min-h-8 cursor-pointer items-center gap-2.5 rounded-lg px-2 text-[13.5px] ${value === v ? "bg-brand-soft font-semibold text-brand" : "hover:bg-slate-50"}`}>
          <input type="radio" name={name} className="h-4 w-4 shrink-0 accent-brand" checked={value === v} onChange={() => onChange(v)} />
          <span className="min-w-0 flex-1 truncate">{l}</span>{n != null && <span className="text-xs text-muted tabular-nums">{n}</span>}
        </label>))}
    </div>
  );
}
