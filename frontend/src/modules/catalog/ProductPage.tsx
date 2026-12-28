import { useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { api, del } from "../../lib/api";
import { REFRESH, ago, pl, platformName, scopeOf } from "../../lib/format";
import { useDqRollups, useInvalidate, useProduct } from "../../lib/queries";
import type { CatalogRow, Dimension } from "../../lib/types";
import { Empty, PlatformTile } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { DimensionBars } from "../../ui/Dimensions";
import { ScoreRing } from "../../ui/Quality";
import { errorText, useToast } from "../../ui/Toast";
import { ProductWizard } from "./ProductWizard";
import { RequestAccessButton } from "./RequestAccess";
import { OnboardingStrip, StatusBadge, TypeBadge } from "./Onboarding";

/** One data product: why it exists, who owns it, where it applies, what it's made of, and how far its
 *  onboarding has got (tables described, profiled, checked, published, certified). */
export function ProductPage() {
  const id = Number(useLocation().pathname.split("/").pop());
  const q = useProduct(id);
  const dqOn = useSession().moduleOn("dq");
  const rollup = useDqRollups(dqOn).data?.products?.[String(id)];
  const [editing, setEditing] = useState(false);
  const navigate = useNavigate();
  const toast = useToast();
  const invalidate = useInvalidate();
  const p = q.data;

  if (q.error) return <><h1 className="m-0 text-[26px] font-semibold tracking-tight">Data product not found</h1>
    <div className="card"><Empty title="Couldn't open this data product">{q.error.message} <Link to="/products">Back to data products</Link></Empty></div></>;
  if (!p) return <div className="card"><Empty title="Loading…" /></div>;

  const remove = async () => {
    if (!confirm(`Delete the data product ${p.name}? Its tables stay in the catalog.`)) return;
    try { await del(`/api/data-products/${p.id}`); toast(`${p.name} deleted.`); invalidate(); navigate("/products"); }
    catch (e) { toast(errorText(e), true); }
  };

  return (
    <div className="flex flex-col gap-5">
      <nav className="crumbs text-[13px]" aria-label="Breadcrumb"><Link to="/products">Data products</Link> <span aria-hidden="true">/</span> <span aria-current="page">{p.name}</span></nav>

      <section className="card flex flex-wrap items-start gap-6 px-[26px] py-6">
        <div className="grid h-14 w-14 shrink-0 place-items-center rounded-2xl bg-brand-soft text-brand"><Icon.product size={26} /></div>
        <div className="min-w-0 flex-[1_1_420px]">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="m-0 text-[26px] leading-tight font-semibold tracking-tight">{p.name}</h1>
            <StatusBadge status={p.status} /><TypeBadge type={p.product_type} />
          </div>
          {p.domain && <p className="mt-1.5 mb-0 text-[13px] font-medium text-slate-700" aria-label="Domain">
            {(p.domain.path ?? [p.domain.name]).join(" / ")}</p>}
          <p className="mt-1 mb-0 text-[13px] text-muted">
            {pl(p.table_count, "table")}{p.refresh ? <> · refreshes {REFRESH[p.refresh].toLowerCase()}</> : null}
            {p.updated_at ? <> · updated <time dateTime={p.updated_at} title={new Date(p.updated_at).toLocaleString()}>{ago(p.updated_at)}</time></> : null}
          </p>
          {(p.regions.length > 0 || p.markets.length > 0) && (
            <ul className="m-0 mt-3 flex list-none flex-wrap gap-1.5 p-0" aria-label="Regions and markets">
              {p.regions.map(r => <li key={r.id} className="tag gap-1 bg-sky-100 font-semibold text-sky-900"><Icon.globe size={12} />{r.name}</li>)}
              {p.markets.map(m => <li key={m.id} className="tag bg-sky-50 font-medium text-sky-900">{m.name}</li>)}
            </ul>)}
        </div>
        <div className="flex shrink-0 items-center gap-4">
          {dqOn && <div className="flex flex-col items-center gap-0.5"><ScoreRing score={rollup?.score} size={58} label="No checks yet" />
            <span className="text-[11px] text-muted">{rollup?.tables_checked ? `${rollup.tables_checked} of ${rollup.tables} checked` : "Not checked"}</span></div>}
          <div className="flex flex-col gap-2">
            {p.can_manage ? <>
              <button type="button" className="btn btn-outline" onClick={() => setEditing(true)}><Icon.edit size={16} />Edit</button>
              <button type="button" className="btn btn-danger btn-sm" onClick={remove}>Delete</button>
            </> : <RequestAccessButton target={{ data_product_id: p.id, name: p.name }} />}
          </div>
        </div>
      </section>

      <OnboardingStrip product={p} />

      <div className="flex flex-wrap items-start gap-5">
        <section className="card min-w-0 flex-[2_1_480px] px-6 py-5" aria-labelledby="plan">
          <h2 id="plan" className="m-0 mb-1 text-base font-semibold">Business plan</h2>
          <dl className="m-0">
            <Item label="Business description">{p.purpose}</Item>
            <Item label="Domain">{p.domain ? (p.domain.path ?? [p.domain.name]).join(" / ") : null}</Item>
            <Item label="Who uses it">{p.used_by}</Item>
            <Item label="How often it refreshes">{p.refresh ? REFRESH[p.refresh] : null}</Item>
            <Item label="Notes">{p.description}</Item>
          </dl>
        </section>
        <section className="card min-w-0 flex-[1_1_260px] px-6 py-5" aria-labelledby="owner">
          <h2 id="owner" className="m-0 mb-1 text-base font-semibold">Owner</h2>
          <p className="m-0 text-sm">{p.owner || <span className="text-muted">Not set</span>}</p>
          <p className="hint mt-2 mb-0">The owner decides access requests. Product owners and data stewards with rights are assigned in User management.</p>
        </section>
      </div>

      {dqOn && rollup?.dimensions && Object.keys(rollup.dimensions).length > 0 && (
        <section className="card px-6 py-5" aria-labelledby="dims">
          <h2 id="dims" className="m-0 text-base font-semibold">Quality by dimension</h2>
          <p className="hint m-0 mt-1 mb-4">Across this product's checked tables, weighted by rows. A dimension counts only tables whose latest run measured it.</p>
          <DimensionBars rows={(Object.entries(rollup.dimensions) as [Dimension, { score: number | null }][])
            .map(([key, d]) => ({ key, score: d.score }))} />
        </section>
      )}

      <section className="card overflow-hidden" aria-labelledby="assets">
        <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
          <h2 id="assets" className="m-0 text-base font-semibold">Tables and reports <span className="font-normal text-muted">({p.table_count})</span></h2>
        </div>
        {!p.assets.length && !p.schemas.length && <Empty title="Nothing in this product yet" />}
        <ul className="m-0 list-none p-0">
          {p.assets.map(a => (
            <li key={a.full_name} className="flex items-center gap-3 border-b border-slate-100 px-6 py-3 last:border-b-0">
              <PlatformTile type={a.source_type} size={30} />
              <span className="min-w-0 flex-1">
                {a.table_id ? <Link to={`/catalog/${a.table_id}`} className="block truncate text-sm leading-6 font-semibold">{a.table_name}</Link>
                  : <span className="block truncate text-sm font-semibold text-slate-500">{a.table_name}</span>}
                <span className="mono block truncate text-xs text-muted">{a.full_name}</span>
              </span>
              {a.asset_type === "report" && <span className="tag bg-violet-100 text-violet-900">Report</span>}
              {a.missing && <span className="tag bg-amber-100 text-amber-900" title="Not in the catalog right now: not scanned yet, or removed from the source">Missing</span>}
              <span className="shrink-0 text-xs text-muted max-sm:hidden">{platformName(a.source_type)} · {a.source_name}</span>
            </li>))}
          {p.schemas.map(s => (
            <li key={s.cadence_source_id} className="border-b border-slate-100 px-6 py-3 last:border-b-0">
              <div className="flex items-center gap-3">
                <PlatformTile type={s.source_type} size={30} />
                <span className="min-w-0 flex-1"><span className="block text-sm font-semibold">Whole schema <span className="mono">{scopeOf(s)}</span></span>
                  <span className="block text-xs text-muted">{platformName(s.source_type)} · {s.source_name} · {pl(s.table_count, "table")}, including future ones</span></span>
              </div>
              <SchemaTables scheduleId={s.cadence_source_id} total={s.table_count} />
            </li>))}
        </ul>
      </section>
      {p.can_manage && <ProductWizard open={editing} edit={p} onClose={() => setEditing(false)} />}
    </div>
  );
}

function Item({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap gap-x-6 gap-y-1 border-b border-slate-100 py-3 last:border-b-0">
      <dt className="w-[180px] shrink-0 text-[13px] font-semibold text-slate-600">{label}</dt>
      <dd className="m-0 min-w-0 flex-[1_1_260px] text-sm leading-relaxed whitespace-pre-line">{children || <span className="text-muted">Not set</span>}</dd>
    </div>
  );
}

/** The first tables of a whole schema in the product (one small request, not the whole catalog). */
function SchemaTables({ scheduleId, total }: { scheduleId: number; total: number }) {
  const shown = 40;
  const q = useQuery({ queryKey: ["schema-tables", scheduleId],
                       queryFn: () => api<CatalogRow[]>(`/api/catalog/tables?schedule_id=${scheduleId}&limit=${shown}`) });
  const rows = q.data ?? [];
  if (!rows.length) return null;
  return (
    <ul className="m-0 mt-2 ml-[42px] flex list-none flex-wrap gap-x-4 gap-y-1 p-0 text-[13px]">
      {rows.map(t => <li key={t.id}><Link to={`/catalog/${t.id}`} className="hit">{t.table_name}</Link></li>)}
      {total > shown && <li className="text-muted">and {(total - shown).toLocaleString()} more</li>}
    </ul>
  );
}
