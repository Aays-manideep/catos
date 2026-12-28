import { useEffect, useId, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { api, patch, post } from "../../lib/api";
import { PRODUCT_TYPES, REFRESH, pl, scopeOf } from "../../lib/format";
import { useDomains, useInvalidate, useMarkets, useSchedules } from "../../lib/queries";
import type { CatalogRow, DataProduct, Domain, ProductType, Refresh } from "../../lib/types";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { PlatformTile } from "../../ui/bits";
import { errorText, useToast } from "../../ui/Toast";

const STEPS = ["Product details", "Owner", "Sources and tables", "Regions and markets", "Review"] as const;
export type Picked = Pick<CatalogRow, "id" | "full_name" | "table_name" | "source_name" | "source_type" | "asset_type">;

/**
 * Onboard a data product step by step (Hardik's sketch): its name, place in the domain tree, business description
 * and product type; who owns it; its sources, schemas and tables; where it applies; then a last look.
 * It's saved as a draft: the product page then walks through describing the tables, profiling, rules and
 * publishing. Editing opens the same steps, filled in.
 */
export function ProductWizard({ open, edit, onClose, onSaved }: {
  open: boolean; edit?: DataProduct; onClose: () => void; onSaved?: (p: DataProduct) => void;
}) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const [step, setStep] = useState(0);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [f, setF] = useState({ name: "", purpose: "", description: "", used_by: "", refresh: "" as Refresh | "", owner: "",
                               product_type: "" as ProductType | "" });
  const [domainId, setDomainId] = useState<number | null>(null);
  const [tables, setTables] = useState<Map<number, Picked>>(new Map());
  const [schemas, setSchemas] = useState<number[]>([]);
  const [markets, setMarkets] = useState<number[]>([]);

  useEffect(() => {
    if (!open) return;
    setStep(0); setError("");
    setF({ name: edit?.name ?? "", purpose: edit?.purpose ?? "", description: edit?.description ?? "",
           used_by: edit?.used_by ?? "", refresh: edit?.refresh ?? "", owner: edit?.owner ?? "",
           product_type: edit?.product_type ?? "" });
    setDomainId(edit?.domain?.id ?? null);
    setTables(new Map((edit?.assets ?? []).filter(a => a.table_id).map(a => [a.table_id!, {
      id: a.table_id!, full_name: a.full_name, table_name: a.table_name, source_name: a.source_name,
      source_type: a.source_type, asset_type: a.asset_type ?? "table" }])));
    setSchemas((edit?.schemas ?? []).map(s => s.cadence_source_id));
    setMarkets([...(edit?.regions ?? []), ...(edit?.markets ?? [])].map(m => m.id));
  }, [open, edit]);

  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => { setF(v => ({ ...v, [k]: e.target.value })); setError(""); };
  const missing = (edit?.assets ?? []).filter(a => a.missing);

  /** What has to be true before moving on from a step. */
  const problem = (s: number): string => {
    if (s === 0 && !f.name.trim()) return "Give the data product a name.";
    if (s === 0 && !f.purpose.trim()) return "Write the business description: what it's for and the question it answers.";
    if (s === 0 && !f.product_type) return "Pick the product type.";
    if (s === 2 && !tables.size && !schemas.length) return "Pick at least one table, report or schema.";
    return "";
  };
  const go = (to: number) => {
    for (let s = step; s < to; s++) { const p = problem(s); if (p) { setStep(s); setError(p); return; } }
    setError(""); setStep(to);
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (step < STEPS.length - 1) { go(step + 1); return; }
    for (let s = 0; s < STEPS.length; s++) { const p = problem(s); if (p) { setStep(s); setError(p); return; } }
    const body = { ...f, name: f.name.trim(), refresh: f.refresh || null, product_type: f.product_type || null,
                   domain_id: domainId, table_ids: [...tables.keys()], cadence_source_ids: schemas, market_ids: markets };
    setSaving(true);
    try {
      const p = edit ? await patch<DataProduct>(`/api/data-products/${edit.id}`, body)
                     : await post<DataProduct>("/api/data-products", body);
      toast(edit ? `Saved ${p.name}.` : `${p.name} saved as a draft with ${pl(p.table_count, "table")}. Next: describe its tables.`);
      invalidate();
      onSaved?.(p);
      onClose();
    } catch (err) { setError(errorText(err)); }
    finally { setSaving(false); }
  };

  const last = step === STEPS.length - 1;
  return (
    <Drawer center width={760} open={open} onClose={onClose} title={edit ? `Edit ${edit.name}` : "New data product"}
            sub={edit ? "Changes save straight away. A certified product whose tables change goes back for review."
                      : "Data packaged for a business purpose, with someone accountable for it. It starts as a draft."}
            top={<Steps step={step} onPick={go} />}
            foot={<>
              <button type="button" className="btn btn-ghost btn-lg" onClick={step ? () => { setError(""); setStep(step - 1); } : onClose}>
                {step ? <><Icon.chevronLeft size={16} />Back</> : "Cancel"}</button>
              <div className="flex-1" />
              <span className="text-[13px] text-muted max-sm:hidden">Step {step + 1} of {STEPS.length}</span>
              <button type="submit" form="product-wizard" className="btn btn-primary btn-lg" disabled={saving}>
                {last ? (saving ? "Saving…" : edit ? "Save changes" : "Save as draft") : <>Next<Icon.chevronRight size={16} /></>}</button>
            </>}>
      <form id="product-wizard" onSubmit={submit} className="flex flex-col gap-[18px]" noValidate>
        <h3 className="m-0 text-lg font-semibold" aria-live="polite">{STEPS[step]}</h3>
        {error && <p role="alert" className="m-0 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] font-medium text-red-900">{error}</p>}

        {step === 0 && <>
          <Field label="Name" hint="The business name people will search for, e.g. Order to cash.">
            {id => <input id={id} className="input" maxLength={100} value={f.name} onChange={set("name")} autoFocus />}</Field>
          <DomainPicker value={domainId} onChange={id => { setDomainId(id); setError(""); }} />
          <Field label="Business description" hint="Why it exists: the decision or report it makes possible, in business words.">
            {id => <textarea id={id} className="input h-auto min-h-[84px] resize-y py-2.5" maxLength={4000} value={f.purpose} onChange={set("purpose")}
                             placeholder="e.g. How quickly do online orders turn into cash, by market?" />}</Field>
          <TypePicker value={f.product_type} onChange={v => { setF(x => ({ ...x, product_type: v })); setError(""); }} />
          <Field label="Who uses it" optional hint="Teams, dashboards or models that rely on it.">
            {id => <input id={id} className="input" maxLength={2000} value={f.used_by} onChange={set("used_by")} placeholder="e.g. Finance ops, the weekly cash dashboard" />}</Field>
          <Field label="How often it refreshes" optional hint="How often its data changes, so people know how fresh to expect it.">
            {id => <select id={id} className="input" value={f.refresh} onChange={set("refresh")}>
              <option value="">Not set</option>{Object.entries(REFRESH).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>}</Field>
          <Field label="Notes" optional hint="Anything else people should know: what's in it, known gaps, how to use it.">
            {id => <textarea id={id} className="input h-auto min-h-[70px] resize-y py-2.5" maxLength={4000} value={f.description} onChange={set("description")} />}</Field>
        </>}

        {step === 1 && <OwnerStep owner={f.owner} onChange={set("owner")} />}

        {step === 2 && <AssetStep tables={tables} setTables={t => { setTables(t); setError(""); }}
                                  schemas={schemas} setSchemas={s => { setSchemas(s); setError(""); }} missing={missing.length} />}

        {step === 3 && <MarketStep picked={markets} setPicked={setMarkets} />}

        {step === 4 && <Review f={f} domainId={domainId} tables={[...tables.values()]} schemas={schemas} markets={markets} missing={missing.length} onEdit={setStep} />}
      </form>
    </Drawer>
  );
}

function Steps({ step, onPick }: { step: number; onPick: (s: number) => void }) {
  return (
    <ol className="m-0 flex list-none gap-1 overflow-x-auto p-0" aria-label="Steps">
      {STEPS.map((label, i) => (
        <li key={label} className="shrink-0">
          <button type="button" onClick={() => onPick(i)} aria-current={i === step ? "step" : undefined}
                  className={`flex cursor-pointer items-center gap-2 rounded-full border-0 px-3 py-1.5 text-[13px] font-medium ${i === step ? "bg-brand text-white" : i < step ? "bg-brand-soft text-brand" : "bg-slate-100 text-slate-600"}`}>
            <span className={`grid h-5 w-5 place-items-center rounded-full text-[11px] font-bold ${i === step ? "bg-white/25" : "bg-white"}`}>
              {i < step ? <Icon.check size={11} /> : i + 1}</span>{label}
          </button>
        </li>))}
    </ol>
  );
}

function Field({ label, hint, optional, children }: { label: string; hint?: string; optional?: boolean; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="label">{label}{optional && <span className="font-normal text-muted"> (optional)</span>}</label>
      {children(id)}
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

function OwnerStep({ owner, onChange }: { owner: string; onChange: (e: { target: { value: string } }) => void }) {
  const { allowed } = useSession();
  return <>
    <Field label="Owner" hint="The business person or team accountable for it: they decide what it's for and approve access.">
      {id => <input id={id} className="input" maxLength={255} value={owner} onChange={onChange} placeholder="Name, team or email (leave empty: you)" />}</Field>
    <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3.5 text-[13.5px] leading-relaxed text-slate-700">
      <p className="m-0 font-semibold text-slate-900">Owners and stewards with rights in CatOS</p>
      <p className="m-0 mt-1">The <b>product owner</b> approves access requests. The <b>data steward</b> looks after its quality and descriptions,
        and later certifies it. Both are assigned to people {allowed("users.manage")
          ? <>in <Link to="/admin/users">User management</Link>, after the product is created.</>
          : <>by an admin, after the product is created.</>}</p>
    </div>
  </>;
}

export function AssetStep({ tables, setTables, schemas, setSchemas, missing, startSource = 0 }: {
  tables: Map<number, Picked>; setTables: (t: Map<number, Picked>) => void;
  schemas: number[]; setSchemas: (s: number[]) => void; missing: number; startSource?: number;
}) {
  const [typed, setTyped] = useState("");
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<"all" | "data" | "reports">("all");
  const [source, setSource] = useState(startSource); // a source id; 0 = every source
  const [schema, setSchema] = useState(0);          // a scanned schema (schedule) id; 0 = search everywhere
  useEffect(() => { const t = window.setTimeout(() => setQ(typed.trim()), 250); return () => window.clearTimeout(t); }, [typed]);
  const schedules = useSchedules().data ?? [];
  const sources = [...new Map(schedules.map(s => [s.source_system_id, s.source_name])).entries()]
    .sort((a, b) => a[1].localeCompare(b[1]));
  const inSource = schedules.filter(s => !source || s.source_system_id === source);
  const picked = schedules.find(s => s.id === schema);
  const found = useQuery({
    queryKey: ["asset-pick", schema, schema ? "" : q],
    queryFn: () => api<CatalogRow[]>(schema ? `/api/catalog/tables?schedule_id=${schema}&limit=500`
      : `/api/catalog/tables?limit=60${q ? `&search=${encodeURIComponent(q)}` : ""}`),
    placeholderData: previous => previous,
  });
  const find = q.toLowerCase();
  const rows = (found.data ?? []).filter(t => (kind === "all" || (kind === "reports") === (t.asset_type === "report"))
    && (!source || t.source_system_id === source)
    && (!schema || !find || `${t.table_name} ${t.full_name} ${t.description ?? ""}`.toLowerCase().includes(find)));
  const toggle = (t: Picked) => {
    const next = new Map(tables);
    if (next.has(t.id)) next.delete(t.id); else next.set(t.id, t);
    setTables(next);
  };
  const wholeSchema = !!picked && schemas.includes(picked.id);
  const ids = { source: useId(), schema: useId(), search: useId() };
  return <>
    <p className="m-0 text-[13.5px] text-slate-700">Pick a source, then a schema, then the tables and reports that make up this product.
      They can come from different sources.</p>
    {missing > 0 && <p className="m-0 rounded-lg bg-amber-50 px-3 py-2 text-[13px] text-amber-900">{pl(missing, "table")} in this product {missing === 1 ? "isn't" : "aren't"} in the catalog right now (not scanned, or removed). Saving will take {missing === 1 ? "it" : "them"} out.</p>}
    <div className="grid gap-3 sm:grid-cols-2">
      <div className="flex flex-col gap-1.5">
        <label htmlFor={ids.source} className="label">Source</label>
        <select id={ids.source} className="input" value={source} onChange={e => { setSource(Number(e.target.value)); setSchema(0); }}>
          <option value={0}>All sources</option>{sources.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={ids.schema} className="label">Schema</label>
        <select id={ids.schema} className="input" value={schema} onChange={e => setSchema(Number(e.target.value))}>
          <option value={0}>{inSource.length ? "Search every schema" : "No scanned schemas yet"}</option>
          {inSource.map(s => <option key={s.id} value={s.id}>{scopeOf(s)}{source ? "" : ` (${s.source_name})`} · {pl(s.current_tables, "table")}</option>)}</select>
      </div>
    </div>
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex min-w-[220px] flex-1 flex-col gap-1.5">
        <label htmlFor={ids.search} className="label">{schema ? "Filter this schema" : "Find tables and reports"}</label>
        <input id={ids.search} type="search" className="input" placeholder="Name, description or tag" value={typed} onChange={e => setTyped(e.target.value)} />
      </div>
      <div role="group" aria-label="Show" className="flex gap-1 rounded-xl bg-slate-100 p-1">
        {(["all", "data", "reports"] as const).map(k => (
          <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}
                  className={`cursor-pointer rounded-lg border-0 px-3 py-1.5 text-[13px] font-medium ${kind === k ? "bg-white text-slate-900 shadow-sm" : "bg-transparent text-slate-600"}`}>
            {k === "all" ? "Everything" : k === "data" ? "Data" : "Reports"}</button>))}
      </div>
    </div>
    {picked && (
      <label className={`flex cursor-pointer items-start gap-3 rounded-xl border px-4 py-3 ${wholeSchema ? "border-brand bg-brand-soft" : "border-slate-200"}`}>
        <input type="checkbox" className="mt-0.5 h-[18px] w-[18px] shrink-0 accent-brand" checked={wholeSchema}
               onChange={() => setSchemas(wholeSchema ? schemas.filter(x => x !== picked.id) : [...schemas, picked.id])} />
        <span className="text-[13.5px]"><span className="font-semibold">Add the whole schema <span className="mono">{scopeOf(picked)}</span></span>
          <span className="block text-[13px] text-muted">All {pl(picked.current_tables, "table")}, and tables later scans find in it.</span></span>
      </label>)}
    <div className="max-h-[300px] overflow-y-auto rounded-xl border border-slate-200" role="group" aria-label={wholeSchema ? "Tables in the schema (all included)" : "Tables to pick"} tabIndex={0}>
      {!rows.length && <p className="m-0 px-4 py-6 text-center text-[13px] text-muted">{found.isLoading ? "Loading…" : q ? `Nothing matches "${q}".` : "Nothing scanned yet."}</p>}
      {rows.map(t => {
        const inWhole = schemas.includes(t.cadence_source_id);
        return (
          <label key={t.id} className={`flex items-center gap-3 border-b border-slate-100 px-3.5 py-2.5 last:border-b-0 ${inWhole ? "" : "cursor-pointer hover:bg-slate-50"}`}>
            <input type="checkbox" className="h-[18px] w-[18px] shrink-0 accent-brand" checked={inWhole || tables.has(t.id)} disabled={inWhole}
                   onChange={() => toggle(t)} aria-describedby={inWhole ? `${ids.schema}-whole` : undefined} />
            <PlatformTile type={t.source_type} size={26} />
            <span className="min-w-0 flex-1"><span className="block truncate text-[13.5px] font-semibold">{t.table_name}
              {t.asset_type === "report" && <span className="tag ml-2 bg-violet-100 text-violet-900">Report</span>}</span>
              <span className="mono block truncate text-xs text-muted">{t.full_name}</span></span>
            <span className="shrink-0 text-xs text-muted max-sm:hidden">{inWhole ? "In the whole schema" : t.source_name}</span>
          </label>);
      })}
      {!schema && (found.data?.length ?? 0) >= 60 && <p className="m-0 px-4 py-2 text-xs text-muted">Showing the first 60. Pick a schema or search to narrow it down.</p>}
    </div>
    <span id={`${ids.schema}-whole`} className="sr-only">Included with the whole schema</span>
    {(tables.size > 0 || schemas.length > 0) && (
      <div><p className="m-0 mb-2 text-[13px] font-semibold">Picked ({[schemas.length ? pl(schemas.length, "whole schema") : "", tables.size ? pl(tables.size, "table") : ""].filter(Boolean).join(", ")})</p>
        <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          {schemas.map(id => { const sc = schedules.find(x => x.id === id); return (
            <li key={`s${id}`} className="tag gap-1 bg-brand pr-1 font-medium text-white">Schema {sc ? scopeOf(sc) : `#${id}`}
              <button type="button" aria-label={`Remove schema ${sc ? scopeOf(sc) : id}`} onClick={() => setSchemas(schemas.filter(x => x !== id))}
                      className="grid h-6 w-6 cursor-pointer place-items-center rounded-full border-0 bg-transparent text-white hover:bg-white/20"><Icon.close size={11} /></button></li>); })}
          {[...tables.values()].map(t => (
            <li key={t.id} className="tag gap-1 bg-brand-soft pr-1 font-medium text-brand">{t.table_name}
              <button type="button" aria-label={`Remove ${t.full_name}`} onClick={() => toggle(t)}
                      className="grid h-6 w-6 cursor-pointer place-items-center rounded-full border-0 bg-transparent text-brand hover:bg-white"><Icon.close size={11} /></button></li>))}
        </ul></div>)}
  </>;
}

const LEVEL_NAMES = ["Line of business", "Domain", "Subdomain"];
const levelName = (n: number) => LEVEL_NAMES[n - 1] ?? `Level ${n}`;

/** Line of business, then domain, then subdomain (and further levels if an admin made them). The deepest
 *  one picked is the product's domain. Admins can add a missing one right here. */
export function DomainPicker({ value, onChange }: { value: number | null; onChange: (id: number | null) => void }) {
  const q = useDomains();
  const domains = q.data ?? [];
  const { allowed } = useSession();
  const canAdd = allowed("domains.manage");
  const invalidate = useInvalidate();
  const [adding, setAdding] = useState<number | null>(null);      // the level being added to
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const baseId = useId();
  const byId = new Map(domains.map(d => [d.id, d]));
  const chain: Domain[] = [];
  for (let cur = value != null ? byId.get(value) : undefined; cur && !chain.includes(cur);
       cur = cur.parent_id != null ? byId.get(cur.parent_id) : undefined) chain.unshift(cur);
  const levels: { parent: number | null; options: Domain[] }[] = [];
  for (let i = 0; i < 6; i++) {
    const parent = i === 0 ? null : chain[i - 1]?.id ?? null;
    if (i > 0 && !chain[i - 1]) break;
    const options = domains.filter(d => i === 0 ? d.level === 1 : d.parent_id === parent);
    if (i > 0 && !options.length && !canAdd) break;
    if (i >= 3 && !options.length) break;                 // offer adding up to a subdomain; deeper only if they exist
    levels.push({ parent, options });
  }
  const pick = (i: number, id: number) => { setError(""); onChange(id ? id : chain[i - 1]?.id ?? null); };
  const add = async (i: number) => {
    const text = name.trim();
    if (!text) { setError(`Type the new ${levelName(i + 1).toLowerCase()}'s name.`); return; }
    try {
      const made = await post<Domain>("/api/domains", { name: text, parent_id: levels[i].parent });
      setAdding(null); setName(""); setError("");
      invalidate();
      onChange(made.id);
    } catch (err) { setError(errorText(err)); }
  };
  return (
    <fieldset className="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0">
      <legend className="label mb-1.5 p-0">Domain <span className="font-normal text-muted">(needed before publishing)</span></legend>
      <div className="grid gap-3 sm:grid-cols-3">
        {levels.map((lv, i) => (
          <div key={i} className="flex min-w-0 flex-col gap-1">
            <label htmlFor={`${baseId}-${i}`} className="text-[12.5px] font-semibold text-slate-600">{levelName(i + 1)}</label>
            {adding === i ? (
              <div className="flex gap-1.5">
                <input id={`${baseId}-${i}`} className="input min-w-0 flex-1" maxLength={100} value={name} autoFocus
                       placeholder={`New ${levelName(i + 1).toLowerCase()}`} onChange={e => { setName(e.target.value); setError(""); }}
                       onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); add(i); } if (e.key === "Escape") { e.preventDefault(); setAdding(null); } }} />
                <button type="button" className="btn btn-primary btn-sm" onClick={() => add(i)}>Add</button>
                <button type="button" className="btn btn-ghost btn-sm" aria-label="Cancel adding" onClick={() => { setAdding(null); setError(""); }}><Icon.close size={13} /></button>
              </div>
            ) : (
              <div className="flex gap-1.5">
                <select id={`${baseId}-${i}`} className="input min-w-0 flex-1" value={chain[i]?.id ?? 0} onChange={e => pick(i, Number(e.target.value))}>
                  <option value={0}>{lv.options.length ? (i === 0 ? "Not set" : `None (stop at ${chain[i - 1]?.name})`) : "None yet"}</option>
                  {lv.options.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
                {canAdd && <button type="button" className="btn btn-ghost btn-sm shrink-0" aria-label={`Add a ${levelName(i + 1).toLowerCase()}`}
                                   title={`Add a ${levelName(i + 1).toLowerCase()}`} onClick={() => { setAdding(i); setName(""); setError(""); }}><Icon.plus size={14} /></button>}
              </div>)}
          </div>))}
      </div>
      {error && <p role="alert" className="m-0 text-[13px] font-medium text-red-800">{error}</p>}
      {!q.isLoading && !domains.length && !canAdd && <span className="hint">No domains yet. An admin adds lines of business and domains.</span>}
      {chain.length > 0 && <span className="hint">In {chain.map(d => d.name).join(" / ")}</span>}
    </fieldset>
  );
}

