import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, del, patch, post, put } from "../../lib/api";
import { ago, pl } from "../../lib/format";
import { useDqTable } from "../../lib/queries";
import type { Dimension, DqCheckResult, DqPipeline, DqRule, DqRun, DqTableView } from "../../lib/types";
import { Drawer } from "../../ui/Drawer";
import { Empty, RunStatusPill, Toggle } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { InfoBox, Menu } from "../../ui/Menu";
import { DIMENSIONS, DimensionBars, dimensionLabel } from "../../ui/Dimensions";
import { ScoreRing, TrendLine, band, pct } from "../../ui/Quality";
import { errorText, useToast } from "../../ui/Toast";
import { describeCheck, plainReason } from "./describe";
import { OUTCOME, OutcomeBar, PassBar, RunBars, type Outcome } from "./CheckCharts";
import { AddCheck, type ColumnChoice } from "./AddCheck";

/** Starting runs, accepting and editing checks: one busy flag, a toast, then fresh data. */
function useActions(tableId: number) {
  const qc = useQueryClient();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    try {
      await fn();
      if (done) toast(done);
    } catch (e) { toast(errorText(e), true); }
    finally {
      setBusy(false);
      qc.invalidateQueries({ queryKey: ["dq", tableId] });
      qc.invalidateQueries({ queryKey: ["dq-scores"] });
      qc.invalidateQueries({ queryKey: ["dq-overview"] });
      for (const k of ["dq-alerts", "dq-rollups", "dq-stats", "onboarding"]) qc.invalidateQueries({ queryKey: [k] });
    }
  };
  return { busy, run };
}

const lastCheck = (v: DqTableView) => v.runs.find(r => r.kind === "check" && r.status === "success");

/**
 * The table page's Data quality tab. DQX suggests checks from the data; a steward accepts them;
 * running them scores the table (% of rows that break no error-level check).
 */
