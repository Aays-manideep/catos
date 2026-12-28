import { useEffect, useId, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { api, patch, post, put } from "../../lib/api";
import { PRODUCT_TYPES, REFRESH, STATUS, ago, pl } from "../../lib/format";
import { useInvalidate, useOnboarding } from "../../lib/queries";
import type {
  DataProduct, Dimension, LifecycleAction, Onboarding, OnboardingTable, Refresh, TableDetail,
} from "../../lib/types";
import { PlatformTile } from "../../ui/bits";
import { DIMENSIONS } from "../../ui/Dimensions";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { ScoreRing, band, pct } from "../../ui/Quality";
import { errorText, useToast } from "../../ui/Toast";
import { QualityPanel } from "../dq/QualityPanel";

export type StageKey = "details" | "tables" | "profile" | "rules" | "publish";
export type StageState = "done" | "now" | "todo" | "skip";
export interface Stage { key: StageKey; label: string; sub: string; state: StageState }

/** Where a product is in the sketch's flow, one entry per step. */
export function stagesOf(v: Onboarding): Stage[] {
  const c = v.counts;
  const quality = v.quality_on && c.quality_tables > 0;
  const detailsDone = v.product_items.filter(i => i.key !== "tables").every(i => i.done);
  const rulesDone = v.tables.filter(t => t.quality.supported).every(t => t.ready_to_certify);
  return [
    { key: "details", label: "Fill in form", sub: detailsDone ? "Details complete" : `${v.product_items.filter(i => i.key !== "tables" && !i.done).length} to fill in`,
      state: detailsDone ? "done" : "now" },
    { key: "tables", label: "Schema & tables", sub: c.tables ? `${c.described} of ${c.tables} described` : "No tables yet",
      state: c.tables && c.described === c.tables ? "done" : "now" },
    { key: "profile", label: "Run profiling", sub: quality ? `${c.profiled} of ${c.quality_tables} profiled` : "Doesn't apply",
      state: !quality ? "skip" : c.profiled === c.quality_tables ? "done" : "now" },
    { key: "rules", label: "Quality rules", sub: quality ? `${v.tables.filter(t => t.quality.supported && t.ready_to_certify).length} of ${c.quality_tables} meet targets` : "Doesn't apply",
      state: !quality ? "skip" : rulesDone ? "done" : "now" },
    { key: "publish", label: "Publish, review, certify", sub: STATUS[v.status].label,
      state: v.status === "certified" && !v.attention ? "done" : "now" },
  ];
}

/** On the product page: where its onboarding is, one dot per step, and the way into the flow. */
export function OnboardingStrip({ product }: { product: DataProduct }) {
  const v = useOnboarding(product.id).data;
  if (!v) return null;
  const stages = stagesOf(v);
  const next = stages.find(s => s.state === "now");
  const step = { details: "form", tables: "tables", profile: "profile", rules: "rules", publish: "publish" }[next?.key ?? "publish"];
  return (
    <section aria-labelledby="ob-strip" className="card flex flex-wrap items-center gap-x-6 gap-y-3 px-6 py-4">
      <h2 id="ob-strip" className="m-0 text-[15px] font-semibold">Onboarding</h2>
      <ol className="m-0 flex min-w-0 flex-1 list-none flex-wrap gap-x-4 gap-y-2 p-0">
        {stages.map((s, i) => (
          <li key={s.key} className="flex items-center gap-2 text-[13px]">
            <StageDot state={s.state} n={i + 1} /><span className={s.key === next?.key ? "font-semibold" : "text-slate-600"}>{s.label}</span></li>))}
      </ol>
      <Link to={`/onboard/${product.id}?step=${step}`} className="btn btn-primary btn-sm">
        {v.status === "certified" && !v.attention ? "Open onboarding" : `Continue: ${next?.label ?? "Review"}`}</Link>
    </section>
  );
}

export function StageDot({ state, n }: { state: StageState; n: number }) {
  const look = state === "done" ? "bg-green-600 text-white" : state === "skip" ? "bg-slate-100 text-slate-400" : "bg-white text-brand ring-2 ring-brand/40";
  const said = state === "done" ? "done" : state === "skip" ? "doesn't apply" : "to do";
  return <span className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold ${look}`}>
    {state === "done" ? <span className="dot-done grid place-items-center"><Icon.check size={12} /></span> : n}<span className="sr-only">, {said}</span></span>;
}


// ------------------------------------------------------------------- 2. tables
export function TablesStage({ v, productId }: { v: Onboarding; productId: number }) {
  const [open, setOpen] = useState<OnboardingTable | null>(null);
  const others = (t: OnboardingTable) => v.tables.filter(x => x.table_id !== t.table_id
    && (!x.promises.sla_frequency || !x.promises.promises.length || !Object.keys(x.promises.targets).length)).length;
  return <>
    <p className="m-0 mb-3 text-[13.5px] text-slate-700">Each table needs a description, an SLA (how fresh it is, and by when), data promises
      (plain commitments people can rely on) and a target % for the quality dimensions that matter.</p>
    <ul className="m-0 list-none rounded-xl border border-slate-200 p-0">
      {v.tables.map(t => (
        <li key={t.table_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-slate-100 px-4 py-3 last:border-b-0">
          <PlatformTile type={t.source_type} size={28} />
          <span className="min-w-[180px] flex-[1_1_220px]">
            <Link to={`/catalog/${t.table_id}`} className="block truncate text-sm leading-6 font-semibold">{t.table_name}</Link>
            <span className="block truncate text-xs text-muted">{t.description || "No description yet"}</span>
          </span>
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label={`${t.table_name}: what's filled in`}>
            <Chip ok={!!t.description} label="Description" />
            <Chip ok={!!t.promises.sla_frequency} late={t.sla_check?.state === "late"} title={t.sla_check?.text}
                  label={t.promises.sla_frequency ? `${REFRESH[t.promises.sla_frequency]}${t.promises.sla_ready_by ? ` by ${t.promises.sla_ready_by}` : ""}${t.sla_check?.state === "late" ? " · late" : ""}` : "SLA"} />
            <Chip ok={t.promises.promises.length > 0} label={t.promises.promises.length ? pl(t.promises.promises.length, "promise") : "Promises"} />
            <Chip ok={Object.keys(t.promises.targets).length > 0} label={Object.keys(t.promises.targets).length ? pl(Object.keys(t.promises.targets).length, "target") : "Targets"} />
          </ul>
          {(() => { const verb = !t.can_edit ? "View" : t.ready_to_publish ? "Edit" : "Describe"; return (
            <button type="button" className={`btn btn-sm ${verb === "Describe" ? "btn-primary" : "btn-outline"}`} onClick={() => setOpen(t)}
                    aria-label={`${verb} ${t.table_name}`}>{verb}</button>); })()}
        </li>))}
      {!v.tables.length && <li className="px-4 py-6 text-center text-[13px] text-muted">No tables in this product right now.</li>}
    </ul>
    {open && <TableDrawer row={open} productId={productId} others={others(open)} onClose={() => setOpen(null)} />}
  </>;
}

