import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { api } from "../../lib/api";
import { PRODUCT_TYPES, pl, platformName } from "../../lib/format";
import { useCatalog, useDomains, useProducts } from "../../lib/queries";
import type { CatalogRow, DataProduct, Domain, ProductType, TableDetail } from "../../lib/types";
import { PageHeader, PlatformTile } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { ColumnLineageCard } from "./ColumnLineage";
import { LineageCard } from "./LineageGraph";
import { StatusBadge, TypeBadge } from "./Onboarding";
import { UsagePanel } from "./TablePage";

/*
 * Domains, laid out like Hardik's sheet: each level opens in a new column to the right, using the whole width.
 *
 *   lines of business (tabs)   browse by: domains | source systems | analytical products
 *   domains  ->  subdomains  ->  data products  ->  the product (description, tables, reports)  ->  the table
 *   the table: its columns (description and business glossary meaning), lineage, transformation lineage
 *
 * What is open lives in the address (?lob=&by=&d=&s=&p=&t=), so a view can be shared and Back works.
 * On a phone only the last column shows, with a way back.
 */

type By = "domains" | "sources" | "types";
const BY: { key: By; label: string }[] = [
  { key: "domains", label: "Domains" }, { key: "sources", label: "Source systems" }, { key: "types", label: "Analytical products" },
];
const TYPE_ORDER: ProductType[] = ["source_system", "bronze", "silver", "gold", "analytical"];