export function QualityPanel({ tableId, columns = [] }: { tableId: number; columns?: ColumnChoice[] }) {
  const q = useDqTable(tableId);
  const { busy, run } = useActions(tableId);
  const [adding, setAdding] = useState(false);
  const [inMotion, setInMotion] = useState(false);
  const v = q.data;
  // When a run finishes on its own (the page was polling), the cards, alerts and roll-ups are out of date too.
  const qc = useQueryClient();
  const wasRunning = useRef(false);
  const running = !!v?.runs.some(r => r.status === "running");
  const [only, setOnly] = useState<Outcome | null>(null);
  const [order, setOrder] = useState<"dimension" | "worst">("dimension");
  useEffect(() => {
    if (wasRunning.current && !running)
      for (const k of ["dq-scores", "dq-overview", "dq-alerts", "dq-rollups", "dq-stats", "onboarding"]) qc.invalidateQueries({ queryKey: [k] });
    wasRunning.current = running;
  }, [running, qc]);
  if (q.error) return <section className="card"><Empty title="Couldn't load data quality">{q.error.message}</Empty></section>;
  if (!v) return <section className="card px-5 py-8"><p role="status" className="hint m-0">Loading data quality…</p></section>;

  const suggested = v.rules.filter(r => r.status === "suggested");
  const kept = v.rules.filter(r => r.status !== "suggested");
  const on = kept.filter(r => r.status === "active");
  const going = v.runs.find(r => r.status === "running");
  const latest = v.runs[0];
  const check = lastCheck(v);
  const results = new Map((check?.result?.checks ?? []).map(c => [c.name, c]));
  const canAct = v.can_manage && v.setup.ready && !busy;
  const outcome = (r: DqRule): Outcome => {
    const found = r.status === "active" ? results.get(r.name) : undefined;
    return !found ? "none" : !found.rows ? "passed" : r.criticality === "warn" ? "warning" : "failing";
  };
  const counts: Record<Outcome, number> = { failing: 0, warning: 0, passed: 0, none: 0 };
  for (const r of kept) counts[outcome(r)]++;
  const picked = only && counts[only] ? only : null;
  const shown = kept.filter(r => !picked || outcome(r) === picked);
  const rank: Record<Outcome, number> = { failing: 0, warning: 1, passed: 2, none: 3 };
  const size = (r: DqRule) => results.get(r.name)?.scope === "table" ? Infinity : results.get(r.name)?.rows ?? 0;
  const worst = [...shown].sort((x, y) => rank[outcome(x)] - rank[outcome(y)] || (size(x) === size(y) ? 0 : size(y) > size(x) ? 1 : -1));
  const groups = order === "worst" ? [{ key: "all", label: "", question: "", rules: worst }]
    : DIMENSIONS.map(d => ({ key: d.key as string, label: d.label, question: d.question, rules: worst.filter(r => (r.dimension ?? "validity") === d.key) })).filter(g => g.rules.length);

  return (
    <div className="flex flex-col gap-5">
      <section className="card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <h2 className="m-0 text-base font-semibold">Data quality</h2>
          {v.can_manage && (
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn btn-secondary" disabled={!canAct || going?.kind === "profile"}
                      onClick={() => run(() => post(`/api/dq/tables/${tableId}/suggest`), "DQX is looking at the data. Suggestions appear here when it's done.")}>
                <Icon.bolt size={15} />{v.rules.length ? "Suggest more checks" : "Suggest checks"}</button>
              {columns.length > 0 && (
                <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => setAdding(true)}>
                  <Icon.plus size={15} />Add check</button>)}
              <button type="button" className="btn btn-secondary" disabled={!on.length} onClick={() => setInMotion(true)}
                      title={!on.length ? "Turn on at least one check first" : "Run these checks inside a pipeline, while data is written"}>
                <Icon.flow size={15} />Check in motion</button>
              <button type="button" className="btn btn-primary" disabled={!canAct || !on.length || going?.kind === "check"}
                      title={!on.length ? "Turn on at least one check first" : "Check the data stored in the table now"}
                      onClick={() => run(() => post(`/api/dq/tables/${tableId}/run`), `Running ${pl(on.length, "check")}.`)}>
                <Icon.pulse size={15} />Check at rest</button>
            </div>
          )}
        </div>
        {v.can_manage && on.length > 0 && (
          <p className="hint m-0 border-b border-slate-100 px-5 py-2.5">
            <b className="font-semibold text-slate-700">At rest</b>: CatOS checks the data already stored, now or on a schedule.{" "}
            <b className="font-semibold text-slate-700">In motion</b>: the same checks run inside your pipeline, so bad rows are caught before they land.</p>)}

        <div className="flex flex-wrap items-center gap-6 px-5 py-5">
          <ScoreRing score={v.score} size={96} label={v.rules.length ? "Not run yet" : "No checks yet"} />
          <div className="min-w-[220px] flex-1">
            {check && check.score !== null ? <>
              <p className="m-0 text-lg font-semibold" style={{ color: band(check.score).text }}>{pct(check.score)} of rows pass every check</p>
              <p className="m-0 mt-1 text-[13px] leading-relaxed text-slate-700">
                {(check.rows_failed ?? 0) > 0 ? `${pl(check.rows_failed!, "row")} of ${(check.rows_checked ?? 0).toLocaleString()} break at least one error check` : `All ${pl(check.rows_checked ?? 0, "row")} pass`}
                {(check.rows_warned ?? 0) > 0 && <>; {pl(check.rows_warned!, "row")} only raise warnings</>}.</p>
              <p className="hint m-0 mt-1">Checked {ago(check.finished_at)}{check.started_by === "schedule" ? " on schedule" : check.started_by ? ` by ${check.started_by}` : ""}
                {check.run_url && <> · <a href={check.run_url} target="_blank" rel="noreferrer">Open in Databricks</a></>}</p>
            </> : (
              <p className="m-0 text-[13.5px] leading-relaxed text-slate-700">
                {!v.rules.length ? "No checks yet. DQX can look at this table's data and suggest checks for missing values, ranges and allowed values."
                  : !on.length ? "Accept or turn on checks below, then run them to score this table."
                  : "Checks are on but haven't run yet. Run them to score this table."}</p>
            )}
          </div>
          {v.history.length > 1 && (
            <div className="flex flex-col items-start gap-1">
              <span className="text-xs font-semibold text-muted">Last {pl(v.history.length, "run")}</span>
              <TrendLine values={v.history} width={160} height={40} />
            </div>
          )}
        </div>

        {kept.length > 0 && v.dimensions?.length > 0 && (
          <div className="border-t border-slate-100 px-5 py-4" aria-labelledby="dq-dims">
            <h3 id="dq-dims" className="m-0 mb-3 text-[13px] font-semibold text-slate-600">By dimension</h3>
            <DimensionBars rows={v.dimensions.map(d => ({ key: d.key, score: d.score, exact: d.exact,
              note: d.score !== null ? undefined : !d.active_checks ? "No checks"
                : !check ? "Not run yet" : d.warn_rows ? "Warnings only" : d.checks_in_run ? "Warnings only" : "Not in the last run" }))} />
            {v.dimensions.some(d => d.score !== null && !d.exact) && (
              <p className="hint m-0 mt-3">"Up to" means an estimate: this run was made before dimensions were counted exactly. The next run gives exact numbers.</p>)}
          </div>
        )}
        {(on.length > 0 || v.schedule) && <ScheduleRow view={v} busy={busy} act={run} tableId={tableId} />}
        {going && <Running run={going} checks={on.length} />}
        {!going && latest?.status === "failed" && (
          <div className="mx-5 mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-[13px] text-red-900" role="status">
            <b>{latest.kind === "profile" ? "The last suggestion run" : latest.kind === "collect" ? "Getting the pipeline results" : "The last check run"} failed</b> ({ago(latest.finished_at)}).{" "}
            {plainReason(latest.message)
              ? <>{plainReason(latest.message)}
                  <details className="mt-1.5"><summary className="cursor-pointer text-[12.5px] font-medium">Databricks' message</summary>
                    <span className="mono mt-1 block text-[12px] break-words">{latest.message}</span></details></>
              : <span className="break-words">{latest.message}</span>}
            {latest.run_url && <> <a href={latest.run_url} target="_blank" rel="noreferrer">See the run in Databricks</a></>}
          </div>
        )}
        {!v.setup.ready && <div className="px-5 pb-5"><InfoBox icon={<Icon.settings size={18} />}>{v.setup.problem}</InfoBox></div>}
        {v.setup.ready && !v.can_manage && <p className="hint m-0 px-5 pb-4">Data stewards, data engineers and admins manage these checks.</p>}
      </section>
      {v.can_manage && <AddCheck open={adding} onClose={() => setAdding(false)} tableId={tableId} columns={columns}
                                 onAdded={msg => run(async () => undefined, msg)} />}
      <InMotion open={inMotion} onClose={() => setInMotion(false)} tableId={tableId} />

      {suggested.length > 0 && (
        <section className="card overflow-hidden" aria-labelledby="dq-suggested">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 bg-sky-50/60 px-5 py-4">
            <div>
              <h2 id="dq-suggested" className="m-0 text-base font-semibold">Suggested by DQX ({suggested.length})</h2>
              <p className="hint m-0 mt-0.5">DQX looked at the data and proposes these. Nothing runs until you accept it.</p>
            </div>
            {v.can_manage && <button type="button" className="btn btn-secondary" disabled={busy}
                                     onClick={() => run(() => post(`/api/dq/tables/${tableId}/accept`), `${pl(suggested.length, "check")} turned on.`)}>
              Accept all</button>}
          </div>
          <ul className="m-0 list-none divide-y divide-slate-100 p-0">
            {suggested.map(r => (
              <li key={r.id} className="flex flex-wrap items-center gap-3 px-5 py-3">
                <CheckText rule={r} />
                {v.can_manage && <div className="flex gap-2">
                  <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => run(() => del(`/api/dq/rules/${r.id}`))}
                          aria-label={`Dismiss ${r.name}`}>Dismiss</button>
                  <button type="button" className="btn btn-outline" disabled={busy} onClick={() => run(() => patch(`/api/dq/rules/${r.id}`, { status: "active" }))}
                          aria-label={`Accept ${r.name}`}><Icon.check size={15} />Accept</button>
                </div>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card overflow-hidden" aria-labelledby="dq-checks">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <h2 id="dq-checks" className="m-0 text-base font-semibold">Checks{kept.length > 0 && ` (${on.length} of ${kept.length} on)`}</h2>
          {check && kept.length > 1 && (
            <label className="flex items-center gap-2 text-[13px] text-slate-700">Order
              <select className="input h-9 w-auto py-0 text-[13px]" value={order} onChange={e => setOrder(e.target.value as "dimension" | "worst")}>
                <option value="dimension">By dimension</option><option value="worst">Worst first</option></select></label>)}
        </div>
        {check && kept.length > 0 && (
          <div className="grid gap-x-10 gap-y-6 border-b border-slate-100 px-5 py-5 md:grid-cols-2">
            <div className="min-w-0"><h3 className="m-0 mb-3 text-[13px] font-semibold text-slate-700">Checks in the last run</h3>
              <OutcomeBar counts={counts} picked={picked} onPick={setOnly} /></div>
            <div className="min-w-0"><h3 className="m-0 mb-3 text-[13px] font-semibold text-slate-700">Rows with a problem, run by run</h3>
              <RunBars label="Rows with a problem in each check run" empty="No runs yet."
                runs={v.runs.filter(r => r.kind === "check" && r.status === "success").map(r => ({ id: r.id, at: r.finished_at, rows: r.rows_checked ?? 0, failed: r.rows_failed ?? 0, warned: r.rows_warned ?? 0 }))} /></div>
          </div>)}
        {!kept.length ? (
          <Empty title="No checks turned on">{suggested.length ? "Accept the suggestions above to start." : v.can_manage ? "Choose Suggest checks and DQX will propose some from the data." : "Nobody has set up checks for this table yet."}</Empty>
        ) : groups.map(g => (
          <div key={g.key}>
            {g.label && <h3 className="m-0 flex items-baseline gap-2 border-b border-slate-100 bg-slate-50 px-5 py-2 text-[13px] font-semibold text-slate-700">
              <span className="shrink-0">{g.label}</span><span className="font-normal text-muted">{g.question} · {pl(g.rules.length, "check")}</span></h3>}
            <ul className="m-0 list-none divide-y divide-slate-100 p-0">
              {g.rules.map(r => <CheckRow key={r.id} rule={r} result={results.get(r.name)} outcome={outcome(r)} rows={check?.rows_checked ?? 0} checkedOn={!!check} canManage={v.can_manage} busy={busy} act={run} />)}
            </ul>
          </div>
        ))}
      </section>

      {v.pipeline && (v.pipeline.results_table || v.pipeline.runs.length > 0) && (
        <PipelineResults view={v} busy={busy || !v.setup.ready || going?.kind === "collect"} onSetUp={() => setInMotion(true)}
          onCollect={() => run(() => post(`/api/dq/tables/${tableId}/pipeline/collect`), "Getting the pipeline's results. They appear here when it's done.")} />)}
      {check && <ErrorRecords view={v} run={check} busy={busy} act={run} tableId={tableId} />}
      {v.runs.length > 0 && <History runs={v.runs} />}
    </div>
  );
}

const when = (ts: string) => new Date(ts).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** DQ in motion: the saved checks as DQX metadata and the few lines that apply them inside a pipeline. */
function InMotion({ open, onClose, tableId }: { open: boolean; onClose: () => void; tableId: number }) {
  const q = useQuery({ queryKey: ["dq-pipeline", tableId], queryFn: () => api<DqPipeline>(`/api/dq/tables/${tableId}/pipeline`), enabled: open });
  const toast = useToast();
  const qc = useQueryClient();
  const p = q.data;
  const [results, setResults] = useState<string | null>(null);      // null = as saved
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { if (open) { setResults(null); setError(""); } }, [open]);
  const target = results ?? p?.results_table ?? "";
  const changed = target.trim() !== (p?.results_table ?? "");
  const save = async () => {
    setSaving(true); setError("");
    try {
      qc.setQueryData(["dq-pipeline", tableId], await put<DqPipeline>(`/api/dq/tables/${tableId}/pipeline`, { results_table: target.trim() || null }));
      setResults(null);
      qc.invalidateQueries({ queryKey: ["dq", tableId] });
      toast(target.trim() ? "Saved. The code below now sends its results there." : "Saved. The code below no longer saves results.");
    } catch (e) { setError(errorText(e)); }
    finally { setSaving(false); }
  };
  const copy = async () => {
    try { await navigator.clipboard.writeText(p?.snippet ?? ""); toast("Code copied."); }
    catch { toast("Couldn't copy. Select the code and copy it by hand.", true); }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(p?.checks ?? [], null, 2)], { type: "application/json" }));
    const a = document.createElement("a");
    a.href = url; a.download = `${(p?.table ?? "checks").split(".").pop()}_dqx_checks.json`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <Drawer center width={720} open={open} onClose={onClose} title="Check data in motion"
            sub="Run this table's checks inside the pipeline that writes it. Good rows go on; failing rows go to a quarantine table with the reasons."
            foot={<>
              <button type="button" className="btn btn-primary" disabled={!p?.count} onClick={copy}>Copy code</button>
              <button type="button" className="btn btn-secondary" disabled={!p?.count} onClick={download}>Download checks (JSON)</button>
              <button type="button" className="btn btn-ghost" onClick={onClose}>Close</button>
            </>}>
      {q.error ? <p role="alert" className="m-0 text-[13px] text-red-800">{q.error.message}</p>
        : !p ? <p role="status" className="hint m-0">Loading the checks…</p> : <>
        <ol className="m-0 flex list-decimal flex-col gap-1.5 pl-5 text-[13.5px] leading-relaxed text-slate-700">
          <li>Copy the code into the notebook or job that writes <span className="mono text-[12.5px]">{p.table}</span>, after the step that builds <span className="mono">df</span>.</li>
          <li>Choose the results table below, so each run's result shows in CatOS. Save it before you copy the code.</li>
          <li>Set <span className="mono">QUARANTINE</span> to the table that takes the failing rows, and <span className="mono">PIPELINE</span> to your pipeline's name.</li>
          <li>When the checks change in CatOS, copy the code again: it carries {pl(p.count, "check")} as they are today.</li>
        </ol>
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3.5">
          <label className="label" htmlFor="pipe-results">Results table in Databricks</label>
          {p.can_manage ? <div className="mt-1.5 flex flex-wrap gap-2">
            <input id="pipe-results" className="input mono min-w-[240px] flex-1" value={target} onChange={e => setResults(e.target.value)} placeholder="catalog.schema.table" spellCheck={false} aria-describedby="pipe-hint" />
            <button type="button" className="btn btn-secondary" disabled={saving || !changed} onClick={save}>{saving ? "Saving…" : "Save"}</button></div>
            : <p id="pipe-results" className="mono m-0 mt-1 text-[13px]">{p.results_table || "Not set"}</p>}
          <p id="pipe-hint" className="hint m-0 mt-1.5">Each pipeline run adds one line here: the time and how many rows broke each check, no data values. CatOS reads it with the next check run, or when you choose Get results. Use a schema meant for this, never a source one.</p>
          {error && <p role="alert" className="m-0 mt-2 text-[13px] text-red-800">{error}</p>}
        </div>
        {p.skipped.length > 0 && <p className="m-0 rounded-xl bg-amber-50 px-4 py-3 text-[13px] text-amber-900">
          {pl(p.skipped.length, "check")} against another table {p.skipped.length === 1 ? "isn't" : "aren't"} included: {p.skipped.join(", ")}. {p.skipped.length === 1 ? "It runs" : "They run"} only from CatOS (Check at rest).</p>}
        {p.count === 0 ? <p className="m-0 text-[13px] text-slate-700">No checks can run in a pipeline yet. Turn on checks of this table first.</p>
          : <pre className="m-0 max-h-[360px] overflow-auto rounded-xl bg-[#1B222D] p-4 text-[12px] leading-relaxed text-[#DCE3EC]"><code>{p.snippet}</code></pre>}
      </>}
    </Drawer>
  );
}