function Chip({ ok, label, late = false, title }: { ok: boolean; label: string; late?: boolean; title?: string }) {
  return <li title={title} className={`tag gap-1 ${late ? "bg-red-50 text-red-800" : ok ? "bg-green-50 text-green-800" : "bg-slate-100 text-slate-600"}`}>
    {late ? <Icon.clock size={11} /> : ok ? <Icon.check size={11} /> : null}{label}<span className="sr-only">{late ? ` (${title ?? "late"})` : ok ? " (done)" : " (missing)"}</span></li>;
}

const PROMISE_EXAMPLES = ["order_id is never empty", "Amounts are in INR, two decimals", "Yesterday's orders are in by 7 am"];

function TableDrawer({ row, productId, others, onClose }: { row: OnboardingTable; productId: number; others: number; onClose: () => void }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const edit = row.can_edit;
  const p = row.promises;
  const [description, setDescription] = useState(row.description ?? "");
  const [freq, setFreq] = useState<Refresh | "">(p.sla_frequency ?? "");
  const [readyBy, setReadyBy] = useState(p.sla_ready_by ?? "");
  const [note, setNote] = useState(p.sla_note ?? "");
  const [promises, setPromises] = useState<string[]>(p.promises.length ? p.promises : [""]);
  const [targets, setTargets] = useState<Record<string, string>>(
    Object.fromEntries(DIMENSIONS.map(d => [d.key, p.targets[d.key] != null ? String(p.targets[d.key]) : ""])));
  const [copy, setCopy] = useState(false);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const ids = { desc: useId(), freq: useId(), ready: useId(), note: useId() };
  const scores = row.quality.dimensions ?? {};

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    for (const d of DIMENSIONS) {
      const t = targets[d.key].trim();
      if (t && (isNaN(Number(t)) || Number(t) < 0 || Number(t) > 100)) { setError(`The ${d.label.toLowerCase()} target must be a number from 0 to 100.`); return; }
    }
    const body = {
      sla_frequency: freq || null, sla_ready_by: readyBy || null, sla_note: note.trim() || null,
      promises: promises.map(x => x.trim()).filter(Boolean),
      targets: Object.fromEntries(Object.entries(targets).filter(([, t]) => t.trim()).map(([k, t]) => [k, Number(t)])),
      version: p.version,
    };
    setSaving(true); setError("");
    try {
      await put(`/api/catalog/tables/${row.table_id}/promises`, body);
      const wrote = description.trim();
      if (wrote !== (row.description ?? "").trim() && !(row.description_from_source && !wrote))
        await patch(`/api/catalog/tables/${row.table_id}/notes`, { description: wrote || null, version: row.notes_version });
      let filled = 0;
      if (copy && others > 0) filled = (await post<{ filled: number }>(`/api/data-products/${productId}/fill-promises`, { ...body, version: null })).filled;
      toast(`Saved ${row.table_name}.${filled ? ` Copied to ${pl(filled, "other table")}.` : ""}`);
      invalidate();
      onClose();
    } catch (err) { setError(errorText(err)); }
    finally { setSaving(false); }
  };

  return (
    <Drawer open onClose={onClose} width={640} title={row.table_name}
            sub={<span className="mono">{row.full_name}</span>}
            foot={<>
              <button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>{edit ? "Cancel" : "Close"}</button>
              <div className="flex-1" />
              {edit && <button type="submit" form="table-promises" className="btn btn-primary btn-lg" disabled={saving}>{saving ? "Saving…" : "Save"}</button>}
            </>}>
      <form id="table-promises" onSubmit={submit} className="flex flex-col gap-5" noValidate>
        {error && <p role="alert" className="m-0 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] font-medium text-red-900">{error}</p>}
        {!edit && <p className="m-0 rounded-xl bg-slate-50 px-4 py-3 text-[13px] text-slate-700">Only this table's owners, the product's owners and stewards, or an admin can change these.</p>}

        <div className="flex flex-col gap-1.5">
          <label htmlFor={ids.desc} className="label">Table description</label>
          <textarea id={ids.desc} className="input h-auto min-h-[76px] resize-y py-2.5" maxLength={4000} value={description} disabled={!edit}
                    onChange={e => { setDescription(e.target.value); setError(""); }} placeholder="What one row is, and what the table is for" />
          {row.description_from_source && <span className="hint">From the source. Change it to write CatOS' own; the source's stays on the table page.</span>}
        </div>

        <fieldset className="m-0 flex flex-col gap-3 border-0 p-0">
          <legend className="label mb-1 p-0">SLA</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <label htmlFor={ids.freq} className="text-[12.5px] font-semibold text-slate-600">How often it's refreshed</label>
              <select id={ids.freq} className="input" value={freq} disabled={!edit} onChange={e => { setFreq(e.target.value as Refresh | ""); setError(""); }}>
                <option value="">Not set</option>{Object.entries(REFRESH).map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
            </div>
            <div className="flex flex-col gap-1.5">
              <label htmlFor={ids.ready} className="text-[12.5px] font-semibold text-slate-600">Ready by <span className="font-normal text-muted">(optional)</span></label>
              <input id={ids.ready} type="time" className="input" value={readyBy} disabled={!edit} onChange={e => setReadyBy(e.target.value)} />
            </div>
          </div>
          <div className="flex flex-col gap-1.5">
            <label htmlFor={ids.note} className="text-[12.5px] font-semibold text-slate-600">Note <span className="font-normal text-muted">(optional)</span></label>
            <input id={ids.note} className="input" maxLength={300} value={note} disabled={!edit} onChange={e => setNote(e.target.value)} placeholder="e.g. After the nightly load; not on public holidays" />
          </div>
        </fieldset>

        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="label mb-1 p-0">Data promises</legend>
          <span className="hint -mt-1">Short commitments people can rely on. Rules in the quality step can check them.</span>
          {promises.map((text, i) => (
            <div key={i} className="flex gap-2">
              <input className="input min-w-0 flex-1" maxLength={200} value={text} disabled={!edit} aria-label={`Promise ${i + 1}`}
                     placeholder={PROMISE_EXAMPLES[i % PROMISE_EXAMPLES.length]}
                     onChange={e => { const next = [...promises]; next[i] = e.target.value; setPromises(next); setError(""); }} />
              {edit && promises.length > 1 && <button type="button" className="btn btn-ghost btn-sm" aria-label={`Remove promise ${i + 1}`}
                                                      onClick={() => setPromises(promises.filter((_, j) => j !== i))}><Icon.trash size={14} /></button>}
            </div>))}
          {edit && promises.length < 10 && <button type="button" className="btn btn-ghost btn-sm self-start" onClick={() => setPromises([...promises, ""])}><Icon.plus size={13} />Add a promise</button>}
        </fieldset>

        <fieldset className="m-0 border-0 p-0">
          <legend className="label mb-1 p-0">Dimension targets</legend>
          <span className="hint">The % of rows each dimension must reach. Leave a dimension empty if it doesn't matter for this table.
            A target with no checks behind it counts as not met.</span>
          <div className="mt-3 grid gap-x-4 gap-y-3 sm:grid-cols-2">
            {DIMENSIONS.map(d => {
              const now = scores[d.key as Dimension]?.score;
              return (
                <label key={d.key} className="flex items-center gap-3">
                  <span className="min-w-0 flex-1"><span className="block text-[13.5px] font-semibold">{d.label}</span>
                    <span className="block text-xs text-muted">{now != null ? <>Now <span style={{ color: band(now).text }}>{pct(now)}</span></> : d.question}</span></span>
                  <span className="flex items-center gap-1">
                    <input type="number" inputMode="decimal" min={0} max={100} step="0.1" className="input w-[86px] text-right" value={targets[d.key]} disabled={!edit}
                           aria-label={`${d.label} target, percent`} placeholder="–"
                           onChange={e => { setTargets({ ...targets, [d.key]: e.target.value }); setError(""); }} />
                    <span className="text-[13px] text-muted" aria-hidden="true">%</span></span>
                </label>);
            })}
          </div>
        </fieldset>

        {edit && others > 0 && (
          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 px-4 py-3">
            <input type="checkbox" className="mt-0.5 h-[18px] w-[18px] shrink-0 accent-brand" checked={copy} onChange={e => setCopy(e.target.checked)} />
            <span className="text-[13.5px]"><span className="font-semibold">Also use this SLA, these promises and targets for {pl(others, "other table")}</span>
              <span className="block text-[13px] text-muted">Only fills what those tables don't have yet; nothing they have is replaced. Descriptions stay per table.</span></span>
          </label>)}
      </form>
    </Drawer>
  );
}

