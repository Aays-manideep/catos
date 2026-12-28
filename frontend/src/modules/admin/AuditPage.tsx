import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { ago } from "../../lib/format";
import type { AuditEntry, AuditPage as Page } from "../../lib/types";
import { Empty, PageHeader } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

const PAGE = 100;
const EXPORT_PAGE = 500;

/** Plain words for each action, so the log reads like a sentence. */
const ACTIONS: Record<string, string> = {
  "table.describe": "Changed the description", "table.badge": "Changed the badge", "table.tags": "Changed the tags",
  "table.owners": "Changed the table owners", "column.describe": "Changed a column description",
  "user.create": "Added a person", "user.update": "Changed a person", "user.delete": "Removed a person",
  "access.approve": "Approved access", "access.decline": "Declined access",
  "source.create": "Added a source", "source.update": "Changed a source", "source.delete": "Deleted a source",
  "schedule.create": "Added a schema to scan", "schedule.update": "Changed a scan schedule", "schedule.delete": "Removed a schema",
  "scan.start": "Started a scan", "scan.verify": "Approved a scan", "scan.reject": "Rejected a scan",
  "product.create": "Created a data product", "product.update": "Changed a data product", "product.delete": "Deleted a data product",
  "domain.create": "Created a domain", "domain.update": "Changed a domain", "domain.delete": "Deleted a domain",
  "dq.suggest": "Asked DQX for checks", "dq.run": "Ran quality checks", "dq.schedule": "Changed the check schedule",
  "dq.rule.add": "Added a check", "dq.rule.update": "Changed a check", "dq.rule.delete": "Deleted a check", "dq.rule.accept_all": "Turned on suggested checks",
  "dq.details": "Updated size and freshness",
};
const GROUPS: [string, string][] = [
  ["", "Everything"], ["table", "Table descriptions, badges, tags"], ["column", "Column descriptions"],
  ["user", "People and roles"], ["access", "Access requests"], ["source", "Sources"], ["schedule", "Scan schedules"],
  ["scan", "Scans"], ["product", "Data products"], ["domain", "Domains"], ["dq", "Data quality"],
];
const label = (action: string) => ACTIONS[action] ?? action;

/** The details as short "key: value" text. */
function detailText(d: AuditEntry["details"]): string {
  if (!d) return "";
  const show = (v: unknown): string =>
    v === null || v === undefined ? "none" : Array.isArray(v) ? (v.length ? v.map(show).join(", ") : "none")
      : typeof v === "object" ? Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k} ${show(x)}`).join(", ")
      : String(v);
  return Object.entries(d).filter(([, v]) => v !== null && v !== undefined && !(Array.isArray(v) && !v.length))
    .map(([k, v]) => `${k.replace(/_/g, " ")}: ${show(v)}`).join(" · ");
}

function csvCell(v: string): string {
  const safe = /^[=+\-@\t\r]/.test(v) ? `'${v}` : v;           // Excel must not run a cell as a formula
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

