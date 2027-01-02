import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api, post, put } from "../../lib/api";
import { REFRESH, STALE_DAYS, ago, bytes, daysSince, dqCanCheck, pl, platformName, scopeOf } from "../../lib/format";
import { useScans, useSla } from "../../lib/queries";
import { RequestAccessButton } from "./RequestAccess";
import { useSession } from "../../app/session";
import { QualityPanel, QualitySummary } from "../dq/QualityPanel";
import { useDqTable } from "../../lib/queries";
import type { DqProfile } from "../../lib/types";
import { num } from "../dq/describe";
import type { Dimension, PersonRef, TableColumn, TableDetail, TablePromises } from "../../lib/types";
import { dimensionLabel } from "../../ui/Dimensions";
import { Labels, TableBadge } from "../../ui/Badge";
import { Empty, ReviewPill, RunStatusPill } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";
import { EditTableDialog } from "./EditTableDialog";
import { ColumnLineageCard } from "./ColumnLineage";
import { LineageCard } from "./LineageGraph";

// Panel 10 of the sketch: columns, lineage, transformation, usage (plus quality and the table's history)
const TABS = ["Columns", "Lineage", "Transformation", "Usage", "Quality", "History"] as const;
type Tab = typeof TABS[number];

// One table: what it is, its columns, where its data comes from and goes, and its scan history.
export function TablePage() {
  const { pathname, search } = useLocation();
  const id = Number(pathname.split("/").pop());
  const dqOn = useSession().moduleOn("dq");
  // ?tab=quality (from a card's DQ score) opens straight on Quality
  const [tab, setTab] = useState<Tab>(() => TABS.find(n => n.toLowerCase() === new URLSearchParams(search).get("tab"))
    ?? (new URLSearchParams(search).get("tab") === "activity" ? "History" : "Columns"));
  const q = useQuery({ queryKey: ["table", id], queryFn: () => api<TableDetail>(`/api/catalog/tables/${id}`), enabled: id > 0 });
  const [editing, setEditing] = useState(false);
  const t = q.data;
  const canCheck = dqCanCheck(t?.source_type);                         // DQX runs on Databricks tables only
  const dqView = useDqTable(id, dqOn && canCheck).data;
  const profile = dqView?.profile ?? undefined;   // column profile from DQX, if it has run
  const stats = dqView?.stats ?? null;            // size and freshness, from DESCRIBE DETAIL
  const why = !dqOn ? "Quality checks (Databricks DQX) run once an admin turns on the data quality module."
    : "Quality checks (Databricks DQX) run on Databricks tables. Check the table this one is built from instead.";
  if (q.error) return <div className="card"><Empty title="Table not found">{q.error.message} <Link to="/catalog">Back to the catalog</Link></Empty></div>;
  if (!t) return null;
  // each neighbour once, and never the table itself (a MERGE into itself is a lineage row too)
  const upstream = [...new Set(t.lineage.filter(l => l.target_full_name === t.full_name && l.source_full_name !== t.full_name).map(l => l.source_full_name))];
  const downstream = [...new Set(t.lineage.filter(l => l.source_full_name === t.full_name && l.target_full_name !== t.full_name).map(l => l.target_full_name))];

  return (
    <>
      <nav aria-label="Breadcrumb" className="crumbs -mt-1 flex flex-wrap items-center gap-1.5 text-[13px] text-muted">
        <Link to="/catalog">Data discovery</Link><span aria-hidden="true">/</span>
        <Link to={`/catalog?q=${encodeURIComponent(t.source_name)}`}>{t.source_name}</Link><span aria-hidden="true">/</span>
        <Link to={`/catalog?q=${encodeURIComponent(t.container)}`}>{t.container}</Link><span aria-hidden="true">/</span>
        <Link to={`/catalog?q=${encodeURIComponent(scopeOf(t))}`}>{t.schema_name}</Link><span aria-hidden="true">/</span>
        <span className="font-medium text-slate-900">{t.table_name}</span>
      </nav>

      {t.badge === "deprecated" && <DeprecatedNote t={t} />}

      <section className="card flex flex-wrap items-start gap-6 px-[26px] py-6">
        <div className="grid h-[52px] w-[52px] shrink-0 place-items-center rounded-[14px] bg-sky-100 text-sky-800"><Icon.table size={26} /></div>
        <div className="min-w-0 flex-[1_1_420px]">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 break-all text-[28px] font-semibold tracking-tight">{t.table_name}</h1>
            <span className="tag bg-sky-100 text-sky-800">{t.asset_type ? t.asset_type[0].toUpperCase() + t.asset_type.slice(1).toLowerCase() : "Table"}</span>
            {t.format && <span className="tag bg-slate-100 text-slate-700">{t.format}</span>}
            <TableBadge badge={t.badge} note={t.badge_note} />
          </div>
          <p className="mt-2 mb-0 max-w-[720px] text-sm leading-relaxed whitespace-pre-line text-slate-700">
            {t.description || <span className="text-muted">No description yet.{t.can_curate ? " Use Edit details to add one." : ""}</span>}
          </p>
          <Provenance t={t} />
          <dl className="mt-4 mb-0 flex flex-wrap gap-x-7 gap-y-2.5 text-[13px]">
            <Meta label="Source">{platformName(t.source_type)} · {t.source_name}</Meta>
            <Meta label="Data product">{t.data_products.length ? t.data_products.map((p, i) => <span key={p.id}>{i > 0 && ", "}<Link to={`/products/${p.id}`} className="hit">{p.name}</Link></span>) : "None"}</Meta>
            <Meta label="Domain">{t.domains.length ? t.domains.map(d => d.path.join(" › ")).join(", ") : <span className="text-muted">None</span>}
              {t.domains[0]?.via === "tag" && <span className="ml-1 text-xs text-muted">{t.domains[0].id ? "(from its tag)" : "(tag only, no such domain yet)"}</span>}</Meta>
            <Meta label="Data owner"><People people={t.owners} none={t.data_products.length ? "Not assigned" : "Not in a data product"} /></Meta>
            <Meta label="Data steward"><People people={t.stewards} none="Not assigned" /></Meta>
            <Meta label="Columns">{t.column_count}</Meta>
            {stats?.row_count != null && <Meta label="Rows">{stats.row_count.toLocaleString()}</Meta>}
            {stats?.size_bytes != null && <Meta label="Size">{bytes(stats.size_bytes)}{stats.num_files ? <span className="text-muted"> · {pl(stats.num_files, "file")}</span> : null}</Meta>}
            {stats?.last_modified && (() => {
              const days = daysSince(stats.last_modified)!;
              return <Meta label="Data updated"><span className={days >= STALE_DAYS ? "font-medium text-amber-900" : undefined}
                title={new Date(stats.last_modified).toLocaleString()}>{days >= STALE_DAYS ? `${days} days ago` : ago(stats.last_modified)}</span></Meta>;
            })()}
            <Meta label="Last scanned">{ago(t.scanned_at)}</Meta>
            {t.labels.length > 0 && <Meta label="Tags"><Labels labels={t.labels} /></Meta>}
            {Object.keys(t.tags).length > 0 && (
              <Meta label={t.source_type === "unity" ? "Unity Catalog tags" : "Source tags"}><span className="flex flex-wrap gap-1.5">
                {Object.entries(t.tags).sort(([a], [b]) => a.localeCompare(b)).map(([k, v]) => (
                  <span key={k} className="tag bg-slate-100 font-normal text-slate-700"><span className="text-muted">{k}{v ? ":" : ""}</span>{v && <b className="font-semibold text-slate-800">{v}</b>}</span>
                ))}</span></Meta>
            )}
            {t.location && <Meta label="Location">{/^https:\/\//.test(t.location)
              ? <a href={t.location} target="_blank" rel="noreferrer" className="text-[13px]">Open in {t.source_type === "powerbi" ? "Power BI" : "the source"}</a>
              : <span className="mono text-xs break-all">{t.location}</span>}</Meta>}
          </dl>
        </div>
        <div className="flex shrink-0 flex-col items-stretch gap-2">
          <RequestAccessButton target={{ table_id: t.id, name: t.full_name }} />
          {t.can_curate && <button type="button" className="btn btn-outline" onClick={() => setEditing(true)}><Icon.edit size={16} />Edit details</button>}
        </div>
      </section>
      {t.can_curate && <EditTableDialog t={t} open={editing} onClose={() => setEditing(false)} />}

      <div role="tablist" aria-label="Table sections" className="flex flex-wrap gap-1 border-b border-slate-200">
        {TABS.map(name => (
          <button key={name} type="button" role="tab" aria-selected={tab === name} onClick={() => setTab(name)}
                  className={`-mb-px cursor-pointer border-0 border-b-2 bg-transparent px-3.5 py-2.5 text-sm ${tab === name ? "border-brand font-semibold text-brand" : "border-transparent font-medium text-muted hover:text-slate-900"}`}>
            {name === "Columns" ? `Columns (${t.columns.length})` : name}</button>
        ))}
      </div>

      <div className="flex flex-wrap items-start gap-5">
        <div className="min-w-0 flex-[2_1_600px]">
          {tab === "Columns" && <ColumnsCard t={t} profile={profile} />}
          {tab === "Lineage" && <div className="flex flex-col gap-5"><LineageCard t={t} upstream={upstream} downstream={downstream} wide />{t.asset_type !== "report" && <ColumnLineageCard t={t} wide />}</div>}
          {tab === "Quality" && (dqOn && canCheck ? <QualityPanel tableId={t.id} columns={t.columns.map(c => ({ name: c.column_name, type: c.data_type }))} /> : <QualityCard why={why} />)}
          {tab === "Transformation" && <UsagePanel t={t} side="writes" />}
          {tab === "Usage" && <UsagePanel t={t} side="reads" />}
          {tab === "History" && <ActivityCard t={t} />}
        </div>
        <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-5">
          <UseCard t={t} />
          <PromisesCard tableId={t.id} />
          {tab !== "Quality" && (dqOn && canCheck ? <QualitySummary tableId={t.id} onOpen={() => setTab("Quality")} /> : <QualityCard why={why} />)}
          {tab !== "Lineage" && <LineageCard t={t} upstream={upstream} downstream={downstream} />}
        </div>
      </div>
    </>
  );
}