export function DomainTreePage() {
  const { allowed } = useSession();
  const domains = useDomains().data ?? [];
  const products = useProducts().data ?? [];
  const rows = useCatalog("").data ?? [];
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  const num = (k: string) => Number(params.get(k)) || 0;
  const set = (next: Record<string, string | number | null>, keep: string[]) => {
    const out: Record<string, string> = {};
    for (const k of keep) if (params.get(k)) out[k] = params.get(k)!;
    for (const [k, v] of Object.entries(next)) if (v !== null && v !== "" && v !== 0) out[k] = String(v);
    setParams(out, { replace: false });
  };

  const lobs = domains.filter(d => d.level === 1);
  const lob = lobs.find(d => d.id === num("lob")) ?? null;
  const by = (BY.find(b => b.key === get("by"))?.key ?? "domains") as By;
  const under = (id: number) => domains.filter(d => d.parent_id === id);
  const inLob = (p: DataProduct) => !lob || p.domain?.chain?.[0]?.id === lob.id || p.domain?.id === lob.id;
  const lobProducts = products.filter(inLob);
  const productTableIds = useMemo(() => new Set(lobProducts.flatMap(p => p.assets.map(a => a.table_id).filter(Boolean) as number[])), [lobProducts]);
  const lobRows = lob ? rows.filter(r => productTableIds.has(r.id)) : rows;

  const domain = domains.find(d => d.id === num("d")) ?? null;
  const sub = domains.find(d => d.id === num("s")) ?? null;
  const product = products.find(p => p.id === num("p")) ?? null;
  const tableId = num("t");

  // ---------------------------------------------------------------- the columns, left to right
  const cols: ReactNode[] = [];
  const productsIn = (d: Domain) => products.filter(p => p.domain?.id === d.id);
  const deep = (d: Domain): DataProduct[] => [...productsIn(d), ...under(d.id).flatMap(deep)];

  if (by === "domains") {
    const top = lob ? under(lob.id) : domains.filter(d => d.level === 2 || (d.level === 1 && !lobs.length));
    cols.push(
      <Column key="d" title={lob ? `Domains in ${lob.name}` : "Domains"} count={top.length} empty="No domains here yet.">
        {top.map(d => <Item key={d.id} on={domain?.id === d.id} onPick={() => set({ d: d.id }, ["lob", "by"])}
                            title={d.name} meta={[under(d.id).length && pl(under(d.id).length, "subdomain"), pl(deep(d).length, "product")]} />)}
      </Column>);
    if (domain) {
      const subs = under(domain.id), direct = productsIn(domain);
      if (subs.length) cols.push(
        <Column key="s" title={`Subdomains of ${domain.name}`} count={subs.length}>
          {subs.map(s => <Item key={s.id} on={sub?.id === s.id} onPick={() => set({ s: s.id }, ["lob", "by", "d"])}
                               title={s.name} meta={[pl(deep(s).length, "product"), pl(deep(s).reduce((n, p) => n + p.table_count, 0), "table")]} />)}
          {direct.length > 0 && <p className="m-0 px-3 pt-3 pb-1 text-xs font-semibold text-slate-600">Directly in {domain.name}</p>}
          {direct.map(p => <ProductItem key={p.id} p={p} on={product?.id === p.id} onPick={() => set({ p: p.id }, ["lob", "by", "d"])} />)}
        </Column>);
      const list = subs.length ? (sub ? deep(sub) : null) : direct;
      if (list) cols.push(
        <Column key="p" title={`Data products${sub ? ` in ${sub.name}` : ""}`} count={list.length} empty="No data products here yet.">
          {list.map(p => <ProductItem key={p.id} p={p} on={product?.id === p.id} onPick={() => set({ p: p.id }, ["lob", "by", "d", "s"])} />)}
        </Column>);
    }
  } else if (by === "types") {
    cols.push(
      <Column key="ty" title="Analytical products by type" count={TYPE_ORDER.length}>
        {TYPE_ORDER.map(ty => {
          const n = lobProducts.filter(p => p.product_type === ty).length;
          return <Item key={ty} on={get("ty") === ty} onPick={() => set({ ty }, ["lob", "by"])} title={PRODUCT_TYPES[ty].label}
                       meta={[pl(n, "product")]} hint={PRODUCT_TYPES[ty].hint} />;
        })}
      </Column>);
    const ty = get("ty") as ProductType;
    if (ty && PRODUCT_TYPES[ty]) {
      const list = lobProducts.filter(p => p.product_type === ty);
      cols.push(
        <Column key="p" title={`${PRODUCT_TYPES[ty].label} products`} count={list.length} empty="No products of this type yet.">
          {list.map(p => <ProductItem key={p.id} p={p} on={product?.id === p.id} onPick={() => set({ p: p.id }, ["lob", "by", "ty"])} />)}
        </Column>);
    }
  } else {
    const sources = groupBy(lobRows, r => r.source_name);
    cols.push(
      <Column key="src" title="Source systems" count={sources.length} empty="No tables scanned yet.">
        {sources.map(([name, list]) => (
          <Item key={name} on={get("src") === name} onPick={() => set({ src: name }, ["lob", "by"])} title={name}
                icon={<PlatformTile type={list[0].source_type} size={24} />} meta={[platformName(list[0].source_type), pl(list.length, "table")]} />))}
      </Column>);
    const srcRows = lobRows.filter(r => r.source_name === get("src"));
    if (srcRows.length) {
      const schemas = groupBy(srcRows, r => `${r.container}.${r.schema_name}`);
      cols.push(
        <Column key="sch" title={`Schemas in ${get("src")}`} count={schemas.length}>
          {schemas.map(([name, list]) => <Item key={name} on={get("sch") === name} onPick={() => set({ sch: name }, ["lob", "by", "src"])}
                                                title={name.split(".").pop()!} sub={name} meta={[pl(list.length, "table")]} />)}
        </Column>);
      const inSchema = srcRows.filter(r => `${r.container}.${r.schema_name}` === get("sch"));
      if (inSchema.length) cols.push(
        <Column key="tb" title={`Tables in ${get("sch").split(".").pop()}`} count={inSchema.length}>
          {inSchema.map(r => <TableItem key={r.id} r={r} on={tableId === r.id} onPick={() => set({ t: r.id }, ["lob", "by", "src", "sch"])} />)}
        </Column>);
    }
  }

  if (product && by !== "sources") {
    const keep = ["lob", "by", "d", "s", "ty", "p"];
    cols.push(<ProductColumn key={`prod${product.id}`} p={product} picked={tableId} onPick={t => set({ t }, keep)} />);
  }
  if (tableId) cols.push(<TableColumn key={`t${tableId}`} id={tableId} rows={rows} />);

  // the box above the columns: the deepest level picked; its links open that level or product in the columns
  const here = sub ?? domain ?? lob;
  const chain = (d: Domain): Domain[] => { const up = domains.find(x => x.id === d.parent_id); return up ? [...chain(up), d] : [d]; };
  const at = (d: Domain) => {
    const [l, dd, s] = chain(d);
    return { by: "domains", ...(l ? { lob: String(l.id) } : {}), ...(dd ? { d: String(dd.id) } : {}), ...(s ? { s: String(s.id) } : {}) };
  };
  const open = (d: Domain) => setParams(at(d), { replace: false });
  const openProduct = (p: DataProduct) => {
    const d = domains.find(x => x.id === p.domain?.id);
    setParams({ ...(d ? at(d) : { by: "domains" }), p: String(p.id) }, { replace: false });
  };

  // a newly opened column slides into view inside the strip (the page itself doesn't move); no slide for
  // people who asked for less motion
  const strip = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = strip.current;
    if (!el || el.scrollWidth <= el.clientWidth) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollTo({ left: el.scrollWidth, behavior: still ? "auto" : "smooth" });
  }, [cols.length, tableId, product?.id]);

  const back = () => {
    const order = ["t", "p", "s", "d", "sch", "src", "ty"];
    const drop = order.find(k => params.get(k));
    if (!drop) return;
    const out: Record<string, string> = {};
    params.forEach((v, k) => { if (k !== drop) out[k] = v; });
    setParams(out, { replace: false });
  };

  return (
    <>
      <PageHeader title="Domains" hint="Pick a line of business, then open a domain, a data product and a table. Each opens in a new column.">
        {allowed("domains.manage") && <Link to="/admin/domains" className="btn btn-outline btn-sm">Manage domains</Link>}
      </PageHeader>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Lines of business" className="flex min-w-0 flex-wrap gap-1.5">
          <Tab on={!lob} onClick={() => setParams({ by }, { replace: false })}>All</Tab>
          {lobs.map(l => <Tab key={l.id} on={lob?.id === l.id} onClick={() => setParams({ lob: String(l.id), by }, { replace: false })}>{l.name}</Tab>)}
        </nav>
        <div role="group" aria-label="Browse by" className="flex max-w-full items-center gap-1 overflow-x-auto rounded-xl bg-slate-100 p-1">
          {BY.map(b => (
            <button key={b.key} type="button" aria-pressed={by === b.key} onClick={() => set({ by: b.key }, ["lob"])}
                    className={`min-h-9 shrink-0 whitespace-nowrap rounded-lg border-0 px-3 text-[13px] font-medium ${by === b.key ? "bg-white text-slate-900 shadow-sm" : "bg-transparent text-slate-700 hover:text-slate-900"}`}>{b.label}</button>))}
        </div>
      </div>

      {by === "domains" && (here
        ? <DomainBox d={here} under={under(here.id)} products={deep(here)} onDomain={open} onProduct={openProduct} full />
        : lobs.length > 0 && (
          <ul aria-label="Lines of business" className="m-0 grid list-none gap-3 p-0 sm:grid-cols-2 xl:grid-cols-3">
            {lobs.map(l => <li key={l.id} className="flex"><DomainBox d={l} under={under(l.id)} products={deep(l)} onDomain={open} onProduct={openProduct} /></li>)}
          </ul>))}

      {cols.length > 1 && (
        <button type="button" onClick={back} className="btn btn-ghost btn-sm self-start md:hidden"><Icon.chevronLeft size={15} />Back</button>)}

      {(by !== "domains" || here || !lobs.length || cols.length > 1) && <div ref={strip} className="miller flex w-full min-w-0 max-w-full gap-3 overflow-x-auto pb-2 md:min-h-[520px] md:items-stretch">
        {cols}
      </div>}
    </>
  );
}