/** What the checks found inside the pipeline that writes this table. It's kept apart from the table's own score. */
function PipelineResults({ view, busy, onCollect, onSetUp }: { view: DqTableView; busy: boolean; onCollect: () => void; onSetUp: () => void }) {
  const runs = view.pipeline?.runs ?? [];
  const last = runs[0];
  const words = new Map(view.rules.map(r => [r.name, describeCheck(r.check)]));
  const broke = (last?.checks ?? []).filter(c => c.rows > 0).sort((x, y) => y.rows - x.rows);
  return (
    <section className="card overflow-hidden" aria-labelledby="dq-motion">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div className="min-w-0">
          <h2 id="dq-motion" className="m-0 text-base font-semibold">In motion</h2>
          <p className="hint m-0 mt-0.5">What the checks found inside the pipeline that writes this table. It doesn't change the score above.</p>
        </div>
        {view.can_manage && <div className="flex flex-wrap gap-2">
          <button type="button" className="btn btn-secondary" onClick={onSetUp}><Icon.settings size={15} />Set up</button>
          {view.pipeline?.results_table && <button type="button" className="btn btn-outline" disabled={busy} onClick={onCollect}><Icon.history size={15} />Get results</button>}
        </div>}
      </div>
      {!last ? (
        <p className="m-0 px-5 py-4 text-[13.5px] text-slate-700">No pipeline results yet. They're read from <span className="mono text-[12.5px]">{view.pipeline?.results_table}</span> once the pipeline has run with the code from Check in motion.</p>
      ) : (
        <div className="grid gap-x-10 gap-y-6 px-5 py-5 md:grid-cols-2">
          <div className="min-w-0"><h3 className="m-0 mb-3 text-[13px] font-semibold text-slate-700">Rows with a problem, pipeline run by run</h3>
            <RunBars label="Rows with a problem in each pipeline run" empty="No runs yet."
              runs={runs.map(r => ({ id: r.id, at: r.finished_at, rows: r.rows_checked, failed: r.rows_failed, warned: r.rows_warned }))} /></div>
          <div className="min-w-0"><h3 className="m-0 mb-3 text-[13px] font-semibold text-slate-700">Last pipeline run{last.started_by ? `: ${last.started_by}` : ""}</h3>
            {!broke.length ? <p className="m-0 text-[13.5px] text-slate-800">All {pl(last.rows_checked, "row")} passed every check.</p>
              : <ul className="m-0 flex list-none flex-col gap-3 p-0">{broke.slice(0, 5).map(c => (
                <li key={c.name} className="min-w-0 text-[13px]"><span className="block truncate text-slate-900" title={words.get(c.name) ?? c.name}>{words.get(c.name) ?? c.name}</span>
                  <PassBar rows={last.rows_checked} broke={c.rows} outcome={c.criticality === "warn" ? "warning" : "failing"} />
                  <span className="text-xs text-slate-700">{pl(c.rows, "row")} {c.criticality === "warn" ? "raised this warning" : "broke it"}</span></li>))}
                {broke.length > 5 && <li className="hint">and {pl(broke.length - 5, "more check")}</li>}</ul>}</div>
        </div>)}
    </section>
  );
}