const Meta = ({ label, children }: { label: string; children: ReactNode }) =>
  <div><dt className="text-muted">{label}</dt><dd className="m-0 mt-0.5 font-medium">{children}</dd></div>;

/** Columns, and when DQX has profiled the table: how filled each one is, distinct values, and range. */
function ColumnsCard({ t, profile }: { t: TableDetail; profile?: DqProfile }) {
  const [all, setAll] = useState(false);
  const cols = all ? t.columns : t.columns.slice(0, 12);
  const stats = new Map((profile?.columns ?? []).map(c => [c.name, c]));
  const rows = profile?.rows ?? 0;
  const dash = <span className="text-slate-500"><span aria-hidden="true">—</span><span className="sr-only">Not profiled</span></span>;
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <h2 className="m-0 text-base font-semibold">Columns</h2>
        {profile && <span className="text-[13px] text-muted">Profiled by DQX {ago(profile.profiled_at)} · {profile.sampled ? "sample of " : ""}{rows.toLocaleString()} rows</span>}
      </div>
      {!t.columns.length ? (t.asset_type === "report"
        ? <Empty title="Reports have no columns">The Lineage tab shows which tables this report is built on.</Empty>
        : <Empty title="No column details">The platform didn't return columns for this table.</Empty>) : (
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={"Columns"}><table className={`tbl ${profile ? "min-w-[760px]" : "min-w-[560px]"}`}><caption className="sr-only">{"Columns"}</caption>
            <thead><tr><th>Column</th><th>Type</th><th>Description</th>
              {profile ? <><th>Filled</th><th className="text-right">Distinct</th><th>Range</th></> : <th className="text-right">Nullable</th>}</tr></thead>
            <tbody>{cols.map(c => {
              const p = stats.get(c.column_name);
              const missing = p ? p.nulls + p.empty : 0;
              const filled = p && rows ? 100 * (rows - missing) / rows : null;
              return (
              <tr key={c.position}>
                <td className="mono font-semibold whitespace-nowrap">{c.column_name}</td>
                <td className="mono whitespace-nowrap text-muted">{c.data_type}</td>
                <td className="min-w-[160px] leading-snug text-slate-700"><ColumnDescription t={t} c={c} /></td>
                {profile ? <>
                  <td className="whitespace-nowrap">{filled === null ? dash : (
                    <span className="flex items-center gap-2" title={missing ? `${missing.toLocaleString()} empty of ${rows.toLocaleString()}` : "Every row has a value"}>
                      <span aria-hidden="true" className="h-1.5 w-14 overflow-hidden rounded-full bg-slate-200">
                        <span className={`block h-full rounded-full ${filled >= 99.95 ? "bg-green-700" : filled >= 95 ? "bg-amber-600" : "bg-red-700"}`} style={{ width: `${filled}%` }} /></span>
                      <span className={`text-[13px] ${missing ? "font-medium text-slate-900" : "text-muted"}`}>{missing ? `${filled >= 99.95 ? ">99.9" : Math.floor(filled * 10) / 10}%` : "100%"}</span>
                    </span>)}</td>
                  <td className="text-right text-[13px] whitespace-nowrap text-slate-700">{!p ? dash
                    : profile.exact && p.distinct === rows - p.nulls && p.nulls === 0 ? <span className="font-medium text-slate-900">unique</span>
                    : `${profile.exact ? "" : "≈"}${p.distinct.toLocaleString()}`}</td>
                  <td className="mono text-xs leading-snug text-slate-700">{p?.min != null && p.max != null ? (
                    <span className="flex flex-col whitespace-nowrap"><span>{num(p.min) ?? p.min.slice(0, 19)}</span><span className="text-muted">to {num(p.max) ?? p.max.slice(0, 19)}</span></span>) : dash}</td>
                </> : <td className="text-right text-muted">{c.nullable ? "Yes" : "No"}</td>}
              </tr>);
            })}
            </tbody>
          </table>
        </div>
      )}
      {t.columns.length > 12 && (
        <div className="border-t border-slate-100 px-5 py-3 text-[13px] text-muted">
          Showing {cols.length} of {t.columns.length} columns ·{" "}
          <button type="button" className="cursor-pointer border-0 bg-transparent p-0 font-medium text-brand" onClick={() => setAll(!all)}>{all ? "Show fewer" : "Show all"}</button>
        </div>
      )}
      {profile && <p className="hint m-0 border-t border-slate-100 px-5 py-3">Filled counts empty text as missing. Ranges show for numbers and dates only, so no text values leave Databricks.{profile.exact ? "" : " Distinct counts are estimates (≈) on tables this big."}</p>}
    </section>
  );
}

