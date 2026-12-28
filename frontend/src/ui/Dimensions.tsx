import type { Dimension } from "../lib/types";
import { band, pct } from "./Quality";

/** The six data quality dimensions, in the order they're always shown. */
export const DIMENSIONS: { key: Dimension; label: string; question: string }[] = [
  { key: "completeness", label: "Completeness", question: "Is everything there?" },
  { key: "uniqueness", label: "Uniqueness", question: "Is anything duplicated?" },
  { key: "validity", label: "Validity", question: "Do values follow the allowed formats and ranges?" },
  { key: "accuracy", label: "Accuracy", question: "Do values match reality or a trusted source?" },
  { key: "consistency", label: "Consistency", question: "Does it agree with itself and with other tables?" },
  { key: "timeliness", label: "Timeliness", question: "Is it fresh enough?" },
];
export const dimensionLabel = (key: string | null | undefined) => DIMENSIONS.find(d => d.key === key)?.label ?? "Validity";

export interface DimensionRow {
  key: Dimension; score: number | null; exact?: boolean; note?: string;
}

/**
 * One bar per dimension. No score is shown as "Not measured" (never as 0% or 100%). An estimated score
 * (from an older run) says "up to": the worst single check is the fewest rows that can be failing.
 */
export function DimensionBars({ rows, compact = false }: { rows: DimensionRow[]; compact?: boolean }) {
  const by = new Map(rows.map(r => [r.key, r]));
  return (
    <ul className={`m-0 grid list-none gap-x-6 p-0 ${compact ? "gap-y-2.5" : "gap-y-3.5 sm:grid-cols-2"}`} aria-label="Score per quality dimension">
      {DIMENSIONS.map(d => {
        const r = by.get(d.key);
        const s = r?.score ?? null;
        const b = s === null ? null : band(s);
        return (
          <li key={d.key} className="min-w-0">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-[13.5px] font-semibold text-slate-900" title={d.question}>{d.label}</span>
              <span className="shrink-0 text-[13px] font-semibold tabular-nums" style={b ? { color: b.text } : undefined}>
                {s === null ? <span className="font-normal text-muted">{r?.note ?? "Not measured"}</span>
                  : <>{r?.exact === false && <span className="font-normal text-muted">up to </span>}{pct(s)}</>}
              </span>
            </div>
            <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
              {s !== null && <div className="h-full rounded-full" style={{ width: `${Math.max(s, 2)}%`, background: b!.ring }} />}
            </div>
            {!compact && <p className="m-0 mt-1 text-xs text-muted">{d.question}</p>}
          </li>
        );
      })}
    </ul>
  );
}
