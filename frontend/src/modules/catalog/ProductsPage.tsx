import { useId } from "react";
import { Link, useSearchParams } from "react-router";
import { useSession } from "../../app/session";
import { PRODUCT_TYPES, REFRESH, STATUS, pl } from "../../lib/format";
import { useDomains, useDqRollups, useMarkets, useProducts } from "../../lib/queries";
import type { DataProduct, ProductStatus, ProductType } from "../../lib/types";
import { Empty, FilterSelect, PageHeader, PlatformTile } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { ScoreRing } from "../../ui/Quality";
import { StatusBadge, TypeBadge } from "./Onboarding";

const sourcesOf = (p: DataProduct) => [...new Set([...p.assets.map(a => a.source_name), ...p.schemas.map(s => s.source_name)])];
const domainIds = (p: DataProduct) => p.domain?.chain?.map(c => c.id) ?? (p.domain ? [p.domain.id] : []);

/** Data products: data packaged for a business purpose, with an owner. Filter by line of business, domain and
 *  subdomain, product type, source, status, and region or market. */
export function ProductsPage() {
  const { allowed } = useSession();
  const [params, setParams] = useSearchParams();
  const q = (params.get("q") ?? "").toLowerCase();
  const place = Number(params.get("place") ?? 0);           // a region or market id
  const dqOn = useSession().moduleOn("dq");
  const rollups = useDqRollups(dqOn).data?.products ?? {};
  const lists = useMarkets().data;
  const all = useProducts().data ?? [];
  const regionOf = new Map((lists?.markets ?? []).map(m => [m.id, m.region_id]));
  const inPlace = (p: DataProduct) => !place || p.regions.some(r => r.id === place) || p.markets.some(m => m.id === place)
    || p.markets.some(m => regionOf.get(m.id) === place);          // a market's region counts for that region
  const domains = useDomains().data ?? [];
  const lob = Number(params.get("lob") ?? 0), dom = Number(params.get("domain") ?? 0), sub = Number(params.get("sub") ?? 0);
  const ptype = (params.get("type") ?? "") as ProductType | "", status = (params.get("status") ?? "") as ProductStatus | "";
  const source = params.get("source") ?? "";
  const inDomain = sub || dom || lob;
  const products = all.filter(p => inPlace(p) && (!q || `${p.name} ${p.purpose ?? ""} ${p.description ?? ""} ${p.owner ?? ""}`.toLowerCase().includes(q))
    && (!inDomain || domainIds(p).includes(inDomain)) && (!ptype || p.product_type === ptype) && (!status || p.status === status)
    && (!source || sourcesOf(p).includes(source)));
  const filtering = !!(q || place || inDomain || ptype || status || source);
  /** Change one filter; picking a higher domain level clears the levels under it. */
  const setFilter = (key: string, value: string | number) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, String(value)); else next.delete(key);
    if (key === "lob") { next.delete("domain"); next.delete("sub"); }
    if (key === "domain") next.delete("sub");
    setParams(Object.fromEntries(next), { replace: true });
  };
  const clearAll = () => setParams({}, { replace: true });
  const sources = [...new Set(all.flatMap(sourcesOf))].sort((a, b) => a.localeCompare(b));
  const fid = useId();
  const places = [...(lists?.regions ?? []), ...(lists?.markets ?? [])].filter(m => m.product_count > 0 || m.id === place);
  const setPlace = (id: number) => { const next = new URLSearchParams(params); if (id) next.set("place", String(id)); else next.delete("place"); setParams(Object.fromEntries(next), { replace: true }); };

  return (
    <>
      <PageHeader title="Data products" hint="Data packaged for a business purpose, each with an owner who is accountable for it.">
        {allowed("products.create") && <Link to="/onboard/new" className="btn btn-primary btn-lg"><Icon.plus size={16} />Onboard a data product</Link>}
      </PageHeader>

      {all.length > 0 && (
        <div role="group" aria-label="Filter data products" className="card flex flex-wrap items-end gap-3 px-4 py-3">
          <FilterSelect id={`${fid}-lob`} label="Line of business" value={lob} onChange={v => setFilter("lob", v)}
                  options={domains.filter(d => d.level === 1).map(d => [d.id, d.name])} />
          <FilterSelect id={`${fid}-dom`} label="Domain" value={dom} onChange={v => setFilter("domain", v)} disabled={!lob}
                  options={domains.filter(d => lob && d.parent_id === lob).map(d => [d.id, d.name])} />
          <FilterSelect id={`${fid}-sub`} label="Subdomain" value={sub} onChange={v => setFilter("sub", v)} disabled={!dom}
                  options={domains.filter(d => dom && d.parent_id === dom).map(d => [d.id, d.name])} />
          <FilterSelect id={`${fid}-type`} label="Product type" value={ptype} onChange={v => setFilter("type", v)}
                  options={Object.entries(PRODUCT_TYPES).map(([k, t]) => [k, t.label])} />
          <FilterSelect id={`${fid}-src`} label="Source" value={source} onChange={v => setFilter("source", v)} options={sources.map(x => [x, x])} />
          <FilterSelect id={`${fid}-st`} label="Status" value={status} onChange={v => setFilter("status", v)}
                  options={Object.entries(STATUS).map(([k, t]) => [k, t.label])} />
          {filtering && <button type="button" className="btn btn-ghost btn-sm mb-0.5" onClick={clearAll}>Clear filters</button>}
          <span className="ml-auto self-center text-[13px] text-muted" aria-live="polite">{pl(products.length, "product")}</span>
        </div>)}

      {places.length > 0 && (
        <div role="group" aria-label="Filter by region or market" className="flex flex-wrap items-center gap-2">
          {allowed("domains.manage") && <Link to="/admin/markets" className="hit order-last ml-auto py-1 text-[13px]">Manage regions and markets</Link>}
          <span className="text-[13px] font-semibold text-slate-600">Where:</span>
          <button type="button" aria-pressed={!place} onClick={() => setPlace(0)}
                  className="chip-filter">Everywhere</button>
          {places.map(m => (
            <button key={m.id} type="button" aria-pressed={place === m.id} onClick={() => setPlace(place === m.id ? 0 : m.id)}
                    className="chip-filter inline-flex items-center gap-1.5">
              {m.kind === "region" && <Icon.globe size={13} />}{m.name}</button>))}
        </div>)}

      {!products.length && (
        <div className="card"><Empty title={filtering ? "No data products match" : "No data products yet"}>
          {filtering ? <>Try other filters, or <button type="button" className="hit border-0 bg-transparent p-0 font-semibold text-brand" onClick={clearAll}>clear them</button>.</> : allowed("products.create")
            ? "Onboard one: its domain, business description, type, sources and tables."
            : "Admins and product owners create them."}</Empty></div>
      )}
      <div className="grid grid-cards-wide gap-4">
        {products.map(p => {
          const r = rollups[String(p.id)];
          const sources = [...new Set([...p.assets.map(a => a.source_type), ...p.schemas.map(s => s.source_type)])];
          return (
            <article key={p.id} className="card lift flex flex-col gap-3 p-5">
              <div className="flex items-start gap-3">
                <div className="grid h-[42px] w-[42px] shrink-0 place-items-center rounded-[11px] bg-brand-soft text-brand"><Icon.product size={20} /></div>
                <div className="min-w-0 flex-1">
                  <h2 className="m-0 text-base font-semibold"><Link to={`/products/${p.id}`} className="hit">{p.name}</Link></h2>
                  <div className="mt-0.5 text-xs text-muted">{p.owner ? `Owned by ${p.owner}` : "No owner set"}</div>
                  {p.domain && <div className="mt-0.5 truncate text-xs font-medium text-slate-600" title={(p.domain.path ?? [p.domain.name]).join(" / ")}>
                    {(p.domain.path ?? [p.domain.name]).join(" / ")}</div>}
                </div>
                {dqOn && (
                  <div className="flex shrink-0 flex-col items-center gap-0.5" title={r?.worst ? `Lowest: ${r.worst.name} at ${r.worst.score}%` : undefined}>
                    <ScoreRing score={r?.score} size={46} label="No checks yet" />
                    <span className="text-[11px] text-muted">{r?.tables_checked ? `${r.tables_checked} of ${r.tables} checked` : "Not checked"}</span>
                  </div>)}
              </div>
              <div className="flex flex-wrap gap-1.5"><StatusBadge status={p.status} /><TypeBadge type={p.product_type} /></div>
              <p className="clamp-2 m-0 text-[13.5px] leading-relaxed text-slate-800">
                {p.purpose || p.description || <span className="text-muted">No business question written yet</span>}</p>
              {(p.regions.length > 0 || p.markets.length > 0) && (
                <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="Regions and markets">
                  {p.regions.map(x => <li key={x.id} className="tag gap-1 bg-sky-100 font-semibold text-sky-900"><Icon.globe size={11} />{x.name}</li>)}
                  {p.markets.slice(0, 6).map(x => <li key={x.id} className="tag bg-sky-50 font-medium text-sky-900">{x.name}</li>)}
                  {p.markets.length > 6 && <li className="self-center text-xs text-muted">+{p.markets.length - 6}</li>}
                </ul>)}
              <div className="mt-auto flex items-center gap-2 border-t border-slate-100 pt-3 text-xs text-muted">
                <span className="flex -space-x-1.5" aria-hidden="true">{sources.slice(0, 4).map(s => <PlatformTile key={s} type={s} size={22} />)}</span>
                <span>{pl(p.table_count, "table")}{p.assets.some(a => a.asset_type === "report") ? ` · ${pl(p.assets.filter(a => a.asset_type === "report").length, "report")}` : ""}</span>
                {p.refresh && <span className="ml-auto">Refreshes {REFRESH[p.refresh].toLowerCase()}</span>}
              </div>
            </article>
          );
        })}
      </div>
    </>
  );
}