/** Failing rows of the last run: a sample shown here (text masked unless the table allows it), and where the rest went. */
function ErrorRecords({ view, run, busy, act, tableId }: { view: DqTableView; run: DqRun; busy: boolean; tableId: number;
  act: (fn: () => Promise<unknown>, done?: string) => Promise<void> }) {
  const opts = view.error_records ?? { keep_samples: true, show_text: false, quarantine_table: null, updated_by: null, updated_at: null };
  const res = run.result ?? {};
  const samples = res.samples ?? null;
  const [only, setOnly] = useState("");
  const [editing, setEditing] = useState(false);
  const [keep, setKeep] = useState(opts.keep_samples);
  const [text, setText] = useState(opts.show_text);
  const [target, setTarget] = useState(opts.quarantine_table ?? "");
  const [error, setError] = useState("");
  const toast = useToast();
  const words = new Map(view.rules.map(r => [r.name, describeCheck(r.check)]));
  const level = new Map(view.rules.map(r => [r.name, r.criticality]));
  const failing = (run.rows_failed ?? 0) + (run.rows_warned ?? 0);
  if (!failing && !samples && !res.quarantine && !view.can_manage) return null;
  const names = samples ? [...new Set(samples.rows.flatMap(r => [...r.errors, ...r.warnings]))] : [];
  const rows = samples ? samples.rows.filter(r => !only || r.errors.includes(only) || r.warnings.includes(only)) : [];
  const open = () => { setKeep(opts.keep_samples); setText(opts.show_text); setTarget(opts.quarantine_table ?? ""); setError(""); setEditing(true); };
  const save = async () => {
    setError("");
    try {
      await put(`/api/dq/tables/${tableId}/error-records`, { keep_samples: keep, show_text: keep && text, quarantine_table: target.trim() || null });
      setEditing(false);
      act(async () => undefined, "Saved. The next run keeps failing rows this way.");
    } catch (e) { setError(errorText(e)); toast(errorText(e), true); }
  };
  return (
    <section className="card overflow-hidden" aria-labelledby="dq-errors">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div>
          <h2 id="dq-errors" className="m-0 text-base font-semibold">Error records</h2>
          <p className="hint m-0 mt-0.5">{failing ? `${pl(failing, "row")} failed in the last run (${ago(run.finished_at)}).` : "No row failed in the last run."}</p>
        </div>
        {view.can_manage && <button type="button" className="btn btn-secondary" disabled={busy} onClick={open}><Icon.settings size={15} />Where failing rows go</button>}
      </div>
      {res.quarantine && (
        <p className={`m-0 border-b border-slate-100 px-5 py-3 text-[13px] ${res.quarantine.error ? "bg-red-50 text-red-900" : "bg-green-50/60 text-green-900"}`}>
          {res.quarantine.error ? <>Couldn't write the failing rows to <span className="mono">{res.quarantine.table}</span>: {plainReason(res.quarantine.error) || res.quarantine.error}</>
            : <>{res.quarantine.rows != null ? `All ${pl(res.quarantine.rows, "failing row")}` : "Every failing row"} {res.quarantine.rows === 1 ? "was" : "were"} also added to <span className="mono">{res.quarantine.table}</span> in Databricks, with the reasons.</>}</p>)}
      {samples && samples.rows.length > 0 ? <>
        <div className="flex flex-wrap items-center gap-3 px-5 py-3 text-[13px]">
          <span className="text-slate-700">Showing {rows.length === samples.rows.length ? pl(rows.length, "row") : `${rows.length} of ${samples.rows.length} rows`}{failing > samples.rows.length && ` (a sample of ${failing.toLocaleString()})`}.</span>
          {samples.masked && <span className="text-muted">Text values show as ••• so they stay in Databricks; numbers and dates show as they are.</span>}
          {names.length > 1 && (
            <label className="ml-auto flex items-center gap-2">Only rows failing
              <select className="input h-9 w-auto max-w-[320px] py-0 text-[13px]" value={only} onChange={e => setOnly(e.target.value)}>
                <option value="">Any check</option>
                {names.map(n => <option key={n} value={n}>{words.get(n) ?? n}</option>)}</select></label>)}
        </div>
        <div className="overflow-x-auto border-t border-slate-100" tabIndex={0} role="region" aria-label="Failing rows">
          <table className="tbl min-w-[720px]">
            <caption className="sr-only">Failing rows of the last check run, with the checks each one broke</caption>
            <thead><tr><th>Why it failed</th>{samples.columns.map(c => <th key={c} className="mono font-medium">{c}</th>)}</tr></thead>
            <tbody>{rows.map((r, i) => (
              <tr key={i}>
                <td className="min-w-[280px] max-w-[420px] align-top">
                  <span className="flex flex-wrap gap-1">{[...r.errors, ...r.warnings].map(n => (
                    <span key={n} className={`tag w-fit ${level.get(n) === "warn" || r.warnings.includes(n) ? "bg-amber-50 text-amber-900" : "bg-red-50 text-red-900"}`}>{words.get(n) ?? n}</span>))}</span></td>
                {r.values.map((v, j) => <td key={j} className={`mono align-top text-[12.5px] whitespace-nowrap ${v === null ? "text-muted" : v === "•••" ? "text-slate-500" : ""}`}>{v === null ? "null" : v === "" ? <span className="text-muted">(empty)</span>
                  : v === "•••" ? <span title="Hidden: text values stay in Databricks"><span aria-hidden="true">•••</span><span className="sr-only">hidden</span></span> : v}</td>)}
              </tr>))}</tbody>
          </table>
        </div>
      </> : (
        <p className="m-0 px-5 py-4 text-[13px] text-slate-700">
          {res.samples_hidden ? "This table shows real text values in its failing rows, so only people who manage its quality can see them."
            : !opts.keep_samples ? "CatOS doesn't keep failing rows for this table."
            : failing ? "The last run didn't bring back failing rows. Run the checks again to see some here (the notebook in Databricks may need updating)."
            : "Nothing to show: every row passed."}</p>
      )}
      <Drawer center width={600} open={editing} onClose={() => setEditing(false)} title="Where failing rows go"
              sub="Applies from the next check run."
              foot={<>
                <button type="button" className="btn btn-primary" disabled={busy} onClick={save}>Save</button>
                <button type="button" className="btn btn-ghost" onClick={() => setEditing(false)}>Cancel</button>
              </>}>
        <div className="flex items-start justify-between gap-4">
          <span><span className="block text-[14px] font-semibold">Show a sample in CatOS</span>
            <span className="hint">Up to 100 failing rows of each run, with the checks each one broke.</span></span>
          <Toggle on={keep} label="Show a sample in CatOS" onChange={setKeep} /></div>
        <div className="flex items-start justify-between gap-4">
          <span><span className="block text-[14px] font-semibold">Show text values</span>
            <span className="hint">Off: names, emails and other text show as •••, so they never leave Databricks. On: everyone who manages this table's quality sees the real values.</span></span>
          <Toggle on={keep && text} disabled={!keep} label="Show text values" onChange={setText} /></div>
        <label className="flex flex-col gap-1.5" htmlFor="er-target"><span className="label">Also write every failing row to (optional)</span>
          <input id="er-target" className="input mono" value={target} onChange={e => setTarget(e.target.value)} placeholder="catalog.schema.table" spellCheck={false} />
          <span className="hint">A table in Databricks that each run appends to, with the reasons in <span className="mono">_errors</span>. Leave empty to write nothing. CatOS's Databricks access needs permission to create and write that table; use a schema meant for it, never a source table.</span></label>
        {error && <p className="m-0 text-[13px] text-red-800" role="alert">{error}</p>}
      </Drawer>
    </section>
  );
}