// ---------------------------------------------------------------- 3. profiling
export function ProfileStage({ v, productId }: { v: Onboarding; productId: number }) {
  const toast = useToast();
  const qc = useQueryClient();
  const [starting, setStarting] = useState<number[]>([]);
  const supported = v.tables.filter(t => t.quality.supported);
  const skipped = v.tables.length - supported.length;
  const todo = supported.filter(t => t.can_manage_quality && !t.quality.profiled_at && !t.quality.running?.includes("profile"));
  const sample = v.sample_fraction == null ? null : v.sample_fraction >= 1 ? "all rows" : `a ${Math.round(v.sample_fraction * 100)}% sample of rows`;

  const start = async (rows: OnboardingTable[]) => {
    if (rows.length > 3 && !confirm(`Start ${rows.length} profiling runs? Each one is a Databricks job.`)) return;
    setStarting(s => [...s, ...rows.map(r => r.table_id)]);
    let ok = 0;
    for (const r of rows) {
      try { await post(`/api/dq/tables/${r.table_id}/suggest`); ok++; }
      catch (e) { toast(`${r.table_name}: ${errorText(e)}`, true); }
    }
    if (ok) toast(ok === 1 ? `Profiling ${rows[0].table_name}. Suggested checks appear when it's done.` : `Profiling ${ok} tables.`);
    setStarting(s => s.filter(id => !rows.some(r => r.table_id === id)));
    qc.invalidateQueries({ queryKey: ["onboarding", productId] });
    for (const r of rows) qc.invalidateQueries({ queryKey: ["dq", r.table_id] });
  };

  if (!v.quality_on) return <p className="m-0 text-[13.5px] text-muted">Data quality isn't turned on in this CatOS, so profiling doesn't apply.</p>;
  const blocked = !!v.quality_problem;
  return <>
    {blocked && <SetupNote text={v.quality_problem!} />}
    <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
      <p className="m-0 max-w-[640px] text-[13.5px] text-slate-700">DQX reads each Databricks table{sample ? <> ({sample})</> : null}, profiles every column
        and suggests checks. Suggestions wait for you in the quality step. Each run is a Databricks job.</p>
      {todo.length > 1 && !blocked && <button type="button" className="btn btn-primary" disabled={starting.length > 0} onClick={() => start(todo)}>
        <Icon.sparkle size={15} />Profile the {todo.length} not done yet</button>}
    </div>
    <ul className="m-0 list-none rounded-xl border border-slate-200 p-0">
      {supported.map(t => {
        const running = t.quality.running?.includes("profile") || starting.includes(t.table_id);
        return (
          <li key={t.table_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-slate-100 px-4 py-3 last:border-b-0">
            <PlatformTile type={t.source_type} size={28} />
            <span className="min-w-[180px] flex-1"><span className="block truncate text-sm font-semibold">{t.table_name}</span>
              <span className="block text-xs text-muted">{running ? "Profiling now…" : t.quality.profiled_at
                ? <>Profiled {ago(t.quality.profiled_at)} · {pl(t.quality.suggested ?? 0, "suggestion")} waiting</> : "Not profiled yet"}</span></span>
            {running ? <span className="tag bg-sky-100 text-sky-900" role="status">Running</span>
              : t.quality.profiled_at ? <span className="tag bg-green-50 text-green-800"><Icon.check size={11} />Profiled</span> : null}
            {t.can_manage_quality && !running && !blocked && (
              <button type="button" className={`btn btn-sm ${t.quality.profiled_at ? "btn-outline" : "btn-primary"}`} onClick={() => start([t])}
                      aria-label={`${t.quality.profiled_at ? "Profile again" : "Run profiling"}: ${t.table_name}`}>
                {t.quality.profiled_at ? "Profile again" : "Run profiling"}</button>)}
          </li>);
      })}
      {!supported.length && <li className="px-4 py-6 text-center text-[13px] text-muted">None of this product's tables are on Databricks.</li>}
    </ul>
    {skipped > 0 && <p className="hint mt-2 mb-0">{pl(skipped, "table")} {skipped === 1 ? "isn't" : "aren't"} on Databricks (for example Power BI reports or SQL Server):
      the quality steps don't apply to {skipped === 1 ? "it" : "them"} and don't block certification.</p>}
    {supported.length > 0 && !supported.some(t => t.can_manage_quality) && <p className="hint mt-2 mb-0">Admins, data engineers and this product's data stewards run profiling.</p>}
  </>;
}

// ------------------------------------------------------------- 4. quality rules
export function RulesStage({ v }: { v: Onboarding }) {
  const supported = v.tables.filter(t => t.quality.supported);
  const [open, setOpen] = useState<number | null>(() => supported.find(t => !t.ready_to_certify && t.quality.profiled_at)?.table_id ?? null);
  if (!v.quality_on) return <p className="m-0 text-[13.5px] text-muted">Data quality isn't turned on in this CatOS, so quality rules don't apply.</p>;
  return <>
    {v.quality_problem && <SetupNote text={v.quality_problem} />}
    <p className="m-0 mb-3 text-[13.5px] text-slate-700">Accept the checks DQX suggested, add your own for each dimension, then run them.
      A table is ready when every dimension with a target scores at or above it.</p>
    <ul className="m-0 list-none rounded-xl border border-slate-200 p-0">
      {supported.map(t => {
        const q = t.quality, expanded = open === t.table_id;
        const met = t.checks.find(i => i.key === "targets_met");
        return (
          <li key={t.table_id} className="border-b border-slate-100 last:border-b-0">
            <h3 className="m-0">
              <button type="button" aria-expanded={expanded} aria-controls={`rules-${t.table_id}`} onClick={() => setOpen(expanded ? null : t.table_id)}
                      className="flex w-full cursor-pointer flex-wrap items-center gap-x-4 gap-y-2 border-0 bg-transparent px-4 py-3 text-left hover:bg-slate-50">
                <ScoreRing score={q.score} size={46} label="Not run yet" />
                <span className="min-w-[180px] flex-1"><span className="block truncate text-sm font-semibold text-slate-900">{t.table_name}</span>
                  <span className="block text-xs text-muted">{pl(q.active ?? 0, "rule")} on · {pl(q.suggested ?? 0, "suggestion")} waiting
                    {q.checked_at ? <> · run {ago(q.checked_at)}</> : null}{q.running?.includes("check") ? " · running now" : ""}</span></span>
                <span className={`tag ${t.ready_to_certify ? "bg-green-50 text-green-800" : "bg-amber-50 text-amber-900"}`}>
                  {t.ready_to_certify ? <><Icon.check size={11} />Meets targets</> : !q.profiled_at ? "Profile first" : !(q.active ?? 0) ? "No rules on" : q.score == null ? "Not run yet" : "Below target"}</span>
                <span aria-hidden="true" className={`text-slate-400 transition-transform ${expanded ? "rotate-90" : ""}`}><Icon.chevronRight size={16} /></span>
              </button>
            </h3>
            {met?.hint && !expanded && <p className="m-0 px-4 pb-3 pl-[72px] text-xs text-amber-800">{met.hint}</p>}
            {expanded && <div id={`rules-${t.table_id}`} className="border-t border-slate-100 bg-slate-50/60 px-4 py-4">
              {q.gaps.length > 0 && <ul className="m-0 mb-3 flex list-none flex-wrap gap-1.5 p-0" aria-label="Targets not met">
                {q.gaps.map(g => <li key={g.dimension} className="tag h-auto max-w-full bg-amber-100 py-1 whitespace-normal text-amber-900">{g.text}</li>)}</ul>}
              <TableRules tableId={t.table_id} />
            </div>}
          </li>);
      })}
      {!supported.length && <li className="px-4 py-6 text-center text-[13px] text-muted">None of this product's tables are on Databricks.</li>}
    </ul>
  </>;
}

/** The table page's quality panel, embedded: it needs the table's columns for "Add check". */
function TableRules({ tableId }: { tableId: number }) {
  const q = useQuery({ queryKey: ["table", tableId], queryFn: () => api<TableDetail>(`/api/catalog/tables/${tableId}`) });
  if (q.error) return <p className="m-0 text-[13px] text-red-800">{q.error.message}</p>;
  if (!q.data) return <p className="m-0 text-[13px] text-muted">Loading…</p>;
  return <QualityPanel tableId={tableId} columns={q.data.columns.map(c => ({ name: c.column_name, type: c.data_type }))} />;
}

/** Why DQX can't run on this server right now, said once and calmly (instead of an error on every button). */
function SetupNote({ text }: { text: string }) {
  return (
    <div role="note" className="mb-4 flex items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
      <span className="mt-0.5 shrink-0 text-slate-500"><Icon.plug size={16} /></span>
      <p className="m-0 text-[13.5px] text-slate-700"><span className="block font-semibold text-slate-900">Profiling and checks can't start on this server right now.</span>
        {text} What's already been profiled and checked still shows.</p>
    </div>
  );
}

// ---------------------------------------------------------- 5. publish & certify
const ACTION_LABEL: Record<LifecycleAction, string> = {
  publish: "Publish", withdraw: "Withdraw to draft", send_back: "Send back", certify: "Certify", revoke: "Take certification away",
};
const ACTION_DONE: Record<LifecycleAction, string> = {
  publish: "Published. A data steward will review it.", withdraw: "Back to draft.", send_back: "Sent back to the owner.",
  certify: "Certified.", revoke: "Certification taken away.",
};

export function PublishStage({ v, product }: { v: Onboarding; product: DataProduct }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const { allowed } = useSession();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<LifecycleAction | null>(null);
  const [error, setError] = useState("");
  const [cheer, setCheer] = useState(false);          // just certified: play the seal once
  const noteId = useId();
  useEffect(() => { setNote(""); setError(""); }, [v.status]);
  useEffect(() => { if (!cheer) return; const t = window.setTimeout(() => setCheer(false), 2600); return () => window.clearTimeout(t); }, [cheer]);

  const act = async (action: LifecycleAction) => {
    if ((action === "send_back" || action === "revoke") && !note.trim()) { setError("Write a note first: say what needs to change, so the owner knows what to fix."); return; }
    if (action === "revoke" && !confirm(`Take ${product.name}'s certification away? It goes back to "in review".`)) return;
    setBusy(action); setError("");
    try {
      await post(`/api/data-products/${product.id}/lifecycle`, { action, note: note.trim() || null });
      toast(ACTION_DONE[action]);
      if (action === "certify") setCheer(true);
      invalidate();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };

  const steps: { key: string; label: string; who: string; when: string | null; by: string | null }[] = [
    { key: "draft", label: "Draft", who: "The owner sets it up", when: null, by: null },
    { key: "published", label: "Published", who: "The owner says it's ready", when: v.published_at, by: v.published_by },
    { key: "certified", label: "Certified", who: "A data steward reviews and certifies", when: v.certified_at, by: v.certified_by },
  ];
  const at = steps.findIndex(s => s.key === v.status);
  const notReady = (key: "ready_to_publish" | "ready_to_certify") => v.tables.filter(t => !t[key]);
  const blockPublish = notReady("ready_to_publish"), blockCertify = notReady("ready_to_certify");
  const missingDetails = v.product_items.filter(i => !i.done);
  const a = v.actions;
  const any = Object.values(a).some(Boolean);
  const needsNote = a.send_back || a.revoke;

  return (
    <div className="flex flex-col gap-5">
      <ol className="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Status">
        {steps.map((s, i) => (
          <li key={s.key} aria-current={i === at ? "step" : undefined}
              className={`relative min-w-[160px] flex-1 rounded-xl border px-4 py-3 ${i === at ? "border-brand bg-brand-soft" : i < at ? "border-green-200 bg-green-50" : "border-slate-200"}`}>
            <span className="flex items-center gap-2 text-[13.5px] font-semibold">{i < at && <Icon.check size={13} />}{s.label}{i === at && <span className="sr-only"> (now)</span>}
              {cheer && s.key === "certified" && <CertBurst />}</span>
            <span className="block text-xs text-muted">{s.when ? <>{s.by ? `${s.by}, ` : ""}{ago(s.when)}</> : s.who}</span>
          </li>))}
      </ol>

      {v.review_note && (
        <div role="note" className={`rounded-xl border px-4 py-3 text-[13.5px] ${v.status === "draft" ? "border-amber-200 bg-amber-50 text-amber-950" : "border-slate-200 bg-slate-50"}`}>
          <p className="m-0 font-semibold">{v.status === "draft" ? "Sent back" : v.status === "certified" ? "Steward's note" : "Note"}{v.reviewed_by ? ` by ${v.reviewed_by}` : ""}{v.reviewed_at ? `, ${ago(v.reviewed_at)}` : ""}</p>
          <p className="m-0 mt-1 whitespace-pre-line">{v.review_note}</p>
        </div>)}
      {v.attention && (
        <p role="alert" className="m-0 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13.5px] text-red-900">
          Certified, but {pl(blockCertify.length, "table")} no longer {blockCertify.length === 1 ? "meets its" : "meet their"} targets: {blockCertify.slice(0, 5).map(t => t.table_name).join(", ")}.
          A data steward may want to take the certification away until it's fixed.</p>)}

      {v.own_review && (
        <p role="note" className="m-0 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-[13.5px] text-sky-950">
          You published this data product, so another data steward certifies it. That way two people have checked it.
          You can still send it back or withdraw it.</p>)}

      <div className="grid gap-4 md:grid-cols-2">
        <Readiness title="Ready to publish" ok={v.ready.publish}
                   lines={[missingDetails.length ? `Product details: ${missingDetails.map(i => i.label.toLowerCase()).join(", ")}` : null,
                           blockPublish.length ? `${pl(blockPublish.length, "table")} not described yet: ${names(blockPublish)}` : null]} />
        <Readiness title="Ready to certify" ok={v.ready.certify}
                   lines={[!v.ready.publish ? "Everything needed to publish" : null,
                           blockCertify.length ? `${pl(blockCertify.length, "table")} not profiled, checked and meeting targets yet: ${names(blockCertify)}` : null]} />
      </div>

      {any ? (
        <div className="flex flex-col gap-3 rounded-xl border border-slate-200 px-4 py-4">
          {error && <p role="alert" className="m-0 rounded-lg bg-red-50 px-3 py-2 text-[13.5px] font-medium text-red-900">{error}</p>}
          {(needsNote || a.certify) && (
            <div className="flex flex-col gap-1.5">
              <label htmlFor={noteId} className="label">Note for the owner{a.certify && !needsNote ? <span className="font-normal text-muted"> (optional)</span> : null}</label>
              <textarea id={noteId} className="input h-auto min-h-[64px] resize-y py-2" maxLength={1000} value={note} onChange={e => { setNote(e.target.value); setError(""); }}
                        placeholder={a.send_back ? "What needs to change before it can be certified? (needed to send it back)" : a.revoke ? "Why the certification is being taken away (needed)" : "What it's good for"} />
            </div>)}
          <div className="flex flex-wrap items-center gap-2">
            {a.publish && <button type="button" className="btn btn-primary" disabled={!!busy || !v.ready.publish} onClick={() => act("publish")}
                                  aria-describedby={!v.ready.publish ? `${noteId}-why` : undefined}><Icon.seal size={15} />{busy === "publish" ? "Publishing…" : "Publish"}</button>}
            {a.certify && <button type="button" className="btn btn-primary" disabled={!!busy || !v.ready.certify} onClick={() => act("certify")}
                                  aria-describedby={!v.ready.certify ? `${noteId}-why` : undefined}><Icon.seal size={15} />{busy === "certify" ? "Certifying…" : "Certify"}</button>}
            {a.send_back && <button type="button" className="btn btn-outline" disabled={!!busy} onClick={() => act("send_back")}>{busy === "send_back" ? "Sending…" : ACTION_LABEL.send_back}</button>}
            {a.withdraw && <button type="button" className="btn btn-ghost" disabled={!!busy} onClick={() => act("withdraw")}>{ACTION_LABEL.withdraw}</button>}
            {a.revoke && <button type="button" className="btn btn-danger btn-sm" disabled={!!busy} onClick={() => act("revoke")}>{ACTION_LABEL.revoke}</button>}
          </div>
          {((a.publish && !v.ready.publish) || (a.certify && !v.ready.certify)) &&
            <p id={`${noteId}-why`} className="hint m-0">Finish the items above first.</p>}
        </div>
      ) : (
        <p className="m-0 text-[13px] text-muted">
          {v.status === "draft" ? "The product's owner publishes it once it's ready." : v.status === "published" ? `A data steward of this product${allowed("users.manage") ? "" : " (or an admin)"} reviews and certifies it.` : "Certified. A data steward can take the certification away if it stops meeting its promises."}
        </p>)}
    </div>
  );
}

/** The one celebration in CatOS: a seal lands on "Certified", a ring spreads and a few sparks fly. */
const SPARKS = [[0, -34], [24, -24], [34, 0], [24, 24], [0, 34], [-24, 24], [-34, 0], [-24, -24]];
function CertBurst() {
  return (
    <span aria-hidden="true" className="pointer-events-none relative ml-auto grid h-9 w-9 place-items-center">
      <span className="cert-ring absolute inset-0 rounded-full border-2 border-green-500" />
      {SPARKS.map(([dx, dy], i) => (
        <span key={i} className="cert-spark absolute h-1.5 w-1.5 rounded-full" style={{ ["--dx" as string]: `${dx}px`, ["--dy" as string]: `${dy}px`,
          background: i % 2 ? "#B8D896" : "#16A34A", animationDelay: `${120 + i * 15}ms` }} />))}
      <span className="cert-seal grid h-9 w-9 place-items-center rounded-full bg-green-600 text-white shadow-[0_6px_16px_rgb(22_163_74/.35)]"><Icon.seal size={18} /></span>
    </span>
  );
}

const names = (rows: OnboardingTable[]) => rows.slice(0, 4).map(t => t.table_name).join(", ") + (rows.length > 4 ? ` and ${rows.length - 4} more` : "");

function Readiness({ title, ok, lines }: { title: string; ok: boolean; lines: (string | null)[] }) {
  const left = lines.filter(Boolean) as string[];
  return (
    <div className={`rounded-xl border px-4 py-3 ${ok ? "border-green-200 bg-green-50" : "border-slate-200"}`}>
      <p className="m-0 flex items-center gap-2 text-[13.5px] font-semibold">
        <span className={ok ? "text-green-700" : "text-amber-700"} aria-hidden="true">{ok ? <Icon.check size={14} /> : <Icon.warn size={14} />}</span>
        {title}<span className="sr-only">: {ok ? "yes" : "not yet"}</span></p>
      {ok ? <p className="m-0 mt-1 text-[13px] text-green-900">Everything needed is done.</p>
        : <ul className="m-0 mt-1.5 flex list-none flex-col gap-1 p-0 text-[13px] text-slate-700">{left.map(l => <li key={l}>{l}</li>)}</ul>}
    </div>
  );
}

/** The small status and type badges, for cards and the product page header. */
export function StatusBadge({ status, attention = false }: { status: DataProduct["status"]; attention?: boolean }) {
  const s = STATUS[status] ?? STATUS.published;
  return <span className={`tag gap-1 font-semibold ${attention ? "bg-red-100 text-red-900" : s.tone}`} title={attention ? "Certified, but no longer meeting every target" : s.hint}>
    {status === "certified" && <Icon.seal size={11} />}{attention ? "Needs attention" : s.label}</span>;
}

export function TypeBadge({ type }: { type: DataProduct["product_type"] }) {
  if (!type) return null;
  const t = PRODUCT_TYPES[type];
  return <span className={`tag font-semibold ${t.tone}`} title={t.hint}>{t.label}</span>;
}