export function TypePicker({ value, onChange }: { value: ProductType | ""; onChange: (v: ProductType) => void }) {
  return (
    <fieldset className="m-0 border-0 p-0">
      <legend className="label mb-2 p-0">Product type</legend>
      <div className="grid gap-2 sm:grid-cols-3">
        {(Object.entries(PRODUCT_TYPES) as [ProductType, typeof PRODUCT_TYPES[ProductType]][]).map(([key, t]) => (
          <label key={key} className={`flex cursor-pointer items-start gap-2.5 rounded-xl border px-3 py-2.5 ${value === key ? "border-brand bg-brand-soft" : "border-slate-200 hover:border-slate-300"}`}>
            <input type="radio" name="product-type" className="mt-0.5 h-4 w-4 shrink-0 accent-brand" checked={value === key} onChange={() => onChange(key)} />
            <span className="min-w-0"><span className={`tag ${t.tone} font-semibold`}>{t.label}</span>
              <span className="mt-1 block text-[12.5px] leading-snug text-slate-600">{t.hint}</span></span>
          </label>))}
      </div>
    </fieldset>
  );
}

function MarketStep({ picked, setPicked }: { picked: number[]; setPicked: (ids: number[]) => void }) {
  const lists = useMarkets().data;
  const { allowed } = useSession();
  const invalidate = useInvalidate();
  const [typed, setTyped] = useState("");
  const [inRegion, setInRegion] = useState(0);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const inputId = useId();
  const regions = lists?.regions ?? [], markets = lists?.markets ?? [];
  const toggle = (id: number) => setPicked(picked.includes(id) ? picked.filter(x => x !== id) : [...picked, id]);
  const text = typed.trim().replace(/\s+/g, " ");
  const find = text.toLowerCase();
  const matches = (name: string) => !find || name.toLowerCase().includes(find);
  const exact = (kind: "region" | "market") => (kind === "region" ? regions : markets).some(m => m.name.toLowerCase() === find);

  const add = async (kind: "region" | "market") => {
    setAdding(true); setError("");
    try {
      const made = await post<{ id: number }>("/api/markets", { kind, name: text, region_id: kind === "market" && inRegion ? inRegion : null });
      setPicked([...picked, made.id]);           // adding it means it applies: tick it straight away
      setTyped(""); invalidate();
    } catch (err) { setError(errorText(err)); }
    finally { setAdding(false); }
  };

  const Chip = ({ id, name }: { id: number; name: string }) => (
    <label className={`flex cursor-pointer items-center gap-2 rounded-full border px-3.5 py-1.5 text-[13.5px] font-medium ${picked.includes(id) ? "border-brand bg-brand-soft text-brand" : "border-slate-200 hover:border-slate-300"}`}>
      <input type="checkbox" className="h-4 w-4 accent-brand" checked={picked.includes(id)} onChange={() => toggle(id)} />{name}</label>
  );
  const shownRegions = regions.filter(r => matches(r.name) || picked.includes(r.id));
  const shownMarkets = markets.filter(m => matches(m.name) || picked.includes(m.id));
  const unplaced = shownMarkets.filter(m => !m.region_id || !regions.some(r => r.id === m.region_id));

  return <>
    <p className="m-0 text-[13.5px] text-slate-700">Where this data applies, so people can find it by region or market. Optional; pick as many as fit.</p>
    <div className="flex flex-col gap-1.5">
      <label htmlFor={inputId} className="label">Find or add a region or market</label>
      <input id={inputId} className="input" maxLength={100} value={typed} placeholder="e.g. APAC, India, UAE"
             onChange={e => { setTyped(e.target.value); setError(""); }}
             onKeyDown={e => { if (e.key === "Enter") e.preventDefault(); }} />
      {text && lists?.can_add && (!exact("region") || !exact("market")) && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl bg-slate-50 px-3 py-2.5 text-[13px]">
          <span className="text-slate-700">Not in the list yet?</span>
          {!exact("region") && <button type="button" className="btn btn-secondary btn-sm" disabled={adding} onClick={() => add("region")}>
            <Icon.plus size={13} />Add “{text}” as a region</button>}
          {!exact("market") && <>
            <button type="button" className="btn btn-secondary btn-sm" disabled={adding} onClick={() => add("market")}>
              <Icon.plus size={13} />Add “{text}” as a market</button>
            {regions.length > 0 && <>
              <label htmlFor={`${inputId}-r`} className="text-slate-600">in</label>
              <select id={`${inputId}-r`} className="input h-8 w-auto py-0 text-[13px]" value={inRegion} onChange={e => setInRegion(Number(e.target.value))}>
                <option value={0}>no region</option>{regions.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}</select></>}
          </>}
        </div>)}
      {error && <p role="alert" className="m-0 text-[13px] font-medium text-red-800">{error}</p>}
      {!lists?.can_add && text && !shownRegions.length && !shownMarkets.length && <p className="hint m-0">Nothing matches. Ask an admin or a product owner to add it.</p>}
    </div>

    {shownRegions.length > 0 && (
      <fieldset className="m-0 border-0 p-0"><legend className="label mb-2 p-0">Regions</legend>
        <div className="flex flex-wrap gap-2">{shownRegions.map(r => <Chip key={r.id} id={r.id} name={r.name} />)}</div></fieldset>)}
    {shownMarkets.length > 0 && (
      <fieldset className="m-0 border-0 p-0"><legend className="label mb-2 p-0">Markets</legend>
        {regions.filter(r => shownMarkets.some(m => m.region_id === r.id)).map(r => (
          <div key={r.id} className="mb-2.5"><p className="m-0 mb-1.5 text-xs font-semibold text-muted">{r.name}</p>
            <div className="flex flex-wrap gap-2">{shownMarkets.filter(m => m.region_id === r.id).map(m => <Chip key={m.id} id={m.id} name={m.name} />)}</div></div>))}
        {unplaced.length > 0 && <div className="flex flex-wrap gap-2">{unplaced.map(m => <Chip key={m.id} id={m.id} name={m.name} />)}</div>}
      </fieldset>)}
    {lists && !regions.length && !markets.length && !text && (
      <p className="hint m-0">No regions or markets yet. Type one above to add it.</p>)}
    {allowed("domains.manage") && (regions.length > 0 || markets.length > 0) && (
      <p className="hint m-0">To rename, move or delete values, open <Link to="/admin/markets">Manage regions and markets</Link>.</p>)}
  </>;
}