/**
 * A line of business, domain or subdomain in one box: its name, where it sits, who owns it, what it is, and what it
 * involves (the levels below it and its data products). Each of those opens in the columns.
 */
function DomainBox({ d, under, products, onDomain, onProduct, full = false }: {
  d: Domain; under: Domain[]; products: DataProduct[]; onDomain: (d: Domain) => void; onProduct: (p: DataProduct) => void; full?: boolean;
}) {
  const [all, setAll] = useState(false);
  const show = all ? products.length : full ? 8 : 4;
  const level = ["Line of business", "Domain", "Subdomain"][d.level - 1] ?? "Subdomain";
  const below = d.level === 1 ? "Domains" : "Subdomains";
  const parents = d.path.slice(0, -1);
  const mail = d.owner && /^\S+@\S+$/.test(d.owner);
  const fact = (label: string, value: ReactNode) => <div className="min-w-0"><dt className="text-xs text-slate-600">{label}</dt><dd className="m-0 mt-0.5 text-[13.5px] break-words">{value}</dd></div>;
  const chip = "inline-flex min-h-7 max-w-full cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-left text-[13px] text-slate-900 hover:border-slate-500";
  return (
    <section aria-label={`${level}: ${d.name}`} className={`card w-full px-5 py-4 ${full ? "grid gap-x-10 gap-y-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]" : "flex flex-col gap-4"}`}>
      <div className="min-w-0">
        <h2 className="m-0 text-[18px] leading-snug font-semibold">{full ? d.name : <button type="button" onClick={() => onDomain(d)} className="hit cursor-pointer border-0 bg-transparent p-0 text-left font-semibold text-brand hover:underline">{d.name}</button>}</h2>
        <p className="m-0 mt-1.5 max-w-[68ch] text-[13.5px] leading-relaxed text-slate-800">{d.description || <span className="text-muted">No description yet.</span>}</p>
        <dl className="m-0 mt-3 grid grid-cols-2 gap-x-4 gap-y-2">
          {fact("Sits in", parents.length ? `${level} in ${parents.join(" › ")}` : "Top level")}
          {fact("Owner", mail ? <a href={`mailto:${d.owner}`}>{d.owner}</a> : d.owner || <span className="text-muted">Not set</span>)}
        </dl>
      </div>
      <div className="flex min-w-0 flex-col gap-3">
        {(under.length > 0 || d.level < 3) && <div><h3 className="m-0 mb-1.5 text-xs font-semibold text-slate-600">{below} ({under.length})</h3>
          {under.length ? <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">{under.map(x => <li key={x.id} className="max-w-full"><button type="button" className={chip} onClick={() => onDomain(x)}><span className="truncate">{x.name}</span></button></li>)}</ul>
            : <p className="hint m-0">None.</p>}</div>}
        <div><h3 className="m-0 mb-1.5 text-xs font-semibold text-slate-600">Data products ({products.length})</h3>
          {products.length ? <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {products.slice(0, show).map(p => <li key={p.id} className="max-w-full"><button type="button" className={chip} onClick={() => onProduct(p)}>
              <span aria-hidden="true" className="shrink-0 text-amber-700"><Icon.product size={14} /></span><span className="truncate">{p.name}</span></button></li>)}
            {products.length > show && <li><button type="button" className="btn btn-ghost btn-sm" onClick={() => setAll(true)}>{products.length - show} more</button></li>}
          </ul> : <p className="hint m-0">None yet.</p>}</div>
      </div>
    </section>
  );
}

