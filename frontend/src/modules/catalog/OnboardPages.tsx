import { useEffect, useId, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { useSession } from "../../app/session";
import { patch, post } from "../../lib/api";
import { ago, pl, platformName } from "../../lib/format";
import { useInvalidate, useOnboarding, useProduct, useProducts, useSchedules, useSources } from "../../lib/queries";
import type { DataProduct, Onboarding, ProductType } from "../../lib/types";
import { PlatformTile, PageHeader } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";
import {
  ProfileStage, PublishStage, RulesStage, StageDot, StatusBadge, TablesStage, TypeBadge, stagesOf, type StageKey, type StageState,
} from "./Onboarding";
import { AssetStep, DomainPicker, TypePicker, type Picked } from "./ProductWizard";

/**
 * Panels 2 to 7 of Hardik's sketch.
 *   /onboard           "Onboard +": start a new data product, and see every product's progress
 *   /onboard/new       the flow, step 1 (the form). Saving makes a draft and moves on.
 *   /onboard/:id       the flow for one product, ?step= form | tables | profile | rules | publish
 * The five steps sit side by side at the top, like the sketch's row of boxes; the open one fills the page below.
 */

const FLOW: { key: StageKey; step: string; title: string; lines: string[] }[] = [
  { key: "details", step: "form", title: "Fill in form", lines: ["Product name", "Domain / subdomain", "Business description", "Product type", "Sources"] },
  { key: "tables", step: "tables", title: "ADB schema → tables", lines: ["Table description", "Table SLA", "Data promises", "Dimension %"] },
  { key: "profile", step: "profile", title: "Run profiling", lines: ["Profile on a sample", "DQX runs it in the backend"] },
  { key: "rules", step: "rules", title: "Quality rules", lines: ["Recommended rules: yes / +", "Add a rule by hand", "Dimension"] },
  { key: "publish", step: "publish", title: "Publish → review → certify", lines: ["Owner publishes", "Data steward reviews", "Data steward certifies"] },
];

// ----------------------------------------------------------------- Onboard +
// Every data product in one full-width table: where it sits, how far onboarding has got, and what's next.
// A row opens to list the product's tables and reports.
type Show = "all" | "draft" | "published" | "certified";
const SHOW: { key: Show; label: string }[] = [
  { key: "all", label: "All" }, { key: "draft", label: "Drafts" }, { key: "published", label: "Published" }, { key: "certified", label: "Certified" }];

export function OnboardPage() {
  const { allowed } = useSession();
  const products = useProducts().data;
  const canCreate = allowed("products.create");
  const [params, setParams] = useSearchParams();
  const show = (SHOW.find(x => x.key === params.get("show"))?.key ?? "all") as Show;
  const q = (params.get("q") ?? "").trim().toLowerCase();
  const [open, setOpen] = useState<number | null>(null);
  const order = { draft: 0, published: 1, certified: 2 } as const;
  const all = [...(products ?? [])].sort((a, b) => order[a.status] - order[b.status] || a.name.localeCompare(b.name));
  const count = (k: Show) => k === "all" ? all.length : all.filter(p => p.status === k).length;
  const list = all.filter(p => (show === "all" || p.status === show)
    && (!q || [p.name, p.owner ?? "", ...(p.domain?.path ?? [p.domain?.name ?? ""])].some(t => t.toLowerCase().includes(q))));
  const setQ = (next: Record<string, string>) => {
    const out: Record<string, string> = {};
    params.forEach((v, k) => { out[k] = v; });
    for (const [k, v] of Object.entries(next)) { if (v && v !== "all") out[k] = v; else delete out[k]; }
    setParams(out, { replace: true });
  };

  return (
    <>
      <PageHeader title="Onboard" hint="Bring a data product into CatOS: fill in the form, describe its tables, profile them, set quality rules, then publish it for a data steward to review and certify.">
        {canCreate && <Link to="/onboard/new" className="btn btn-outline btn-sm"><Icon.plus size={15} />Onboard a data product</Link>}
      </PageHeader>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="group" aria-label="Show" className="flex max-w-full items-center gap-1 overflow-x-auto rounded-xl bg-slate-100 p-1">
          {SHOW.map(x => (
            <button key={x.key} type="button" aria-pressed={show === x.key} onClick={() => setQ({ show: x.key })}
                    className={`min-h-9 shrink-0 whitespace-nowrap rounded-lg border-0 px-3 text-[13px] font-medium ${show === x.key ? "bg-white text-slate-900 shadow-sm" : "bg-transparent text-slate-700 hover:text-slate-900"}`}>
              {x.label} <span className="ml-1 text-xs text-muted">{count(x.key)}</span></button>))}
        </div>
        <label className="field-wrap flex h-10 w-full max-w-[320px] items-center gap-2 rounded-lg border border-field bg-white px-3">
          <span className="text-muted"><Icon.search size={15} /></span><span className="sr-only">Find a data product</span>
          <input type="search" value={params.get("q") ?? ""} onChange={e => setQ({ q: e.target.value })} placeholder="Find by name, domain or owner"
                 className="min-w-0 flex-1 border-0 bg-transparent text-[14px] outline-none" /></label>
      </div>

      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="tbl onboard-tbl min-w-[980px]">
            <caption className="sr-only">Data products and how far each has got with onboarding</caption>
            <thead><tr>
              <th className="w-10"><span className="sr-only">Show tables</span></th>
              <th>Data product</th><th>Domain</th><th>Type</th><th>Status</th><th>Owner</th>
              <th className="text-right">Tables</th><th>Onboarding</th><th>Updated</th><th><span className="sr-only">Action</span></th>
            </tr></thead>
            <tbody>
              {list.map(p => <ProductRow key={p.id} p={p} open={open === p.id} onToggle={() => setOpen(open === p.id ? null : p.id)} />)}
            </tbody>
          </table>
        </div>
        {products && !list.length && (
          <p className="m-0 px-5 py-8 text-center text-[14px] text-muted">
            {all.length ? "No data products match. Try another name, or show all." : canCreate ? "No data products yet. Use Onboard a data product to add the first one." : "No data products yet. Product owners and admins onboard them."}</p>)}
        {!products && <p role="status" className="m-0 px-5 py-8 text-center text-[14px] text-muted">Loading data products…</p>}
      </div>
    </>
  );
}

function ProductRow({ p, open, onToggle }: { p: DataProduct; open: boolean; onToggle: () => void }) {
  const v = useOnboarding(p.id).data;
  const stages = v ? stagesOf(v) : null;
  const next = stages?.find(s => s.state === "now");
  const nextStep = FLOW.find(f => f.key === next?.key)?.step ?? "publish";
  const done = !!v && p.status === "certified" && !v.attention;
  const reports = p.assets.filter(a => (a.asset_type ?? "").toLowerCase() === "report");
  const tables = p.assets.filter(a => (a.asset_type ?? "").toLowerCase() !== "report");
  const rowId = `onb-${p.id}`;
  return (
    <>
      <tr className={open ? "bg-[#FAFBFC]" : undefined}>
        <td className="w-10 !pr-0">
          <button type="button" onClick={onToggle} aria-expanded={open} aria-controls={rowId} disabled={!p.assets.length}
                  className="grid h-8 w-8 place-items-center rounded-lg border-0 bg-transparent text-slate-600 hover:bg-slate-100 disabled:opacity-30">
            <span className={`grid transition-transform duration-150 ${open ? "rotate-90" : ""}`}><Icon.chevronRight size={15} /></span>
            <span className="sr-only">{open ? "Hide" : "Show"} the tables of {p.name}</span></button></td>
        <td className="max-w-[260px]"><Link to={`/products/${p.id}`} className="-my-[3px] block truncate py-[3px] font-semibold text-ink">{p.name}</Link>
          {p.description && <span className="block truncate text-xs text-muted">{p.description}</span>}</td>
        <td className="max-w-[220px] truncate text-slate-700">{p.domain ? (p.domain.path ?? [p.domain.name]).join(" / ") : <span className="text-muted">No domain yet</span>}</td>
        <td><TypeBadge type={p.product_type} /></td>
        <td><StatusBadge status={p.status} attention={!!v?.attention} /></td>
        <td className="max-w-[180px] truncate text-slate-700">{p.owner ?? <span className="text-muted">Not set</span>}</td>
        <td className="text-right tabular-nums">{p.table_count}</td>
        <td className="min-w-[190px]">
          <ol className="m-0 flex list-none gap-1 p-0" aria-label={`Onboarding progress of ${p.name}`}>
            {(stages ?? FLOW.map(f => ({ key: f.key, label: f.title, state: "todo" as StageState, sub: "" }))).map(s => (
              <li key={s.key} title={`${s.label}: ${s.sub}`} className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200">
                {(s.state === "done" || s.key === next?.key) && <span aria-hidden="true" className={`block h-full rounded-full ${s.state === "done" ? "bg-green-600" : "bg-amber-500"}`} />}
                <span className="sr-only">{s.label}: {s.state === "done" ? "done" : s.state === "skip" ? "doesn't apply" : "to do"}</span></li>))}
          </ol>
          <span className="mt-1 block text-xs text-slate-700">{!v ? "Loading…" : done ? "Certified" : `Next: ${next?.label ?? "Review"}`}</span></td>
        <td className="whitespace-nowrap text-slate-700">{ago(p.updated_at ?? p.created_at)}</td>
        <td className="text-right">
          {done ? <Link to={`/products/${p.id}`} className="btn btn-ghost btn-sm">Open</Link>
            : <Link to={`/onboard/${p.id}?step=${nextStep}`} className="btn btn-outline btn-sm whitespace-nowrap">Continue</Link>}</td>
      </tr>
      {open && (
        <tr id={rowId} className="onboard-sub">
          <td />
          <td colSpan={9} className="!pt-1 !pb-4">
            <div className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
              <AssetList title={`Tables (${tables.length})`} items={tables} />
              {reports.length > 0 && <AssetList title={`Reports (${reports.length})`} items={reports} report />}
            </div>
          </td>
        </tr>)}
    </>
  );
}

function AssetList({ title, items, report }: { title: string; items: DataProduct["assets"]; report?: boolean }) {
  const Glyph = report ? Icon.report : Icon.table;
  return (
    <div className="min-w-0">
      <p className="m-0 mb-1.5 text-xs font-semibold text-slate-600">{title}</p>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {items.map(a => (
          <li key={a.full_name} className="flex min-w-0 items-center gap-2 text-[13px]">
            <span className="shrink-0 text-muted"><Glyph size={14} /></span>
            {a.table_id ? <Link to={`/catalog/${a.table_id}`} className="truncate font-medium">{a.table_name}</Link>
              : <span className="truncate text-slate-700">{a.table_name}</span>}
            <span className="truncate text-xs text-muted">{a.full_name}</span>
            {a.missing && <span className="shrink-0 text-xs font-medium text-amber-800">No longer in the source</span>}
          </li>))}
      </ul>
    </div>
  );
}

// ----------------------------------------------------------------- the flow
export function OnboardFlowPage() {
  const raw = useLocation().pathname.split("/").pop();
  const id = raw === "new" || !raw || !Number.isFinite(Number(raw)) ? 0 : Number(raw);
  const [params, setParams] = useSearchParams();
  const product = useProduct(id);
  const view = useOnboarding(id, id > 0);
  const step = id ? (FLOW.find(f => f.step === params.get("step"))?.step ?? "form") : "form";
  const go = (s: string) => setParams({ step: s }, { replace: false });
  const stages = view.data ? stagesOf(view.data) : null;
  const at = FLOW.findIndex(f => f.step === step);

  const { allowed } = useSession();
  if (id && product.error) return <><h1 className="m-0 text-[26px] font-semibold tracking-tight">Onboard</h1>
    <p role="alert" className="m-0 text-[14px] text-red-800">{product.error.message} <Link to="/onboard">Back to Onboard</Link></p></>;
  if (!id && !allowed("products.create")) return <><h1 className="m-0 text-[26px] font-semibold tracking-tight">Onboard a data product</h1>
    <p className="m-0 text-[14px] text-slate-700">Product owners and admins onboard data products. Ask an admin for the product owner role if you need to.
      {" "}<Link to="/onboard">Back to Onboard</Link></p></>;
  const p = product.data;
  return (
    <>
      <nav aria-label="Breadcrumb" className="text-[13px] text-muted">
        <ol className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          <li><Link to="/onboard" className="hit">Onboard</Link></li><li aria-hidden="true">/</li>
          <li aria-current="page" className="font-medium text-slate-900">{p ? p.name : "New data product"}</li>
        </ol>
      </nav>
      <header className="-mt-2 flex flex-wrap items-center gap-2.5">
        <h1 className="m-0 text-[26px] leading-tight font-semibold tracking-tight">{p ? p.name : "Onboard a data product"}</h1>
        {p && <><StatusBadge status={p.status} attention={!!view.data?.attention} /><TypeBadge type={p.product_type} /></>}
        <div className="flex-1" />
        {p && <Link to={`/products/${p.id}`} className="btn btn-ghost btn-sm">Open product page</Link>}
      </header>

      <ol className="flow-row relative m-0 flex list-none gap-3 overflow-x-auto p-0 pb-1 xl:grid xl:grid-cols-5 xl:overflow-visible xl:pb-0" aria-label="Onboarding steps">
        {FLOW.map((f, i) => {
          const s = stages?.find(x => x.key === f.key);
          const state: StageState = s?.state ?? (i === 0 ? "now" : "todo");
          const open = f.step === step, reachable = id > 0 || i === 0;
          const body = <>
            <span className="flex items-start gap-2.5"><StageDot state={state} n={i + 1} />
              <span className="min-w-0"><span className="block text-[14px] font-semibold leading-snug">{f.title}</span>
                <span className={`block text-xs ${open ? "text-[#C3CCD8]" : "text-muted"}`}>{s?.sub ?? (i === 0 ? "Start here" : "After the form")}</span></span></span>
            <span className={`mt-2.5 flex flex-col gap-0.5 text-[12px] leading-snug ${open ? "text-[#DCE3EC]" : "text-slate-600"}`}>
              {f.lines.map(l => <span key={l}>{l}</span>)}</span>
          </>;
          const look = `flow-card flex h-full min-w-[176px] flex-col rounded-2xl border px-3.5 py-3 text-left ${open ? "border-[#1B222D] bg-[#1B222D] text-white shadow-[0_10px_28px_rgb(27_34_45/.25)]"
            : reachable ? "cursor-pointer border-slate-200 bg-white text-ink hover:border-slate-400" : "border-dashed border-slate-300 bg-slate-50 text-slate-500"}`;
          return (
            <li key={f.key} className="w-[200px] shrink-0 xl:w-auto" aria-current={open ? "step" : undefined}>
              {reachable && !open ? <button type="button" className={`w-full ${look}`} onClick={() => go(f.step)}>{body}</button>
                : <div className={look} aria-disabled={!reachable || undefined}>{body}{!reachable && <span className="sr-only"> (save the form first)</span>}</div>}
            </li>);
        })}
      </ol>

      <section aria-label={FLOW[at].title} className="card px-6 py-6 max-sm:px-4">
        <div key={step} className="step-in">
        {step === "form" && (id === 0 || p) && <FormStep product={p} onSaved={isNew => { if (!isNew) go("tables"); }} />}
        {id > 0 && p && view.data && <>
          {step === "tables" && <TablesFlowStep product={p} v={view.data} />}
          {step === "profile" && <><StepHead n={3} title="Run profiling" />
            <ProfileStage v={view.data} productId={p.id} /></>}
          {step === "rules" && <><StepHead n={4} title="Quality rules" />
            <RulesStage v={view.data} /></>}
          {step === "publish" && <><StepHead n={5} title="Publish → review → certify" />
            <PublishStage v={view.data} product={p} /></>}
        </>}
        {id > 0 && (!p || (step !== "form" && !view.data)) && <p className="m-0 text-[14px] text-muted" aria-busy="true">Loading…</p>}
        </div>
      </section>

      {id > 0 && (
        <div className="flex items-center gap-3">
          {at > 0 && <button type="button" className="btn btn-ghost btn-lg" onClick={() => go(FLOW[at - 1].step)} aria-label={`Back: ${FLOW[at - 1].title}`}>
            <Icon.chevronLeft size={16} /><span><span className="max-sm:hidden">{FLOW[at - 1].title}</span><span className="sm:hidden">Back</span></span></button>}
          <div className="flex-1" />
          {at < FLOW.length - 1 && step !== "form" && <button type="button" className="btn btn-primary btn-lg" onClick={() => go(FLOW[at + 1].step)}
                                                              aria-label={`Next: ${FLOW[at + 1].title}`}>
            <span>Next<span className="max-sm:hidden">: {FLOW[at + 1].title}</span></span><Icon.chevronRight size={16} /></button>}
        </div>)}
    </>
  );
}

function StepHead({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="m-0 text-[18px] font-semibold"><span className="mr-2 text-muted">{n}.</span>{title}</h2>{children}
    </div>
  );
}

// -------------------------------------------------------- step 1: the form
const sourcesKey = (id: number) => `catos.onboard.sources.${id}`;
function readSources(id: number): number[] {
  try { const v = JSON.parse(localStorage.getItem(sourcesKey(id)) ?? "[]"); return Array.isArray(v) ? v.filter(Number.isFinite) : []; }
  catch { return []; }
}
function saveSources(id: number, ids: number[]) { try { localStorage.setItem(sourcesKey(id), JSON.stringify(ids)); } catch { /* private mode */ } }

function FormStep({ product, onSaved }: { product?: DataProduct; onSaved: (isNew: boolean) => void }) {
  const { me } = useSession();
  const navigate = useNavigate();
  const toast = useToast();
  const invalidate = useInvalidate();
  const schedules = useSchedules().data ?? [];
  const allSources = useSources().data ?? [];
  const sources = useMemo(() => allSources.filter(src => schedules.some(s => s.source_system_id === src.id))
    .map(src => ({ id: src.id, name: src.name, type: src.source_type, schemas: schedules.filter(s => s.source_system_id === src.id).length }))
    .sort((a, b) => a.name.localeCompare(b.name)), [schedules, allSources]);
  const [name, setName] = useState("");
  const [domainId, setDomainId] = useState<number | null>(null);
  const [purpose, setPurpose] = useState("");
  const [type, setType] = useState<ProductType | "">("");
  const [owner, setOwner] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const ids = { name: useId(), purpose: useId(), owner: useId() };
  useEffect(() => {
    setName(product?.name ?? ""); setDomainId(product?.domain?.id ?? null); setPurpose(product?.purpose ?? "");
    setType(product?.product_type ?? ""); setOwner(product?.owner ?? "");
    const fromTables = [...new Set([...(product?.assets ?? []).map(a => a.source_system_id),
      ...(product?.schemas ?? []).map(s => schedules.find(x => x.id === s.cadence_source_id)?.source_system_id).filter((x): x is number => x != null)])];
    setPicked(product ? [...new Set([...readSources(product.id), ...fromTables])] : []);
  }, [product?.id, schedules.length]);
  const canEdit = !product || product.can_manage;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return setError("Give the data product a name.");
    if (!purpose.trim()) return setError("Write the business description: what it's for and the question it answers.");
    if (!type) return setError("Pick the product type.");
    if (!picked.length) return setError("Select at least one source. Its schemas and tables come next.");
    setSaving(true); setError("");
    const body = { name: name.trim(), purpose: purpose.trim(), product_type: type, domain_id: domainId, owner: owner.trim() || null };
    try {
      if (product) {
        await patch(`/api/data-products/${product.id}`, body);
        saveSources(product.id, picked);
        toast(`Saved ${body.name}.`);
        invalidate();
        onSaved(false);
      } else {
        const made = await post<DataProduct>("/api/data-products", body);
        saveSources(made.id, picked);
        toast(`${made.name} saved as a draft. Now pick its schema and tables.`);
        invalidate();
        navigate(`/onboard/${made.id}?step=tables`);
        onSaved(true);
      }
    } catch (err) { setError(errorText(err)); }
    finally { setSaving(false); }
  };

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-5">
      <StepHead n={1} title="Fill in form" />
      {error && <p role="alert" className="m-0 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] font-medium text-red-900">{error}</p>}
      {!canEdit && <p className="m-0 rounded-xl bg-slate-50 px-4 py-3 text-[13px] text-slate-700">Only this product's owners or an admin can change the form.</p>}
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-5">
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.name} className="label">Product name</label>
            <input id={ids.name} className="input" maxLength={100} value={name} disabled={!canEdit} placeholder="e.g. Customer 360"
                   onChange={e => { setName(e.target.value); setError(""); }} />
          </div>
          <DomainPicker value={domainId} onChange={setDomainId} />
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.purpose} className="label">Business description</label>
            <textarea id={ids.purpose} className="input h-auto min-h-[104px] resize-y py-2.5" maxLength={4000} value={purpose} disabled={!canEdit}
                      placeholder="What it's for and the business question it answers, e.g. How quickly do online orders turn into cash, by market?"
                      onChange={e => { setPurpose(e.target.value); setError(""); }} />
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.owner} className="label">Owner <span className="font-normal text-muted">(optional)</span></label>
            <input id={ids.owner} className="input" maxLength={255} value={owner} disabled={!canEdit} onChange={e => setOwner(e.target.value)}
                   placeholder={`Leave empty: ${me?.display_name || me?.email || "you"}`} />
          </div>
        </div>
        <div className="flex min-w-0 flex-col gap-5">
          <TypePicker value={type} onChange={v => { setType(v); setError(""); }} />
          <fieldset className="m-0 border-0 p-0">
            <legend className="label mb-2 p-0">Select sources</legend>
            {!sources.length && <p className="m-0 text-[13px] text-muted">No sources with scanned schemas yet. An admin connects and scans them first.</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              {sources.map(src => {
                const on = picked.includes(src.id);
                return (
                  <label key={src.id} className={`flex cursor-pointer items-center gap-3 rounded-xl border px-3 py-2.5 ${on ? "border-brand bg-brand-soft" : "border-slate-200 hover:border-slate-300"}`}>
                    <input type="checkbox" className="h-[18px] w-[18px] shrink-0 accent-brand" checked={on} disabled={!canEdit}
                           onChange={() => { setPicked(on ? picked.filter(x => x !== src.id) : [...picked, src.id]); setError(""); }} />
                    <PlatformTile type={src.type} size={28} />
                    <span className="min-w-0"><span className="block truncate text-[13.5px] font-semibold">{src.name}</span>
                      <span className="block text-xs text-muted">{platformName(src.type)} · {pl(src.schemas, "schema")}</span></span>
                  </label>);
              })}
            </div>
          </fieldset>
        </div>
      </div>
      {canEdit && (
        <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-4">
          {product && <span className="mr-auto text-[12.5px] text-muted">Last saved {ago(product.updated_at ?? product.created_at)}</span>}
          <button type="submit" className="btn btn-primary btn-lg" disabled={saving}>
            {saving ? "Saving…" : product ? <>Save and continue<Icon.chevronRight size={16} /></> : <>Save draft and pick tables<Icon.chevronRight size={16} /></>}</button>
        </div>)}
    </form>
  );
}

