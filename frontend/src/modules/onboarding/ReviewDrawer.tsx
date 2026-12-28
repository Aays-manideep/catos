import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, post } from "../../lib/api";
import { ago, pl, scopeOf } from "../../lib/format";
import { useInvalidate } from "../../lib/queries";
import type { ScanChanges } from "../../lib/types";
import { Drawer } from "../../ui/Drawer";
import { errorText, useToast } from "../../ui/Toast";

/** An empty or shrinking scan usually means lost access, not deleted tables: warn before verifying. */
function riskOf(d: ScanChanges): string {
  const inCatalog = d.removed_tables.length + d.changed_tables.length + d.unchanged_tables;
  const found = d.scan.tables_found;
  if (found === 0 && inCatalog > 0)
    return `This scan found no tables, but the catalog has ${pl(inCatalog, "table")} for this schema. Verifying removes all of them. Check that the source's account can still read this schema first.`;
  if (found === 0) return "This scan found no tables. If the schema should have tables, check the source's access before verifying.";
  if (inCatalog > 0 && d.removed_tables.length > inCatalog / 2)
    return `This scan no longer finds ${d.removed_tables.length} of the ${pl(inCatalog, "table")} in the catalog. Verifying removes them. Check the source's access first.`;
  return "";
}

export function ReviewDrawer({ scanId, onClose }: { scanId: number | null; onClose: () => void }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const q = useQuery({ queryKey: ["changes", scanId], queryFn: () => api<ScanChanges>(`/api/scans/${scanId}/changes`), enabled: !!scanId });
  const [armed, setArmed] = useState(false);                              // risky scans need a second, deliberate click
  const [busy, setBusy] = useState<"verify" | "reject" | null>(null);     // one click is enough
  useEffect(() => { setArmed(false); setBusy(null); }, [scanId]);
  useEffect(() => { if (q.error) { toast(q.error.message, true); onClose(); } }, [q.error]);
  const d = q.data, r = d?.scan, risk = d ? riskOf(d) : "";
  const canDecide = r?.review_status === "pending" && r.can_review;

  const decide = async (action: "verify" | "reject") => {
    if (busy) return;
    if (action === "verify" && risk && !armed) { setArmed(true); return; }
    setBusy(action);
    try {
      await post(`/api/scans/${scanId}/${action}`);
      onClose();
      toast(action === "verify" ? "Scan verified. The catalog now shows these results." : "Scan rejected. The catalog is unchanged.");
    } catch (e) { toast(errorText(e), true); }
    finally { setBusy(null); }
    invalidate();
  };
  const Count = ({ n, label, cls }: { n: number; label: string; cls: string }) =>
    <div className={`flex-1 rounded-xl border px-3 py-2.5 ${n ? cls : "border-slate-200 text-muted"}`}><div className="font-display text-xl font-semibold">{n.toLocaleString()}</div><div className="text-xs">{label}</div></div>;
  const List = ({ title, items, sign, cls }: { title: string; items: string[]; sign: string; cls: string }) => items.length ? (
    <div><h4 className="m-0 mb-1.5 text-[13px] font-semibold">{title} ({items.length})</h4>
      <ul className="m-0 flex list-none flex-col gap-1 p-0">{items.map(t => <li key={t} className={`mono rounded-md px-2 py-1 text-xs ${cls}`}>{sign} {t}</li>)}</ul></div>
  ) : null;

  return (
    <Drawer open={!!scanId && !!d} onClose={onClose} width={640} title={r ? `Review ${scopeOf(r)}` : ""}
            sub={r ? `${r.source_name} · scanned ${ago(r.started_at)} · ${pl(r.tables_found, "table")}, ${pl(r.columns_found, "column")}` : undefined}
            foot={canDecide ? <>
              <button type="button" className="btn btn-danger btn-lg" disabled={!!busy} onClick={() => decide("reject")}>{busy === "reject" ? "Rejecting…" : "Reject scan"}</button>
              <div className="flex-1" />
              <button type="button" className={`btn btn-lg ${armed ? "bg-amber-600 text-white hover:bg-amber-700" : "btn-primary"}`} disabled={!!busy} onClick={() => decide("verify")}>
                {busy === "verify" ? "Verifying…" : armed ? "Verify anyway and replace the catalog" : "Verify and update catalog"}</button>
            </> : undefined}>
      {d && r && <>
        <div className="flex gap-2">
          <Count n={d.added_tables.length} label="new" cls="border-green-200 bg-green-50 text-green-800" />
          <Count n={d.removed_tables.length} label="removed" cls="border-red-200 bg-red-50 text-red-800" />
          <Count n={d.changed_tables.length} label="changed" cls="border-amber-200 bg-amber-50 text-amber-800" />
          <Count n={d.unchanged_tables} label="unchanged" cls="border-slate-200 text-slate-700" />
        </div>
        {risk && r.review_status === "pending" && <div className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-[13px] leading-relaxed text-amber-900">{risk}</div>}
        {r.notes && <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-[13px] text-slate-700">{r.notes}</div>}
        {r.review_status === "pending" && !r.can_review &&
          <p className="hint m-0">Waiting for an admin, a data engineer, or a data steward of a data product that includes this schema.</p>}
        {d.is_first_scan ? <p className="hint m-0">First scan of this schema. Verifying adds all {pl(d.added_tables.length, "table")} to the catalog.</p>
          : !d.change_count && <p className="hint m-0">Nothing changed since the last verified scan.</p>}
        <List title="New tables" items={d.added_tables} sign="+" cls="bg-green-50 text-green-900" />
        <List title="Tables no longer found" items={d.removed_tables} sign="−" cls="bg-red-50 text-red-900" />
        {d.changed_tables.length > 0 && (
          <div><h4 className="m-0 mb-1.5 text-[13px] font-semibold">Tables with column changes ({d.changed_tables.length})</h4>
            <div className="flex flex-col gap-2">{d.changed_tables.map(t => (
              <div key={t.table} className="rounded-lg border border-slate-200 px-3 py-2 text-xs">
                <div className="mono font-semibold">{t.table}</div>
                {t.added_columns.map(c => <div key={`+${c}`} className="mono text-green-800">+ {c}</div>)}
                {t.removed_columns.map(c => <div key={`-${c}`} className="mono text-red-800">− {c}</div>)}
                {t.type_changes.map(c => <div key={`~${c.column}`} className="mono text-amber-800">{c.column}: {c.from} → {c.to}</div>)}
              </div>))}</div>
          </div>
        )}
      </>}
    </Drawer>
  );
}