function groupBy<T>(xs: T[], key: (x: T) => string): [string, T[]][] {
  const m = new Map<string, T[]>();
  for (const x of xs) m.set(key(x), [...(m.get(key(x)) ?? []), x]);
  return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0]));
}

function Tab({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return <button type="button" aria-pressed={on} onClick={onClick}
                 className={`min-h-9 rounded-full border px-4 text-[13.5px] font-medium ${on ? "border-[#1B222D] bg-[#1B222D] text-white" : "border-slate-300 bg-white text-slate-800 hover:border-slate-500"}`}>{children}</button>;
}

function Column({ title, count, empty, children, wide = false }: { title: string; count?: number; empty?: string; children: ReactNode; wide?: boolean }) {
  const has = Array.isArray(children) ? children.flat().some(Boolean) : !!children;
  return (
    <section aria-label={title} className={`miller-col card flex min-w-0 shrink-0 flex-col overflow-hidden ${wide ? "w-[460px] max-w-full grow" : "w-[236px] max-w-full"}`}>
      <h2 className="m-0 flex items-baseline justify-between gap-2 border-b border-slate-100 px-4 py-3 text-[13.5px] font-semibold text-slate-900">
        <span className="min-w-0 truncate">{title}</span>{count !== undefined && <span className="shrink-0 text-xs font-normal text-muted">{count}</span>}</h2>
      <div className="min-h-0 flex-1 overflow-y-auto p-1.5 lg:max-h-[calc(100vh-330px)]">
        {has ? children : <p className="m-0 px-3 py-4 text-[13.5px] text-muted">{empty ?? "Nothing here yet."}</p>}
      </div>
    </section>
  );
}

function Item({ on, onPick, title, sub, meta = [], hint, icon }: {
  on: boolean; onPick: () => void; title: string; sub?: string; meta?: (string | number | false | null | undefined)[]; hint?: string; icon?: ReactNode;
}) {
  const facts = meta.filter(Boolean).join(" · ");
  return (
    <button type="button" onClick={onPick} aria-current={on ? "true" : undefined} title={hint}
            className={`flex w-full min-h-11 cursor-pointer items-center gap-2.5 rounded-lg border-0 px-3 py-2 text-left ${on ? "bg-[#1B222D] text-white" : "bg-transparent text-slate-900 hover:bg-slate-50"}`}>
      {icon}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-[14px] font-medium">{title}</span>
        {(sub || facts) && <span className={`block truncate text-xs ${on ? "text-[#C9D2DE]" : "text-slate-600"}`}>{sub ? `${sub}${facts ? " · " : ""}` : ""}{facts}</span>}
      </span>
      <span aria-hidden="true" className={on ? "text-[#B8D896]" : "text-slate-400"}><Icon.chevronRight size={15} /></span>
    </button>
  );
}

function ProductItem({ p, on, onPick }: { p: DataProduct; on: boolean; onPick: () => void }) {
  const reports = p.assets.filter(a => a.asset_type === "report").length;
  return <Item on={on} onPick={onPick} title={p.name} icon={<span className={on ? "text-[#B8D896]" : "text-amber-700"}><Icon.product size={16} /></span>}
               meta={[p.status === "certified" ? "Certified" : p.status === "draft" ? "Draft" : "In review", pl(p.table_count - reports, "table"), reports && pl(reports, "report")]} />;
}

function TableItem({ r, on, onPick }: { r: CatalogRow; on: boolean; onPick: () => void }) {
  return <Item on={on} onPick={onPick} title={r.table_name} icon={<span className={on ? "text-[#B8D896]" : "text-slate-500"}><Icon.table size={15} /></span>}
               meta={[r.asset_type === "report" ? "Report" : r.column_count ? pl(r.column_count, "column") : null]} />;
}

/** The data product: what it is for, then its tables and reports (each opens on the right). */
function ProductColumn({ p, picked, onPick }: { p: DataProduct; picked: number; onPick: (tableId: number) => void }) {
  const tables = p.assets.filter(a => a.asset_type !== "report"), reports = p.assets.filter(a => a.asset_type === "report");
  const list = (items: typeof tables, kind: string) => items.map(a => (
    <Item key={`${a.source_system_id}-${a.full_name}`} on={picked === a.table_id} onPick={() => a.table_id && onPick(a.table_id)}
          title={a.table_name} sub={a.missing ? "No longer in the source" : undefined}
          icon={<span className={picked === a.table_id ? "text-[#B8D896]" : "text-slate-500"}>{kind === "report" ? <Icon.report size={15} /> : <Icon.table size={15} />}</span>} />));
  return (
    <section aria-label={`Data product ${p.name}`} className="miller-col card flex w-[300px] max-w-full shrink-0 flex-col overflow-hidden">
      <div className="border-b border-slate-100 px-4 py-3.5">
        <p className="m-0 text-xs font-semibold text-slate-600">Data product</p>
        <h2 className="m-0 mt-0.5 text-[17px] font-semibold leading-snug">{p.name}</h2>
        <div className="mt-2 flex flex-wrap gap-1.5"><StatusBadge status={p.status} /><TypeBadge type={p.product_type} /></div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-1.5 lg:max-h-[calc(100vh-330px)]">
        <div className="px-3 pt-2 pb-3">
          <h3 className="m-0 text-xs font-semibold text-slate-600">Description</h3>
          <p className="m-0 mt-1 text-[13.5px] leading-relaxed text-slate-800">{p.description || p.purpose || <span className="text-muted">No description yet.</span>}</p>
          <dl className="m-0 mt-3 grid grid-cols-2 gap-x-3 gap-y-2 text-[13px]">
            <div className="min-w-0"><dt className="text-xs text-slate-600">Owner</dt><dd className="m-0 truncate">{p.owner || "Not set"}</dd></div>
            <div className="min-w-0"><dt className="text-xs text-slate-600">Domain</dt><dd className="m-0 truncate">{p.domain ? (p.domain.path ?? [p.domain.name]).slice(-1)[0] : "None"}</dd></div>
          </dl>
          <div className="mt-3 flex flex-wrap gap-2"><Link to={`/products/${p.id}`} className="btn btn-outline btn-sm">Open data product</Link></div>
        </div>
        <h3 className="m-0 px-3 pt-2 pb-1 text-xs font-semibold text-slate-600">Tables ({tables.length})</h3>
        {tables.length ? list(tables, "table") : <p className="m-0 px-3 pb-2 text-[13px] text-muted">No tables yet.</p>}
        <h3 className="m-0 px-3 pt-3 pb-1 text-xs font-semibold text-slate-600">Reports ({reports.length})</h3>
        {reports.length ? list(reports, "report") : <p className="m-0 px-3 pb-2 text-[13px] text-muted">No reports in this product.</p>}
      </div>
    </section>
  );
}

/** The table: its columns with their description and business glossary meaning, its lineage, and what builds it. */
function TableColumn({ id, rows }: { id: number; rows: CatalogRow[] }) {
  const q = useQuery({ queryKey: ["table", id], queryFn: () => api<TableDetail>(`/api/catalog/tables/${id}`) });
  const t = q.data;
  const report = t?.asset_type === "report";
  const upstream = t ? [...new Set(t.lineage.filter(l => l.target_full_name === t.full_name && l.source_full_name !== t.full_name).map(l => l.source_full_name))] : [];
  const downstream = t ? [...new Set(t.lineage.filter(l => l.source_full_name === t.full_name && l.target_full_name !== t.full_name).map(l => l.target_full_name))] : [];
  void rows;
  return (
    <section aria-label={t ? `${report ? "Report" : "Table"} ${t.table_name}` : "Table"} className="miller-col flex w-[540px] max-w-full shrink-0 grow flex-col gap-3">
      {!t ? <div className="card px-5 py-5 text-[13.5px] text-muted">{q.error ? q.error.message : "Loading…"}</div> : <>
        <div className="card px-5 py-4">
          <p className="m-0 text-xs font-semibold text-slate-600">{report ? "Report" : "Table"} · {platformName(t.source_type)}</p>
          <h2 className="m-0 mt-0.5 flex items-center gap-2 text-[18px] font-semibold"><PlatformTile type={t.source_type} size={24} />
            <span className="min-w-0 break-words">{t.table_name}</span></h2>
          <p className="mono m-0 mt-1 text-xs break-all text-slate-600">{t.full_name}</p>
          <p className="m-0 mt-2.5 text-[13.5px] leading-relaxed text-slate-800">{t.description || <span className="text-muted">No description yet.</span>}</p>
          <div className="mt-3 flex flex-wrap gap-2"><Link to={`/catalog/${t.id}`} className="btn btn-outline btn-sm">Open table page</Link></div>
        </div>

        {!report && (
          <div className="card overflow-hidden">
            <h3 className="m-0 border-b border-slate-100 px-5 py-3 text-[14px] font-semibold">Columns ({t.columns.length})</h3>
            <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Columns, with their description and business glossary meaning">
              <table className="tbl min-w-[560px]">
                <caption className="sr-only">Columns of {t.table_name}</caption>
                <thead><tr><th>Column</th><th>Description</th><th>Business glossary</th></tr></thead>
                <tbody>{t.columns.map(c => (
                  <tr key={c.column_name}>
                    <td className="align-top whitespace-nowrap"><span className="mono text-[12.5px] font-semibold">{c.column_name}</span>
                      <span className="block text-[11.5px] text-slate-600">{c.data_type}</span></td>
                    <td className="align-top text-[13px] text-slate-800">{c.description || <span className="text-muted">None yet</span>}</td>
                    <td className="align-top text-[13px]">{c.term
                      ? <><span className="font-semibold text-slate-900">{c.term.name}</span><span className="block text-slate-700">{c.term.definition}</span></>
                      : <span className="text-muted">Not linked</span>}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          </div>)}

        <LineageCard t={t} upstream={upstream} downstream={downstream} />
        {!report && <ColumnLineageCard t={t} />}
        {!report && <UsagePanel t={t} side="writes" />}
      </>}
    </section>
  );
}
