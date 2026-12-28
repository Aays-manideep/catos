import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { del, patch, post } from "../../lib/api";
import { pl } from "../../lib/format";
import { useInvalidate, useMarkets } from "../../lib/queries";
import type { Market } from "../../lib/types";
import { Empty, PageHeader } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

/**
 * The lists data products pick "where it applies" from: regions (APAC, EMEA...) and markets (India, UAE...),
 * a market optionally inside a region. Kept by admins so filters stay clean (no "UAE" vs "U.A.E.").
 */
export function MarketsPage() {
  const q = useMarkets();
  const regions = q.data?.regions ?? [], markets = q.data?.markets ?? [];
  return (
    <>
      <nav className="crumbs text-[13px]" aria-label="Breadcrumb"><Link to="/products">Data products</Link> <span aria-hidden="true">/</span> <span aria-current="page">Regions and markets</span></nav>
      <PageHeader title="Regions and markets" hint="Values are added while creating a data product. Here you can rename, move or delete them; every data product using one updates." />
      {q.error && <div className="card"><Empty title="Couldn't load the lists">{q.error.message}</Empty></div>}
      <div className="flex flex-wrap items-start gap-5">
        <List kind="region" title="Regions" items={regions} regions={regions} placeholder="e.g. APAC" />
        <List kind="market" title="Markets" items={markets} regions={regions} placeholder="e.g. India" />
      </div>
    </>
  );
}

function List({ kind, title, items, regions, placeholder }: {
  kind: "region" | "market"; title: string; items: Market[]; regions: Market[]; placeholder: string;
}) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const [name, setName] = useState("");
  const [region, setRegion] = useState(0);
  const [error, setError] = useState("");
  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) { setError(`Type the ${kind}'s name first.`); return; }
    try {
      await post("/api/markets", { kind, name: name.trim(), region_id: kind === "market" && region ? region : null });
      toast(`Added ${name.trim()}.`); setName(""); setError(""); invalidate();
    } catch (err) { setError(errorText(err)); }
  };
  const inputId = `${kind}-name`;
  return (
    <section className="card min-w-0 flex-[1_1_380px] overflow-hidden" aria-labelledby={`${kind}-title`}>
      <div className="border-b border-slate-100 px-5 py-4">
        <h2 id={`${kind}-title`} className="m-0 text-base font-semibold">{title} <span className="font-normal text-muted">({items.length})</span></h2>
        <form onSubmit={add} className="mt-3 flex flex-wrap items-end gap-2">
          <div className="flex min-w-[160px] flex-1 flex-col gap-1.5">
            <label htmlFor={inputId} className="label">New {kind}</label>
            <input id={inputId} className="input" maxLength={100} placeholder={placeholder} value={name}
                   aria-invalid={!!error || undefined} onChange={e => { setName(e.target.value); setError(""); }} />
          </div>
          {kind === "market" && (
            <div className="flex flex-col gap-1.5"><label htmlFor="market-region" className="label">In region</label>
              <select id="market-region" className="input" value={region} onChange={e => setRegion(Number(e.target.value))}>
                <option value={0}>No region</option>{regions.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></div>)}
          <button type="submit" className="btn btn-primary"><Icon.plus size={15} />Add</button>
        </form>
        {error && <p role="alert" className="m-0 mt-2 text-[13px] font-medium text-red-800">{error}</p>}
      </div>
      {!items.length ? <Empty title={`No ${kind}s yet`} /> : (
        <ul className="m-0 list-none p-0">{items.map(m => <Row key={m.id} m={m} regions={regions} />)}</ul>)}
    </section>
  );
}

function Row({ m, regions }: { m: Market; regions: Market[] }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(m.name);
  const save = async (body: Record<string, unknown>, done: string) => {
    try { await patch(`/api/markets/${m.id}`, body); toast(done); setEditing(false); invalidate(); }
    catch (err) { toast(errorText(err), true); }
  };
  const remove = async () => {
    const used = m.product_count ? ` ${pl(m.product_count, "data product")} will no longer show it.` : "";
    if (!confirm(`Delete ${m.name}?${used}`)) return;
    try { await del(`/api/markets/${m.id}`); toast(`Deleted ${m.name}.`); invalidate(); }
    catch (err) { toast(errorText(err), true); }
  };
  return (
    <li className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3 last:border-b-0">
      {editing ? (
        <form className="flex flex-1 items-center gap-2" onSubmit={e => { e.preventDefault(); save({ name }, `Renamed to ${name.trim()}.`); }}>
          <label className="sr-only" htmlFor={`rename-${m.id}`}>New name for {m.name}</label>
          <input id={`rename-${m.id}`} autoFocus className="input h-9 flex-1" maxLength={100} value={name} onChange={e => setName(e.target.value)}
                 onKeyDown={e => { if (e.key === "Escape") { setEditing(false); setName(m.name); } }} />
          <button type="submit" className="btn btn-primary btn-sm">Save</button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => { setEditing(false); setName(m.name); }}>Cancel</button>
        </form>
      ) : (
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-1.5 text-sm font-semibold">{m.kind === "region" && <Icon.globe size={14} />}{m.name}</span>
          <span className="block text-xs text-muted">{m.product_count ? `Used by ${pl(m.product_count, "data product")}` : "Not used yet"}</span>
        </span>
      )}
      {!editing && m.kind === "market" && (
        <>
          <label className="sr-only" htmlFor={`region-${m.id}`}>Region of {m.name}</label>
          <select id={`region-${m.id}`} className="input h-9 w-auto text-[13px]" value={m.region_id ?? 0}
                  onChange={e => save({ region_id: Number(e.target.value) }, `Moved ${m.name}.`)}>
            <option value={0}>No region</option>{regions.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select>
        </>)}
      {!editing && <span className="flex gap-1">
        <button type="button" className="icon-btn h-9 w-9" aria-label={`Rename ${m.name}`} onClick={() => setEditing(true)}><Icon.edit size={15} /></button>
        <button type="button" className="icon-btn h-9 w-9 text-red-800" aria-label={`Delete ${m.name}`} onClick={remove}><Icon.trash size={15} /></button>
      </span>}
    </li>
  );
}
