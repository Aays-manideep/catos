import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useSession } from "../../app/session";
import { post } from "../../lib/api";
import { ago, pl } from "../../lib/format";
import { useAccessRequests, useCatalog, useDqAlerts, useInvalidate, useProducts, useScans, useSla } from "../../lib/queries";
import type { AccessRequest } from "../../lib/types";
import { Empty, PageHeader } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";
import { TableCard } from "./TableCard";

const STATUS: Record<AccessRequest["status"], [string, string]> = {
  pending: ["Waiting", "bg-amber-100 text-amber-900"], approved: ["Approved", "bg-green-100 text-green-800"],
  declined: ["Declined", "bg-red-100 text-red-800"], withdrawn: ["Withdrawn", "bg-slate-100 text-slate-700"],
};

/**
 * MyCat: one person's corner of CatOS. What's waiting for them (access decisions, scans to review),
 * what they asked for, and the tables they own or steward. Sections with nothing in them are left out,
 * except "Your access requests", which explains how to ask.
 */
export function MyCatPage() {
  const { me, moduleOn } = useSession();
  const access = useAccessRequests().data;
  const scans = useScans(moduleOn("onboarding")).data ?? [];
  const tables = useCatalog("").data ?? [];
  const email = (me?.email ?? "").toLowerCase();

  const decide = (access?.to_decide ?? []).filter(r => r.status === "pending");
  const decided = (access?.to_decide ?? []).filter(r => r.status !== "pending").slice(0, 5);
  const review = scans.filter(s => s.review_status === "pending" && s.can_review);
  const mineTables = useMemo(() => tables.filter(t => [...t.owners, ...t.stewards].some(p => (p.email ?? "").toLowerCase() === email)), [tables, email]);
  const dqOn = moduleOn("dq");
  const alerts = useDqAlerts(dqOn).data ?? [];
  const products = useProducts().data ?? [];
  const toReview = products.filter(p => p.status === "published" && p.can_certify && !p.own_review);
  const sentBack = products.filter(p => p.status === "draft" && p.review_note && p.reviewed_by && p.can_manage);
  const sla = useSla().data ?? {};
  const byId = useMemo(() => new Map(tables.map(t => [String(t.id), t])), [tables]);
  const late = Object.entries(sla).filter(([, s]) => s.state === "late" && s.mine).map(([id, s]) => ({ id, s, t: byId.get(id) })).filter(x => x.t);
  const waiting = decide.length + review.length + alerts.length + toReview.length + sentBack.length + late.length;

  return (
    <>
      <PageHeader title="MyCat" hint={waiting ? `${pl(waiting, "thing")} waiting for you.` : "Nothing waiting for you right now."} />

      {toReview.length > 0 && (
        <Section id="certify-h" title="Data products to review" count={toReview.length}
                 hint="Their owners published them. Check the tables, profiling and rules, then certify or send them back with a note.">
          <ul className="card m-0 list-none p-0">
            {toReview.map(p => (
              <li key={p.id} className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3.5 text-sm last:border-b-0">
                <span className="text-amber-700"><Icon.seal size={18} /></span>
                <span className="min-w-0 flex-1"><span className="block font-semibold">{p.name}</span>
                  <span className="block text-xs text-muted">Published{p.published_by ? ` by ${p.published_by}` : ""} {ago(p.published_at)}</span></span>
                <Link to={`/onboard/${p.id}?step=publish`} className="hit font-semibold">Review</Link>
              </li>))}
          </ul>
        </Section>
      )}

      {sentBack.length > 0 && (
        <Section id="sentback-h" title="Sent back to you" count={sentBack.length}
                 hint="A data steward asked for changes before certifying. Fix them, then publish again.">
          <ul className="card m-0 list-none p-0">
            {sentBack.map(p => (
              <li key={p.id} className="flex flex-wrap items-start gap-3 border-b border-slate-100 px-5 py-3.5 text-sm last:border-b-0">
                <span className="mt-0.5 text-amber-700"><Icon.warn size={17} /></span>
                <span className="min-w-0 flex-1"><span className="block font-semibold">{p.name}</span>
                  <span className="block text-[13px] whitespace-pre-line text-slate-700">{p.review_note}</span>
                  <span className="block text-xs text-muted">{p.reviewed_by} · {ago(p.reviewed_at)}</span></span>
                <Link to={`/onboard/${p.id}?step=publish`} className="hit font-semibold">Open</Link>
              </li>))}
          </ul>
        </Section>
      )}

      {late.length > 0 && (
        <Section id="late-h" title="Late against their SLA" count={late.length}
                 hint="Tables you look after whose data hadn't changed by the time their SLA needs, when CatOS last looked.">
          <ul className="card m-0 list-none p-0">
            {late.map(({ id, s, t }) => (
              <li key={id} className="flex flex-wrap items-start gap-3 border-b border-slate-100 px-5 py-3.5 text-sm last:border-b-0">
                <span className="mt-0.5 text-red-700"><Icon.clock size={17} /></span>
                <span className="min-w-0 flex-1"><span className="block font-semibold break-all">{t!.table_name}</span>
                  <span className="block text-[13px] text-slate-700">{s.text}</span>
                  <span className="mono block truncate text-xs text-muted" title={t!.full_name}>{t!.full_name}</span></span>
                <Link to={`/catalog/${id}`} className="hit font-semibold">Open table</Link>
              </li>))}
          </ul>
        </Section>
      )}

      {alerts.length > 0 && (
        <Section id="alerts-h" title="Data quality alerts" count={alerts.length}
                 hint="On tables whose checks you manage. Each one clears by itself once a newer run succeeds or the score recovers.">
          <ul className="card m-0 list-none p-0">
            {alerts.map(a => (
              <li key={`${a.kind}-${a.table_id}`} className="flex flex-wrap items-start gap-3 border-b border-slate-100 px-5 py-3.5 text-sm last:border-b-0">
                <span aria-hidden="true" className={`mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full ${a.kind === "score_drop" ? "bg-amber-50 text-amber-800" : "bg-red-50 text-red-800"}`}>
                  {a.kind === "score_drop" ? <Icon.pulse size={15} /> : <Icon.close size={14} />}</span>
                <span className="min-w-0 flex-1">
                  <span className="block font-semibold break-all">{a.table_name}</span>
                  <span className="block text-[13px] text-slate-700">{a.message}</span>
                  <span className="mono block truncate text-xs text-muted" title={a.full_name}>{a.full_name} · {ago(a.at)}</span>
                </span>
                <Link to={`/catalog/${a.table_id}?tab=quality`} className="hit font-semibold">Open checks</Link>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {decide.length > 0 && (
        <Section id="decide-h" title="Waiting for your decision" count={decide.length}>
          <ul className="m-0 flex list-none flex-col gap-3 p-0">{decide.map(r => <DecideCard key={r.id} r={r} />)}</ul>
        </Section>
      )}

      {review.length > 0 && (
        <Section id="review-h" title="Scans to review" count={review.length}>
          <ul className="card m-0 list-none p-0">
            {review.map(s => (
              <li key={s.id} className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3.5 text-sm last:border-b-0">
                <span className="text-brand"><Icon.scans size={18} /></span>
                <span className="mono min-w-0 flex-1 truncate font-medium">{s.container}.{s.schema_name}</span>
                <span className="text-xs text-muted">{s.source_name} · scanned {ago(s.started_at)}</span>
                <Link to={`/admin/connectors?scan=${s.id}`} className="hit font-semibold">Review</Link>
              </li>
            ))}
          </ul>
        </Section>
      )}

      <Section id="asked-h" title="Your access requests" count={access?.mine.length ?? 0}>
        {access && !access.mine.length ? (
          <div className="card"><Empty title="You haven't asked for access yet">
            Open a table or a data product and choose <b>Request access</b>. Its owner decides, and the answer shows up here.
          </Empty></div>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-3 p-0">{(access?.mine ?? []).map(r => <MineCard key={r.id} r={r} />)}</ul>
        )}
      </Section>

      {mineTables.length > 0 && (
        <Section id="tables-h" title="Tables you look after" count={mineTables.length}
                 hint="Tables in data products where you're the owner or a steward.">
          <ul className="grid grid-table-cards m-0 list-none gap-4 p-0">{mineTables.slice(0, 6).map(t => <TableCard key={t.id} t={t} dqOn={dqOn} />)}</ul>
          {mineTables.length > 6 && <p className="hint m-0 text-sm">and {pl(mineTables.length - 6, "more table")}. <Link to="/catalog" className="hit">See them all in Data discovery</Link></p>}
        </Section>
      )}

      {decided.length > 0 && (
        <Section id="decided-h" title="Recently decided" count={decided.length}>
          <ul className="card m-0 list-none p-0">
            {decided.map(r => (
              <li key={r.id} className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3 text-[13px] last:border-b-0">
                <span className={`tag ${STATUS[r.status][1]}`}>{STATUS[r.status][0]}</span>
                <span className="min-w-0 flex-1 truncate"><b>{r.requester}</b> · {r.access} · <span className="mono">{r.target_name}</span></span>
                <span className="text-xs text-muted">{r.decided_by ? `by ${r.decided_by} ` : ""}{r.decided_at ? ago(r.decided_at) : ""}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
    </>
  );
}

function Section({ id, title, count, hint, children }: { id: string; title: string; count: number; hint?: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3">
      <div><h2 id={id} className="m-0 text-[17px] font-semibold">{title} <span className="font-normal text-muted">· {count}</span></h2>
        {hint && <p className="hint mt-1 mb-0 text-[13px]">{hint}</p>}</div>
      {children}
    </section>
  );
}

const Target = ({ r }: { r: AccessRequest }) => (
  <span className="inline-flex min-w-0 items-center gap-1.5">
    <span className="text-muted">{r.target_type === "table" ? <Icon.table size={15} /> : <Icon.product size={15} />}</span>
    {r.table_id ? <Link to={`/catalog/${r.table_id}`} className="hit mono truncate">{r.target_name}</Link>
      : r.target_type === "product" ? <Link to="/products" className="hit truncate">{r.target_name}</Link>
      : <span className="mono truncate">{r.target_name}</span>}
  </span>
);

/** A request waiting for this person: approve or decline, with an optional note back to the asker. */
function DecideCard({ r }: { r: AccessRequest }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const decide = async (approve: boolean) => {
    setBusy(true);
    try { await post(`/api/access-requests/${r.id}/decide`, { approve, note }); toast(`${approve ? "Approved" : "Declined"} ${r.requester}'s request.`); }
    catch (e) { toast(errorText(e), true); }
    finally { setBusy(false); invalidate(); }
  };
  return (
    <li className="card flex flex-col gap-3 p-5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <b>{r.requester}</b><span className="text-muted">asks for</span>
        <span className={`tag ${r.access === "write" ? "bg-amber-100 text-amber-900" : "bg-sky-100 text-sky-800"}`}>{r.access}</span>
        <span className="text-muted">access to</span><Target r={r} />
        <span className="ml-auto text-xs text-muted">{ago(r.created_at)}</span>
      </div>
      <blockquote className="m-0 border-l-[3px] border-brand-soft pl-3 text-[13px] leading-relaxed text-slate-700">{r.reason}</blockquote>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex min-w-[220px] flex-1 flex-col gap-1"><span className="text-xs text-muted">Note to {r.requester} (optional)</span>
          <input className="input h-10" value={note} onChange={e => setNote(e.target.value)} placeholder="e.g. OK until the end of the quarter" /></label>
        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => decide(false)}>Decline</button>
        <button type="button" className="btn btn-primary" disabled={busy} onClick={() => decide(true)}><Icon.check size={16} />Approve</button>
      </div>
    </li>
  );
}

/** Something this person asked for: its status, the owner's note, and once approved the GRANT to hand on. */
function MineCard({ r }: { r: AccessRequest }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const withdraw = async () => {
    try { await post(`/api/access-requests/${r.id}/withdraw`, {}); toast("Request withdrawn."); } catch (e) { toast(errorText(e), true); }
    invalidate();
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(r.grant ?? ""); toast("Copied the statement."); } catch { toast("Couldn't copy. Select the text instead.", true); }
  };
  return (
    <li className="card flex flex-col gap-2.5 p-5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        <span className={`tag ${STATUS[r.status][1]}`}>{STATUS[r.status][0]}</span>
        <span className="font-medium">{r.access === "write" ? "Write" : "Read"} access to</span><Target r={r} />
        <span className="ml-auto text-xs text-muted">asked {ago(r.created_at)}</span>
      </div>
      <p className="m-0 text-[13px] text-slate-700">{r.reason}</p>
      {r.decided_by && <p className="m-0 text-[13px] text-muted">{STATUS[r.status][0]} by {r.decided_by}{r.decision_note ? `: "${r.decision_note}"` : "."}</p>}
      {r.grant && (
        <div className="flex flex-col gap-1.5">
          <span className="text-xs text-muted">Send this to whoever manages the platform. CatOS records the approval but doesn't change permissions itself.</span>
          <div className="flex items-start gap-2">
            <pre className="mono m-0 min-w-0 flex-1 overflow-x-auto rounded-lg bg-[#1B222D] px-3.5 py-2.5 text-xs leading-relaxed text-[#E8EDF3]">{r.grant}</pre>
            <button type="button" className="btn btn-secondary btn-sm" onClick={copy}>Copy</button>
          </div>
        </div>
      )}
      {r.status === "pending" && <div><button type="button" className="btn btn-ghost btn-sm" onClick={withdraw}>Withdraw request</button></div>}
    </li>
  );
}