/** Run the checks by themselves: never, daily or weekly. */
function ScheduleRow({ view, busy, act, tableId }: { view: DqTableView; busy: boolean; tableId: number;
  act: (fn: () => Promise<unknown>, done?: string) => Promise<void> }) {
  const s = view.schedule;
  const set = (cadence: string) => act(() => put(`/api/dq/tables/${tableId}/schedule`, { cadence: cadence || null }),
    cadence ? `Checks will run ${cadence}.` : "Checks run only when someone clicks Check at rest.");
  return (
    <div className="mx-5 mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-[13px]">
      <Icon.clock size={16} />
      {view.can_manage ? (
        <label className="flex items-center gap-2">Run checks by themselves
          <select className="input h-9 w-auto py-0" value={s?.cadence ?? ""} disabled={busy || !view.setup.ready} onChange={e => set(e.target.value)}>
            <option value="">Never</option><option value="daily">Every day</option><option value="weekly">Every week</option>
          </select></label>
      ) : <span>{s ? `Checks run every ${s.cadence === "daily" ? "day" : "week"}` : "Checks run when a steward starts them"}</span>}
      {s && <span className="text-muted">Next run {when(s.next_run_at)}</span>}
    </div>
  );
}

function Running({ run, checks }: { run: DqRun; checks: number }) {
  return (
    <div className="mx-5 mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-[13px] text-sky-900" role="status">
      <span aria-hidden="true" className="dq-pulse h-2.5 w-2.5 rounded-full bg-sky-600" />
      <span className="flex-1"><b>{run.kind === "profile" ? "DQX is looking at the data to suggest checks" : run.kind === "collect" ? "Getting the pipeline's results from Databricks" : `DQX is running ${pl(checks, "check")}`}</b>
        {" "}· started {ago(run.started_at)}. This usually takes a few minutes; the page updates by itself.</span>
      {run.run_url && <a href={run.run_url} target="_blank" rel="noreferrer">Open in Databricks</a>}
    </div>
  );
}

