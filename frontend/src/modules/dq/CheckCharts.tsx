import { useState } from "react";
import { ago, pl } from "../../lib/format";
import { pct } from "../../ui/Quality";

// The bar graphs of the Data quality tab. Colours are CatOS's status colours, always with words beside them.

export type Outcome = "failing" | "warning" | "passed" | "none";
export const OUTCOME: Record<Outcome, { label: string; fill: string; text: string }> = {
  failing: { label: "Failing", fill: "#C2413A", text: "#9B2C25" },
  warning: { label: "Warnings", fill: "#C98A1B", text: "#7A5208" },
  passed: { label: "Passed", fill: "#3F7D3A", text: "#2F5F2B" },
  none: { label: "No result", fill: "#98A2B3", text: "#475467" },
};
const ORDER: Outcome[] = ["failing", "warning", "passed", "none"];

/** How the last run went: one bar split by outcome. The names below it filter the list of checks. */
export function OutcomeBar({ counts, picked, onPick }: { counts: Record<Outcome, number>; picked: Outcome | null; onPick: (o: Outcome | null) => void }) {
  const total = ORDER.reduce((n, o) => n + counts[o], 0);
  const there = ORDER.filter(o => counts[o] > 0);
  return (
    <div>
      <div aria-hidden="true" className="flex h-3.5 gap-0.5 overflow-hidden rounded-[4px]">
        {there.map(o => <span key={o} title={`${OUTCOME[o].label}: ${counts[o]} of ${total}`} className="h-full min-w-1.5 transition-opacity duration-150"
          style={{ flexGrow: counts[o], background: OUTCOME[o].fill, opacity: picked && picked !== o ? 0.3 : 1 }} />)}
      </div>
      <div role="group" aria-label="Show checks by result" className="mt-3 flex flex-wrap gap-2">
        {there.map(o => <button key={o} type="button" aria-pressed={picked === o} onClick={() => onPick(picked === o ? null : o)}
          className={`flex min-h-8 cursor-pointer items-center gap-2 rounded-lg border px-2.5 text-[13px] ${picked === o ? "border-brand bg-brand-soft font-semibold text-slate-900" : "border-slate-200 bg-white text-slate-800 hover:border-slate-500"}`}>
          <span aria-hidden="true" className="h-2.5 w-2.5 rounded-[3px]" style={{ background: OUTCOME[o].fill }} />{OUTCOME[o].label}<b className="tabular-nums">{counts[o]}</b></button>)}
      </div>
    </div>
  );
}

export interface RunBar { id: number; at: string | null; rows: number; failed: number; warned: number }

/** Share of rows with a problem in each run, oldest left: errors at the bottom, rows with only a warning above. */
export function RunBars({ runs, label, empty }: { runs: RunBar[]; label: string; empty: string }) {
  const [on, setOn] = useState<number | null>(null);
  const list = runs.slice(0, 14).reverse();
  if (!list.length) return <p className="hint m-0">{empty}</p>;
  const share = (n: number, r: RunBar) => r.rows ? Math.min(100, 100 * n / r.rows) : 0;
  const top = Math.max(...list.map(r => share(r.failed + r.warned, r)));
  const max = [1, 2, 5, 10, 20, 50, 100].find(x => x >= top) ?? 100;
  const say = (r: RunBar) => `${pl(r.failed, "row")} failed${r.warned ? `, ${r.warned.toLocaleString()} with only a warning` : ""}, of ${r.rows.toLocaleString()} (${pct(share(r.failed + r.warned, r))})`;
  const shown = list.find(r => r.id === on) ?? list[list.length - 1];
  const H = 88;
  return (
    <figure className="m-0 min-w-0" aria-label={label}>
      <div className="flex gap-2">
        <div aria-hidden="true" className="flex w-9 shrink-0 flex-col justify-between text-right text-[11px] leading-none text-muted tabular-nums" style={{ height: H }}><span>{max}%</span><span>0%</span></div>
        <ul className="m-0 flex min-w-0 flex-1 list-none items-end gap-0.5 border-t border-b border-t-slate-100 border-b-slate-300 p-0" style={{ height: H }}>
          {list.map(r => {
            const f = share(r.failed, r) / max * (H - 4), w = share(r.warned, r) / max * (H - 4);
            return (
              <li key={r.id} className="flex h-full max-w-9 min-w-0 flex-1">
                <button type="button" aria-label={`${r.at ? new Date(r.at).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : "Run"}: ${say(r)}`}
                  onPointerEnter={() => setOn(r.id)} onPointerLeave={() => setOn(null)} onFocus={() => setOn(r.id)} onBlur={() => setOn(null)}
                  className={`flex h-full w-full flex-col items-center justify-end gap-0.5 rounded-t border-0 p-0 ${shown.id === r.id ? "bg-slate-100" : "bg-transparent"}`}>
                  {w > 0 && <span className="w-3/5 max-w-[18px] rounded-t-[4px]" style={{ height: Math.max(w, 2), background: OUTCOME.warning.fill }} />}
                  {f > 0 && <span className={`w-3/5 max-w-[18px] ${w > 0 ? "" : "rounded-t-[4px]"}`} style={{ height: Math.max(f, 2), background: OUTCOME.failing.fill }} />}
                  {f + w === 0 && <span className="h-[3px] w-3/5 max-w-[18px]" style={{ background: OUTCOME.passed.fill }} />}
                </button>
              </li>);
          })}
        </ul>
      </div>
      <figcaption className="mt-2 pl-11 text-[12.5px] leading-snug text-slate-700"><b className="font-semibold">{shown.at ? ago(shown.at) : "Run"}</b>: {say(shown)}</figcaption>
    </figure>
  );
}

/** The share of rows that pass one check. */
export function PassBar({ rows, broke, outcome }: { rows: number; broke: number; outcome: Outcome }) {
  const ok = rows ? Math.max(0, 100 * (rows - broke) / rows) : 100;
  // never round a check that found something up to 100%
  const text = broke && ok > 99.9 ? ">99.9%" : pct(Math.floor(ok * 10) / 10);
  return (
    <span className="flex items-center gap-2.5" title={`${(rows - broke).toLocaleString()} of ${rows.toLocaleString()} rows pass`}>
      <span aria-hidden="true" className="flex h-2 flex-1 gap-0.5 overflow-hidden rounded-[4px] bg-slate-200">
        <span className="h-full" style={{ width: `${ok}%`, background: OUTCOME.passed.fill }} />
        {broke > 0 && <span className="h-full min-w-1 flex-1" style={{ background: OUTCOME[outcome].fill }} />}</span>
      <span className="w-14 text-right text-[13px] font-semibold tabular-nums text-slate-900">{text}</span></span>
  );
}