function Review({ f, domainId, tables, schemas, markets, missing, onEdit }: {
  f: { name: string; purpose: string; description: string; used_by: string; refresh: string; owner: string; product_type: ProductType | "" };
  domainId: number | null; tables: Picked[]; schemas: number[]; markets: number[]; missing: number; onEdit: (step: number) => void;
}) {
  const domain = (useDomains().data ?? []).find(d => d.id === domainId);
  const lists = useMarkets().data;
  const all = [...(lists?.regions ?? []), ...(lists?.markets ?? [])];
  const scheds = useSchedules().data ?? [];
  const sources = useMemo(() => [...new Set(tables.map(t => t.source_name))], [tables]);
  const Row = ({ label, step, children }: { label: string; step: number; children: ReactNode }) => (
    <div className="flex gap-4 border-b border-slate-100 py-3 last:border-b-0">
      <dt className="w-[150px] shrink-0 text-[13px] font-semibold text-slate-600">{label}</dt>
      <dd className="m-0 min-w-0 flex-1 text-[13.5px] leading-relaxed">{children}</dd>
      <button type="button" className="btn btn-ghost btn-sm shrink-0" onClick={() => onEdit(step)} aria-label={`Change ${label.toLowerCase()}`}>Change</button>
    </div>
  );
  const none = <span className="text-muted">Not set</span>;
  return (
    <dl className="m-0 rounded-xl border border-slate-200 px-4">
      <Row label="Name" step={0}>{f.name || none}</Row>
      <Row label="Domain" step={0}>{domain ? domain.path.join(" / ") : <span className="text-muted">Not set (needed before publishing)</span>}</Row>
      <Row label="Business description" step={0}>{f.purpose || none}</Row>
      <Row label="Product type" step={0}>{f.product_type ? PRODUCT_TYPES[f.product_type].label : none}</Row>
      <Row label="Who uses it" step={0}>{f.used_by || none}</Row>
      <Row label="Refreshes" step={0}>{f.refresh ? REFRESH[f.refresh] : none}</Row>
      <Row label="Owner" step={1}>{f.owner || <span className="text-muted">You</span>}</Row>
      <Row label="Tables and reports" step={2}>
        {tables.length ? <>{[pl(tables.filter(t => t.asset_type !== "report").length, "table"), pl(tables.filter(t => t.asset_type === "report").length, "report")]
          .filter(x => !x.startsWith("0 ")).join(" and ")} from {sources.join(", ")}</> : null}
        {tables.length > 0 && schemas.length > 0 && <br />}
        {schemas.length ? <>{pl(schemas.length, "whole schema")}: {schemas.map(id => scheds.find(s => s.id === id)).filter(Boolean).map(s => scopeOf(s!)).join(", ")}</> : null}
        {!tables.length && !schemas.length && none}
        {missing > 0 && <span className="block text-amber-900">{pl(missing, "missing table")} will be taken out.</span>}
      </Row>
      <Row label="Regions and markets" step={3}>{markets.length ? all.filter(m => markets.includes(m.id)).map(m => m.name).join(", ") : none}</Row>
    </dl>
  );
}