function CheckText({ rule, children }: { rule: DqRule; children?: ReactNode }) {
  return (
    <div className="min-w-[220px] flex-1">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-slate-900">{describeCheck(rule.check)}</span>
        <Level value={rule.criticality} />
        {rule.status === "suggested" && <span className="tag bg-sky-50 text-sky-900">{dimensionLabel(rule.dimension)}</span>}
        {rule.origin === "edited" && <span className="tag bg-slate-100 text-slate-600">edited</span>}
        {rule.origin === "person" && <span className="tag bg-slate-100 text-slate-600">added by hand</span>}
        {String(rule.check.check?.function ?? "").startsWith("catos_") && <span className="tag bg-violet-50 text-violet-900">against {String(rule.check.check?.arguments?.ref_table ?? "another table").split(".").slice(1).join(".")}</span>}
      </div>
      <div className="mono mt-0.5 text-xs break-all text-muted">{rule.name}</div>
      {children}
    </div>
  );
}

const Level = ({ value }: { value: string }) =>
  <span className={`tag ${value === "warn" ? "bg-amber-50 text-amber-900" : "bg-slate-100 text-slate-700"}`}>{value === "warn" ? "Warning" : "Error"}</span>;

function CheckRow({ rule, result, outcome, rows, checkedOn, canManage, busy, act }: {
  rule: DqRule; result?: DqCheckResult; outcome: Outcome; rows: number; checkedOn: boolean; canManage: boolean; busy: boolean;
  act: (fn: () => Promise<unknown>, done?: string) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [args, setArgs] = useState("");
  const [level, setLevel] = useState(rule.criticality);
  const [dim, setDim] = useState<Dimension>(rule.dimension ?? "validity");
  const [error, setError] = useState("");
  const active = rule.status === "active";
  const open = () => { setArgs(JSON.stringify(rule.check.check?.arguments ?? {}, null, 2)); setLevel(rule.criticality); setDim(rule.dimension ?? "validity"); setError(""); setEditing(true); };
  const save = () => {
    let parsed: unknown;
    try { parsed = JSON.parse(args); } catch { setError("That isn't valid JSON. Keep the { } and put text in double quotes."); return; }
    act(() => patch(`/api/dq/rules/${rule.id}`, { arguments: parsed as Record<string, unknown>, criticality: level, dimension: dim }), "Check saved.").then(() => setEditing(false));
  };

  return (
    <li className={`px-5 py-3.5 ${active ? "" : "bg-slate-50/70"}`}>
      <div className="flex flex-wrap items-start gap-3">
        <CheckText rule={rule}>
          {active && result && result.rows > 0 && result.example && result.example !== describeCheck(rule.check) && <p className="clamp-2 m-0 mt-1.5 text-xs text-slate-600">{result.scope === "table" ? "" : "e.g. "}{result.example}</p>}
        </CheckText>
        <div className="w-full text-[13px] sm:w-[230px]">
          {!active ? <span className="text-muted">Off</span>
            : !result ? <span className="text-muted">{checkedOn ? "Not in the last run" : "Not run yet"}</span>
            : result.scope === "table" ? <span className="flex items-center gap-1.5 font-semibold" style={{ color: OUTCOME[outcome].text }}>{result.rows ? "Didn't match" : <><Icon.check size={14} />Matched</>}<span className="font-normal text-muted">whole table</span></span>
            : <><PassBar rows={rows} broke={result.rows} outcome={outcome} />
              <span className="mt-1 flex items-center gap-1 text-xs" style={{ color: OUTCOME[outcome].text }}>{result.rows ? `${pl(result.rows, "row")} broke it` : <><Icon.check size={13} />Every row passes</>}</span></>}
        </div>
        {canManage && <div className="flex items-center gap-1.5">
          <Toggle on={active} label={`${rule.name} on`} disabled={busy}
                  onChange={v => act(() => patch(`/api/dq/rules/${rule.id}`, { status: v ? "active" : "off" }))} />
          <Menu label={`More for ${rule.name}`} items={[
            { label: "Edit limits, level and dimension", onSelect: open },
            { label: "Delete check", danger: true, onSelect: () => act(() => del(`/api/dq/rules/${rule.id}`), "Check deleted.") },
          ]} />
        </div>}
      </div>
      {editing && (
        <div className="mt-3 flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-4">
          <label className="flex flex-col gap-1.5"><span className="label">Arguments</span>
            <textarea className="input mono min-h-[110px] text-xs" value={args} onChange={e => setArgs(e.target.value)} spellCheck={false} />
            <span className="hint">As DQX expects them, e.g. {"{"}"column": "quantity", "min_limit": 1, "max_limit": 22{"}"}</span></label>
          <fieldset className="m-0 flex flex-wrap items-center gap-4 border-0 p-0">
            <legend className="label mb-1.5">Level</legend>
            {(["error", "warn"] as const).map(l => (
              <label key={l} className="flex cursor-pointer items-center gap-2 text-[13px]">
                <input type="radio" name={`level-${rule.id}`} className="h-4 w-4 accent-brand" checked={level === l} onChange={() => setLevel(l)} />
                {l === "error" ? "Error: counts against the score" : "Warning: reported only"}</label>
            ))}
          </fieldset>
          <label className="flex flex-col gap-1.5"><span className="label">Dimension</span>
            <select className="input w-auto" value={dim} onChange={e => setDim(e.target.value as Dimension)}>
              {DIMENSIONS.map(d => <option key={d.key} value={d.key}>{d.label}: {d.question}</option>)}</select>
            <span className="hint">What this check measures. Accuracy is for checks against a trusted source; CatOS never guesses it.</span></label>
          {error && <p className="m-0 text-[13px] text-red-800" role="alert">{error}</p>}
          <div className="flex gap-2">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={save}>Save check</button>
            <button type="button" className="btn btn-ghost" onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </div>
      )}
    </li>
  );
}

function History({ runs }: { runs: DqRun[] }) {
  return (
    <section className="card overflow-hidden" aria-labelledby="dq-history">
      <div className="border-b border-slate-100 px-5 py-4"><h2 id="dq-history" className="m-0 text-base font-semibold">Runs</h2></div>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="DQX runs">
        <table className="tbl min-w-[560px]"><caption className="sr-only">DQX runs</caption>
          <thead><tr><th>Started</th><th>What</th><th>Result</th><th>Status</th><th><span className="sr-only">Link</span></th></tr></thead>
          <tbody>{runs.slice(0, 10).map(r => (
            <tr key={r.id}>
              <td className="whitespace-nowrap text-muted">{ago(r.started_at)}</td>
              <td>{r.kind === "profile" ? "Suggest checks" : r.kind === "collect" ? "Get pipeline results" : "Check at rest"}<div className="text-xs text-muted">{r.started_by}</div></td>
              <td className="text-[13px]">{r.status !== "success" ? (r.status === "failed" ? <span className="clamp-2 text-red-800" title={r.message ?? undefined}>{plainReason(r.message) || r.message}</span> : "—")
                : r.kind === "profile" ? r.message : r.score !== null ? <><b>{pct(r.score)}</b> of {(r.rows_checked ?? 0).toLocaleString()} rows pass</> : r.message}</td>
              <td><RunStatusPill status={r.status} /></td>
              <td className="text-right">{r.run_url && <a href={r.run_url} target="_blank" rel="noreferrer" className="whitespace-nowrap">Databricks</a>}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The small card beside other tabs: the score, its trend, and a way into the checks. */
export function QualitySummary({ tableId, onOpen }: { tableId: number; onOpen: () => void }) {
  const v = useDqTable(tableId).data;
  const check = v ? lastCheck(v) : undefined;
  const on = v?.rules.filter(r => r.status === "active").length ?? 0;
  const suggested = v?.rules.filter(r => r.status === "suggested").length ?? 0;
  const failing = (check?.result?.checks ?? []).filter(c => c.rows > 0 && c.criticality !== "warn").length;
  const weakest = (v?.dimensions ?? []).filter(d => d.score !== null).sort((x, y) => x.score! - y.score!)[0];
  return (
    <section className="card px-5 py-[18px]">
      <h2 className="m-0 mb-3.5 text-base font-semibold">Data quality</h2>
      <div className="flex items-center gap-[18px]">
        <ScoreRing score={v?.score} size={80} label={v?.rules.length ? "Not run yet" : "No checks yet"} />
        <div className="min-w-0 text-[13px] leading-normal text-slate-700">
          {!v ? <span className="text-muted">Loading…</span> : check && check.score !== null ? <>
            <div className="font-semibold text-slate-900">{pct(check.score)} of rows pass</div>
            {failing ? `${pl(failing, "check")} found problems` : `All ${pl(on, "check")} passed`} · {ago(check.finished_at)}
            {weakest && weakest.score! < 100 && <div className="mt-0.5">Weakest: {weakest.label} {weakest.exact ? "" : "up to "}{pct(weakest.score!)}</div>}
            {v.history.length > 1 && <div className="mt-1.5"><TrendLine values={v.history} /></div>}
          </> : <>
            <div className="font-semibold text-slate-900">{v.rules.length ? "Not run yet" : "No checks yet"}</div>
            {suggested ? `${pl(suggested, "suggestion")} from DQX to review.` : on ? `${pl(on, "check")} ready to run.` : "DQX can suggest checks from the data."}
          </>}
        </div>
      </div>
      <button type="button" className="btn btn-secondary mt-4 w-full" onClick={onOpen}>{v?.rules.length ? "See checks" : "Set up checks"}</button>
    </section>
  );
}