/** When the data quality module (Databricks DQX) is off, this says so instead of showing numbers. */
function QualityCard({ why }: { why: string }) {
  return (
    <section className="card px-5 py-[18px]">
      <h2 className="m-0 mb-3.5 text-base font-semibold">Data quality</h2>
      <div className="flex items-center gap-[18px]">
        <svg width="80" height="80" viewBox="0 0 100 100" aria-hidden="true">
          <circle cx="50" cy="50" r="42" fill="none" stroke="#E2E8F0" strokeWidth="10" strokeDasharray="6 6" />
          <text x="50" y="57" textAnchor="middle" fontSize="20" fontWeight="600" fill="#94A3B8">—</text>
        </svg>
        <div className="text-[13px] leading-normal text-slate-700">
          <div className="font-semibold text-slate-900">Not checked</div>
          {why}
        </div>
      </div>
    </section>
  );
}

export { sharedPrefix } from "./LineageGraph";

/** A table name that may break onto the next line only after "_" or ".", never inside a word. */
function Wrap({ name }: { name: string }) {
  return <>{name.split(/(?<=[_.])/).map((part, i) => <span key={i}>{i > 0 && <wbr />}{part}</span>)}</>;
}

function ActivityCard({ t }: { t: TableDetail }) {
  const scans = (useScans().data ?? []).filter(r => r.cadence_source_id === t.cadence_source_id);
  return (
    <section className="card overflow-hidden">
      <div className="border-b border-slate-100 px-5 py-4"><h2 className="m-0 text-base font-semibold">Scans of {scopeOf(t)}</h2></div>
      {!scans.length ? <Empty title="No scans recorded" /> : (
        <table className="tbl"><caption className="sr-only">{`Scans of ${scopeOf(t)}`}</caption>
          <thead><tr><th>Started</th><th>Found</th><th>Result</th><th>Review</th></tr></thead>
          <tbody>{scans.map(r => (
            <tr key={r.id}><td className="text-muted">{ago(r.started_at)}</td><td>{r.status === "success" ? pl(r.tables_found, "table") : "—"}</td>
              <td><RunStatusPill status={r.status} /></td><td><ReviewPill status={r.review_status} /></td></tr>))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** Owners or stewards: each name links to email them; nobody assigned says so plainly. */
function People({ people, none }: { people: PersonRef[]; none: string }) {
  if (!people.length) return <span className="text-muted">{none}</span>;
  return <>{people.map((p, i) => (
    <span key={p.email ?? p.name}>{i > 0 && ", "}{p.email ? <a href={`mailto:${p.email}`} title={p.email} className="hit">{p.name}</a> : p.name}</span>
  ))}</>;
}

/** Who wrote the description, and the badge's note: so people can judge how far to trust it. */
function Provenance({ t }: { t: TableDetail }) {
  const by = (email: string | null) => email ? email.split("@")[0] : "someone";
  const lines: ReactNode[] = [];
  if (t.description_from === "catos" && t.curation.description_at)
    lines.push(<span key="d">Written in CatOS by {by(t.curation.description_by)}, <time dateTime={t.curation.description_at} title={new Date(t.curation.description_at).toLocaleString()}>{ago(t.curation.description_at)}</time>{t.source_description ? " (the source has its own description too)" : ""}</span>);
  else if (t.description_from === "source") lines.push(<span key="d">From the source</span>);
  if (t.badge === "certified" && t.curation.badge_at)
    lines.push(<span key="b" className="text-green-900">Certified by {by(t.curation.badge_by)}, {ago(t.curation.badge_at)}{t.badge_note ? `: ${t.badge_note}` : ""}</span>);
  if (!lines.length) return null;
  return <p className="mt-1.5 mb-0 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">{lines}</p>;
}

/** A deprecated table says so above everything else, and links to what replaces it. */
function DeprecatedNote({ t }: { t: TableDetail }) {
  const replacement = t.replaced_by;
  return (
    <div role="note" className="flex items-start gap-3 rounded-2xl border border-amber-300 bg-amber-50 px-5 py-4 text-sm text-amber-950">
      <span className="mt-0.5 text-amber-800"><Icon.warn size={20} /></span>
      <div className="min-w-0">
        <p className="m-0 font-semibold">This table is deprecated. Don't build new reports or pipelines on it.</p>
        {t.badge_note && <p className="m-0 mt-1">{t.badge_note}</p>}
        {replacement && <p className="m-0 mt-1">Use{" "}
          {t.replaced_by_id ? <Link to={`/catalog/${t.replaced_by_id}`} className="mono font-semibold break-all">{replacement}</Link>
            : <span className="mono font-semibold break-all">{replacement}</span>} instead.</p>}
      </div>
    </div>
  );
}

/** A column's description, editable in place by the people who can edit the table. */
function ColumnDescription({ t, c }: { t: TableDetail; c: TableColumn }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [saving, setSaving] = useState(false);
  const mine = c.description_from === "catos";
  const start = () => { setText(mine ? c.description ?? "" : ""); setOpen(true); };
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      // expected = what this page showed, so someone else's newer text is never silently replaced
      const updated = await put<TableDetail>(`/api/catalog/tables/${t.id}/columns/${encodeURIComponent(c.column_name)}`,
                                             { description: text.trim() || null, expected: mine ? c.description : null });
      qc.setQueryData(["table", t.id], updated);
      setOpen(false);
      toast(text.trim() ? `Saved the description of ${c.column_name}.` : `Cleared the description of ${c.column_name}.`);
    } catch (err) {
      toast(errorText(err), true);
      if (err instanceof ApiError && err.status === 409) qc.invalidateQueries({ queryKey: ["table", t.id] });   // their text shows; yours stays in the box
    }
    finally { setSaving(false); }
  };
  if (open) return (
    <form onSubmit={save} className="flex flex-col gap-1.5">
      <label className="sr-only" htmlFor={`col-${c.position}`}>Description of {c.column_name}</label>
      <textarea id={`col-${c.position}`} autoFocus className="input h-auto min-h-[64px] resize-y py-2 text-[13px]" maxLength={4000} value={text}
                placeholder={c.source_description ? `Source says: ${c.source_description}` : "What this column holds"}
                onChange={e => setText(e.target.value)} onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); setOpen(false); } }} />
      <span className="flex gap-1.5">
        <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>{saving ? "Saving…" : "Save"}</button>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>Cancel</button>
      </span>
    </form>
  );
  return (
    <span className="group flex items-start gap-1.5">
      <span className="min-w-0 flex-1">
        {c.description || <span className="text-slate-500"><span aria-hidden="true">—</span><span className="sr-only">No description</span></span>}
        {mine && <span className="mt-0.5 block text-[11px] text-muted" title={c.description_at ? new Date(c.description_at).toLocaleString() : undefined}>CatOS · {c.description_by?.split("@")[0]}</span>}
      </span>
      {t.can_curate && <button type="button" className="icon-btn h-7 w-7 shrink-0 text-slate-500 hover:text-brand" onClick={start}
                               aria-label={`Edit the description of ${c.column_name}`} title="Edit description"><Icon.edit size={14} /></button>}
    </span>
  );
}

