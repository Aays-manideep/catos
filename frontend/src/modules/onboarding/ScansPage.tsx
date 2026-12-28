import { useState } from "react";
import { useSearchParams } from "react-router";
import { ago, pl, scopeOf } from "../../lib/format";
import { useScans } from "../../lib/queries";
import { lc, useSort } from "../../lib/sort";
import type { Scan } from "../../lib/types";
import { Empty, ReviewPill, RunStatusPill, SortTh } from "../../ui/bits";
import { Drawer } from "../../ui/Drawer";
import { ReviewDrawer } from "./ReviewDrawer";

/** Lower = needs attention sooner: yours to review, failed, running, someone else's to review, done. */
const rank = (r: Scan) => (r.review_status === "pending" && r.can_review) ? 0 : r.status === "failed" ? 1
  : r.status === "running" ? 2 : r.review_status === "pending" ? 3 : 4;

/** Every scan run and its review. A section of the Connectors tab (the CatOS design keeps scans with their
 *  sources); ?scan=<id> opens one for review, ?failed=<id> shows why one failed. */
export function ScansSection() {
  const scans = useScans().data ?? [];
  // The open scan lives in the URL (?scan=12), so the bell and other pages can link straight to it.
  const [params, setParams] = useSearchParams();
  const openId = Number(params.get("scan")) || null;
  const failed = scans.find(r => r.id === (Number(params.get("failed")) || -1));
  const close = () => setParams({}, { replace: true });
  const [filter, setFilter] = useState<"all" | "mine" | "failed">("all");
  const sort = useSort<Scan>({
    attention: r => [rank(r), -r.id], schema: r => lc(scopeOf(r)), started: r => r.id, found: r => r.tables_found,
    changes: r => r.changes_found, result: r => lc(r.status), review: r => lc(r.review_status),
  });
  const mine = scans.filter(r => r.review_status === "pending" && r.can_review);
  const shown = filter === "mine" ? mine : filter === "failed" ? scans.filter(r => r.status === "failed") : scans;

  return (
    <section aria-labelledby="scans-h" className="flex flex-col gap-4">
      <div>
        <h2 id="scans-h" className="m-0 text-[17px] font-semibold">Scans</h2>
        <p className="hint mt-1 mb-0 text-sm">Each scan waits for review. Verifying replaces that schema in the catalog; rejecting throws the scan away.</p>
      </div>
      <div role="group" aria-label="Show scans" className="flex flex-wrap gap-1.5">
        <button type="button" className="chip-filter" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>All · {scans.length}</button>
        <button type="button" className="chip-filter" aria-pressed={filter === "mine"} onClick={() => setFilter("mine")}>For you to review · {mine.length}</button>
        <button type="button" className="chip-filter" aria-pressed={filter === "failed"} onClick={() => setFilter("failed")}>Failed · {scans.filter(r => r.status === "failed").length}</button>
        <div className="flex-1" />
        <button type="button" className="chip-filter" aria-pressed={sort.key === "attention"} onClick={sort.problemsFirst} title="Your reviews and failures at the top">Problems first</button>
      </div>
      <section className="card overflow-hidden">
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={"Scan runs"}><table className="tbl min-w-[820px]"><caption className="sr-only">{"Scan runs"}</caption>
            <thead><tr>
              <SortTh col="schema" label="Schema" sort={sort} /><SortTh col="started" label="Started" sort={sort} />
              <SortTh col="found" label="Found" sort={sort} /><SortTh col="changes" label="Changes" sort={sort} />
              <SortTh col="result" label="Result" sort={sort} /><SortTh col="review" label="Review" sort={sort} /><th><span className="sr-only">Actions</span></th>
            </tr></thead>
            <tbody>
              {!shown.length && <tr><td colSpan={7}><Empty title={filter === "mine" ? "Nothing for you to review" : filter === "failed" ? "No failed scans" : "No scans yet"}>
                {filter === "all" && "Scans start on their schedule, or with Scan now on a source."}</Empty></td></tr>}
              {sort.sort(shown).map(r => {
                const yours = r.review_status === "pending" && r.can_review;
                return (
                  <tr key={r.id} className={yours ? "bg-amber-50/60" : ""}>
                    <td><div className="mono font-semibold">{scopeOf(r)}</div><div className="mt-0.5 text-xs text-muted">{r.source_name} · {r.trigger_type === "schedule" ? "scheduled" : "started manually"}</div></td>
                    <td className="text-muted">{ago(r.started_at)}</td>
                    <td>{r.status === "success" ? <>{pl(r.tables_found, "table")}<div className="text-xs text-muted">{pl(r.columns_found, "column")}{r.lineage_found ? ` · ${pl(r.lineage_found, "lineage link")}` : ""}</div></> : "—"}</td>
                    <td>{r.status === "success" ? (r.changes_found ? <b>{r.changes_found}</b> : "None") : "—"}</td>
                    <td><RunStatusPill status={r.status} /></td>
                    <td><ReviewPill status={r.review_status} /></td>
                    <td className="text-right">
                      {r.status === "failed" && <button type="button" className="btn btn-secondary btn-sm" onClick={() => setParams({ failed: String(r.id) })}>Why it failed</button>}
                      {r.status === "success" && <button type="button" className={`btn btn-sm ${yours ? "btn-primary" : "btn-secondary"}`} onClick={() => setParams({ scan: String(r.id) })}>{yours ? "Review" : "Details"}</button>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <ReviewDrawer scanId={openId} onClose={close} />
      <Drawer open={!!failed} onClose={close} title={failed ? `Scan of ${scopeOf(failed)} failed` : ""} sub={failed ? `${failed.source_name} · ${ago(failed.started_at)}` : undefined}>
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13px] whitespace-pre-wrap text-red-900">{failed?.error || "No error message was recorded."}</div>
        <p className="hint m-0">Check the source with Test connection (Connectors, then the … menu), then run the scan again.</p>
      </Drawer>
    </section>
  );
}