// ---------------------------------------------- step 2: schema, then tables
function TablesFlowStep({ product, v }: { product: DataProduct; v: Onboarding }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const startTables = () => new Map<number, Picked>(product.assets.filter(a => a.table_id).map(a => [a.table_id!, {
    id: a.table_id!, full_name: a.full_name, table_name: a.table_name, source_name: a.source_name, source_type: a.source_type, asset_type: a.asset_type,
  }]));
  const [tables, setTables] = useState(startTables);
  const [schemas, setSchemas] = useState<number[]>(product.schemas.map(s => s.cadence_source_id));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [picking, setPicking] = useState(product.table_count === 0);
  useEffect(() => { setTables(startTables()); setSchemas(product.schemas.map(s => s.cadence_source_id)); }, [product.updated_at]);
  const firstSource = readSources(product.id)[0] ?? 0;
  const changed = JSON.stringify([...tables.keys()].sort()) !== JSON.stringify(product.assets.filter(a => a.table_id).map(a => a.table_id!).sort())
    || JSON.stringify([...schemas].sort()) !== JSON.stringify(product.schemas.map(s => s.cadence_source_id).sort());
  const save = async () => {
    setSaving(true); setError("");
    try {
      await patch(`/api/data-products/${product.id}`, { table_ids: [...tables.keys()], cadence_source_ids: schemas });
      toast("Tables saved. Now describe each one.");
      invalidate();
      setPicking(false);
    } catch (err) { setError(errorText(err)); }
    finally { setSaving(false); }
  };
  return <>
    <StepHead n={2} title="ADB schema → tables">
      {product.can_manage && !picking && <button type="button" className="btn btn-outline btn-sm" onClick={() => setPicking(true)}><Icon.edit size={14} />Change schema or tables</button>}
    </StepHead>
    {picking && product.can_manage && (
      <div className="mb-6 flex flex-col gap-4 rounded-2xl border border-slate-200 bg-slate-50/70 px-5 py-5">
        <p className="m-0 text-[14px] font-semibold">Pick the schema, then its tables</p>
        {error && <p role="alert" className="m-0 rounded-lg bg-red-50 px-3 py-2 text-[13.5px] font-medium text-red-900">{error}</p>}
        <AssetStep tables={tables} setTables={setTables} schemas={schemas} setSchemas={setSchemas}
                   missing={product.assets.filter(a => a.missing).length} startSource={firstSource} />
        <div className="flex justify-end gap-2">
          {product.table_count > 0 && <button type="button" className="btn btn-ghost" onClick={() => { setTables(startTables()); setSchemas(product.schemas.map(s => s.cadence_source_id)); setPicking(false); }}>Cancel</button>}
          <button type="button" className="btn btn-primary" disabled={saving || !changed || (!tables.size && !schemas.length)} onClick={save}>{saving ? "Saving…" : "Save tables"}</button>
        </div>
      </div>)}
    {v.tables.length > 0 ? <TablesStage v={v} productId={product.id} />
      : !picking && <p className="m-0 text-[14px] text-muted">No tables yet. {product.can_manage ? "Pick a schema and its tables above." : "The owner picks them."}</p>}
  </>;
}