/** Put text on the clipboard. Falls back to a hidden text box where the Clipboard API isn't allowed. */
async function copyText(text: string): Promise<boolean> {
  try { await navigator.clipboard.writeText(text); return true; }
  catch {
    const box = Object.assign(document.createElement("textarea"), { value: text });
    box.setAttribute("readonly", ""); box.style.position = "absolute"; box.style.left = "-9999px";
    document.body.append(box); box.select();
    const ok = document.execCommand("copy"); box.remove(); return ok;
  }
}

/** The quickest way from "found it" to "using it": copy the name, copy a first query, or open it in its platform. */
function UseCard({ t }: { t: TableDetail }) {
  const [copied, setCopied] = useState<"name" | "query" | null>(null);
  const [failed, setFailed] = useState(false);
  const use = t.use;
  if (!use || (!use.name && !use.query && !use.open_url)) return null;
  const copy = async (what: "name" | "query", text: string) => {
    const ok = await copyText(text);
    setFailed(!ok); setCopied(ok ? what : null);
    if (ok) window.setTimeout(() => setCopied(c => (c === what ? null : c)), 2000);
  };
  const CopyButton = ({ what, text, label }: { what: "name" | "query"; text: string; label: string }) => (
    <button type="button" className="btn btn-ghost btn-sm shrink-0 gap-1.5" onClick={() => copy(what, text)} aria-label={label}>
      {copied === what ? <><Icon.check size={13} />Copied</> : <><Icon.copy size={14} />Copy</>}</button>
  );
  return (
    <section className="card px-5 py-[18px]" aria-labelledby="use-title">
      <h2 id="use-title" className="m-0 mb-3 text-base font-semibold">Use this table</h2>
      {use.name && (
        <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 py-1 pr-1 pl-3">
          <code className="mono min-w-0 flex-1 py-1 text-[13px] break-words text-slate-900"><Wrap name={use.name} /></code>
          <CopyButton what="name" text={use.name} label={`Copy the name ${use.name}`} />
        </div>
      )}
      {use.query && (
        <div className="mt-3">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-muted">Example query{use.language ? ` · ${use.language}` : ""}</span>
            <CopyButton what="query" text={use.query} label={`Copy the example ${use.language ?? ""} query`} />
          </div>
          <pre className="mono m-0 overflow-x-auto rounded-lg bg-slate-900 px-3.5 py-3 text-[12.5px] leading-relaxed text-slate-100" tabIndex={0}
               aria-label={`Example ${use.language ?? ""} query`}>{use.query}</pre>
        </div>
      )}
      {use.open_url && (
        <a href={use.open_url} target="_blank" rel="noreferrer" className="btn btn-outline mt-3 w-full">
          <Icon.external size={15} />{use.open_label ?? "Open in the source"}<span className="sr-only"> (opens in a new tab)</span></a>
      )}
      <p className="sr-only" role="status">{copied ? `Copied the ${copied}.` : failed ? "Couldn't copy. Select the text and copy it yourself." : ""}</p>
      {failed && <p className="m-0 mt-2 text-[13px] font-medium text-red-800">Couldn't copy here. Select the text and copy it yourself.</p>}
    </section>
  );
}

/** The table's SLA, data promises and quality targets, from its data product's onboarding (hidden when none). */
function PromisesCard({ tableId }: { tableId: number }) {
  const q = useQuery({ queryKey: ["promises", tableId], queryFn: () => api<TablePromises>(`/api/catalog/tables/${tableId}/promises`) });
  const check = useSla().data?.[String(tableId)];
  const p = q.data;
  const targets = Object.entries(p?.targets ?? {}) as [Dimension, number][];
  if (!p || (!p.sla_frequency && !p.promises.length && !targets.length)) return null;
  return (
    <section className="card px-5 py-4" aria-labelledby="promises-h">
      <h2 id="promises-h" className="m-0 text-[15px] font-semibold">Promises</h2>
      {p.sla_frequency && <p className="m-0 mt-2 text-[13.5px]"><span className="font-semibold">SLA:</span> {REFRESH[p.sla_frequency]}
        {p.sla_ready_by ? `, ready by ${p.sla_ready_by}` : ""}{p.sla_note ? <span className="block text-xs text-muted">{p.sla_note}</span> : null}</p>}
      {check && check.state !== "none" && (
        <p className={`m-0 mt-1.5 flex items-start gap-1.5 text-[13px] ${check.state === "late" ? "text-red-800" : check.state === "on_time" ? "text-green-800" : "text-slate-600"}`}>
          <span className="mt-0.5 shrink-0"><Icon.clock size={13} /></span>{check.text}</p>)}
      {p.promises.length > 0 && <ul className="m-0 mt-2 flex list-disc flex-col gap-1 pl-5 text-[13.5px]">{p.promises.map(x => <li key={x}>{x}</li>)}</ul>}
      {targets.length > 0 && <ul className="m-0 mt-3 flex list-none flex-wrap gap-1.5 p-0" aria-label="Quality targets">
        {targets.map(([d, v]) => <li key={d} className="tag bg-slate-100 text-slate-700">{dimensionLabel(d)} ≥ {v}%</li>)}</ul>}
    </section>
  );
}

interface ActivityRow { entity_type: string | null; entity_id: string | null; created_by: string | null; other_table: string | null; events: number; last_seen: string | null }
interface TableActivity { supported: boolean; can_read: boolean; read_at: string | null; read_by: string | null; days: number; writes: ActivityRow[]; reads: ActivityRow[] }
const ENTITY: Record<string, string> = { NOTEBOOK: "Notebook", JOB: "Job", PIPELINE: "Pipeline", DLT_PIPELINE: "Pipeline", DBSQL_QUERY: "SQL query",
  DASHBOARD_V3: "Dashboard", DBSQL_DASHBOARD: "Dashboard", GENIE: "Genie space" };
const entity = (r: ActivityRow) => `${ENTITY[r.entity_type ?? ""] ?? (r.entity_type ? r.entity_type[0] + r.entity_type.slice(1).toLowerCase().replace(/_/g, " ") : "Unknown")}${r.entity_id ? ` ${r.entity_id}` : ""}`;

/** Transformation (what writes this table) and usage (what reads it), from Databricks' lineage system table.
 *  Read when someone asks (it runs a query on the SQL warehouse), then kept. */
export function UsagePanel({ t, side }: { t: TableDetail; side: "writes" | "reads" }) {
  const toast = useToast();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["activity", t.id], queryFn: () => api<TableActivity>(`/api/catalog/tables/${t.id}/activity`) });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const a = q.data;
  const read = async () => {
    setBusy(true); setError("");
    try {
      const fresh = await post<TableActivity>(`/api/catalog/tables/${t.id}/activity`);
      qc.setQueryData(["activity", t.id], fresh);
      qc.invalidateQueries({ queryKey: ["usage"] });
      toast("Read from Databricks.");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  const writes = side === "writes";
  const rows = a ? a[side] : [];
  const people = new Set(rows.map(r => r.created_by).filter(Boolean)).size;
  const total = rows.reduce((n, r) => n + r.events, 0);
  return (
    <section className="card px-6 py-5" aria-labelledby={`act-${side}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[640px]">
          <h2 id={`act-${side}`} className="m-0 text-base font-semibold">{writes ? "Transformation" : "Usage"}</h2>
          <p className="m-0 mt-1 text-[13.5px] text-slate-700">{writes
            ? "What writes this table: the notebooks, jobs, pipelines and queries that build it, and which tables they read."
            : "What reads this table: queries, dashboards, notebooks and jobs, who ran them, how often and when last."}
            {a ? ` Last ${a.days} days, from Databricks' lineage system table.` : ""}</p>
        </div>
        {a?.supported && a.can_read && (
          <button type="button" className="btn btn-outline" disabled={busy} onClick={read}>
            <Icon.history size={15} />{busy ? "Reading…" : a.read_at ? "Read again" : "Read from Databricks"}</button>)}
      </div>
      {error && <p role="alert" className="m-0 mt-3 rounded-lg bg-red-50 px-3 py-2 text-[13.5px] font-medium text-red-900">{error}</p>}
      {!a ? <p className="m-0 mt-4 text-[13.5px] text-muted">{q.error ? q.error.message : "Loading…"}</p>
        : !a.supported ? <p className="m-0 mt-4 text-[13.5px] text-muted">This comes from Databricks' lineage system table, so it's shown for Databricks (Unity Catalog) tables.
            {upstreamHint(t)}</p>
        : !a.read_at ? <p className="m-0 mt-4 rounded-xl bg-slate-50 px-4 py-3 text-[13.5px] text-slate-700">Not read yet. {a.can_read
            ? "Reading it runs one query on the SQL warehouse; after that it's kept here until someone reads it again."
            : "This table's owners, its data products' owners and stewards, or an admin can read it from Databricks."}</p>
        : <>
          <p className="m-0 mt-3 text-[12.5px] text-muted">Read {ago(a.read_at)}{a.read_by ? ` by ${a.read_by}` : ""} · {pl(rows.length, writes ? "writer" : "reader")} · {people} {people === 1 ? "person" : "people"} · {total.toLocaleString()} {total === 1 ? "event" : "events"}</p>
          {rows.length ? (
            <div className="mt-3 overflow-x-auto" tabIndex={0} role="region" aria-label={writes ? "What writes this table" : "What reads this table"}>
              <table className="tbl min-w-[620px]">
                <caption className="sr-only">{writes ? "What writes this table" : "What reads this table"}</caption>
                <thead><tr><th>{writes ? "Written by" : "Read by"}</th><th>Person</th>{writes && <th>Reads from</th>}<th className="text-right">Times</th><th>Last</th></tr></thead>
                <tbody>{rows.map((r, i) => (
                  <tr key={i}>
                    <td className="font-semibold">{entity(r)}</td>
                    <td className="text-slate-700">{r.created_by || <span className="text-muted">Unknown</span>}</td>
                    {writes && <td className="mono text-xs">{r.other_table || <span className="font-sans text-muted">Nothing (loaded from outside)</span>}</td>}
                    <td className="text-right tabular-nums">{r.events.toLocaleString()}</td>
                    <td className="whitespace-nowrap text-muted">{r.last_seen ? ago(r.last_seen) : "–"}</td>
                  </tr>))}</tbody>
              </table>
            </div>
          ) : <p className="m-0 mt-3 text-[13.5px] text-muted">{writes ? "Nothing wrote to this table" : "Nothing read this table"} in the last {a.days} days.</p>}
        </>}
    </section>
  );
}
const upstreamHint = (t: TableDetail) => t.lineage.length ? " Its lineage tab shows the tables it comes from." : "";