export function AuditPage() {
  const toast = useToast();
  const [actor, setActor] = useState("");
  const [action, setAction] = useState("");
  const [since, setSince] = useState("");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [exporting, setExporting] = useState(false);
  const [pageNo, setPageNo] = useState(0);
  useEffect(() => { const t = window.setTimeout(() => setSearch(typed.trim()), 300); return () => window.clearTimeout(t); }, [typed]);
  useEffect(() => setPageNo(0), [actor, action, since, search]);

  const params = (limit: number, offset: number) => {
    const p = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    if (actor) p.set("actor", actor);
    if (action) p.set("action", action);
    if (since) p.set("since", new Date(since + "T00:00:00").toISOString());
    if (search) p.set("search", search);
    return p;
  };
  const q = useQuery({
    queryKey: ["audit", actor, action, since, search, pageNo],
    queryFn: () => api<Page>(`/api/admin/audit?${params(PAGE, pageNo * PAGE)}`),
    placeholderData: previous => previous,
  });
  const items = q.data?.items ?? [];
  const total = q.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const [actors, setActors] = useState<string[]>([]);
  useEffect(() => { if (q.data?.actors && !actor && !action && !since && !search) setActors(q.data.actors); }, [q.data, actor, action, since, search]);

  const exportCsv = async () => {
    setExporting(true);
    try {
      const rows: AuditEntry[] = [];
      for (let offset = 0; offset < 50000; offset += EXPORT_PAGE) {
        const page = await api<Page>(`/api/admin/audit?${params(EXPORT_PAGE, offset)}`);
        rows.push(...page.items);
        if (rows.length >= page.total || !page.items.length) break;
      }
      const head = ["When (UTC)", "Who", "Action", "What it means", "Type", "Id", "Name", "Details"];
      const lines = [head, ...rows.map(r => [r.at, r.actor, r.action, label(r.action), r.target_type, r.target_id ?? "",
                                             r.target_name ?? "", r.details ? JSON.stringify(r.details) : ""])]
        .map(r => r.map(csvCell).join(","));
      const url = URL.createObjectURL(new Blob(["﻿" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" }));
      const a = Object.assign(document.createElement("a"), { href: url, download: `catos-audit-${new Date().toISOString().slice(0, 10)}.csv` });
      document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
      toast(`Exported ${rows.length.toLocaleString()} entries.`);
    } catch (err) { toast(errorText(err), true); }
    finally { setExporting(false); }
  };

  return (
    <>
      <PageHeader title="Audit log" hint="Every change people make in CatOS: who, what and when. Entries can't be edited or deleted.">
        <button type="button" className="btn btn-outline" onClick={exportCsv} disabled={exporting || !items.length}>
          <Icon.download size={16} />{exporting ? "Exporting…" : "Export CSV"}</button>
      </PageHeader>

      <section className="card flex flex-wrap items-end gap-4 px-5 py-4" aria-label="Filters">
        <label className="flex min-w-[200px] flex-1 flex-col gap-1.5"><span className="label">Search</span>
          <input className="input" type="search" placeholder="Table, person or value" value={typed} onChange={e => setTyped(e.target.value)} /></label>
        <label className="flex min-w-[200px] flex-col gap-1.5"><span className="label">Who</span>
          <select className="input" value={actor} onChange={e => setActor(e.target.value)}>
            <option value="">Anyone</option>{actors.map(a => <option key={a} value={a}>{a}</option>)}</select></label>
        <label className="flex min-w-[220px] flex-col gap-1.5"><span className="label">What</span>
          <select className="input" value={action} onChange={e => setAction(e.target.value)}>
            {GROUPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="flex flex-col gap-1.5"><span className="label">From</span>
          <input className="input" type="date" value={since} max={new Date().toISOString().slice(0, 10)} onChange={e => setSince(e.target.value)} /></label>
        {(actor || action || since || typed) && <button type="button" className="btn btn-ghost" onClick={() => { setActor(""); setAction(""); setSince(""); setTyped(""); }}>Clear filters</button>}
      </section>

      <section className="card overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3.5 text-[13px] text-muted">
          <span role="status">{q.isLoading ? "Loading…" : `${total.toLocaleString()} ${total === 1 ? "entry" : "entries"}${pages > 1 ? ` · page ${pageNo + 1} of ${pages}` : ""}`}</span>
        </div>
        {q.error ? <Empty title="Couldn't load the audit log">{q.error.message}</Empty>
          : !items.length && !q.isLoading ? <Empty title="Nothing here yet">{actor || action || since || search ? "No changes match these filters." : "Changes appear here as people use CatOS."}</Empty> : (
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Audit log entries">
            <table className="tbl min-w-[860px]"><caption className="sr-only">Audit log, newest first</caption>
              <thead><tr><th>When</th><th>Who</th><th>What</th><th>On</th><th>Details</th></tr></thead>
              <tbody>{items.map(e => (
                <tr key={e.id}>
                  <td className="whitespace-nowrap text-muted"><time dateTime={e.at} title={new Date(e.at).toLocaleString()}>{ago(e.at)}</time></td>
                  <td className="whitespace-nowrap">{e.actor}</td>
                  <td className="whitespace-nowrap font-medium">{label(e.action)}</td>
                  <td className="mono max-w-[260px] text-xs break-words"><Breakable text={e.target_name ?? `${e.target_type} ${e.target_id ?? ""}`} /></td>
                  <td className="max-w-[360px] text-[13px] leading-snug text-slate-700"><span className="clamp-2" title={detailText(e.details)}>{detailText(e.details) || <span className="text-muted">—</span>}</span></td>
                </tr>))}
              </tbody>
            </table>
          </div>
        )}
        {pages > 1 && (
          <nav aria-label="Audit log pages" className="flex items-center justify-between border-t border-slate-100 px-5 py-3">
            <button type="button" className="btn btn-ghost" onClick={() => setPageNo(n => n - 1)} disabled={pageNo === 0}>Newer</button>
            <button type="button" className="btn btn-ghost" onClick={() => setPageNo(n => n + 1)} disabled={pageNo + 1 >= pages}>Older</button>
          </nav>)}
      </section>
    </>
  );
}

/** A long name that may wrap after "." or "_", never in the middle of a word. */
function Breakable({ text }: { text: string }) {
  return <>{text.split(/(?<=[._])/).map((part, i) => <span key={i}>{i > 0 && <wbr />}{part}</span>)}</>;
}
