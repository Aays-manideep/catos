import type { ReactNode } from "react";
import { platform } from "../lib/format";
import { usePrefs } from "../lib/prefs";
import { Constellation, type Hub } from "./Constellation";
import type { ReviewStatus, RunStatus } from "../lib/types";

// Small shared pieces of the design.

export type Tone = "ok" | "run" | "bad" | "wait" | "idle";
const TONE: Record<Tone, string> = {
  ok: "bg-emerald-50 text-emerald-800 ring-1 ring-emerald-700/25", run: "bg-sky-100 text-sky-800", bad: "bg-red-100 text-red-800",
  wait: "bg-amber-100 text-amber-800", idle: "bg-slate-100 text-slate-600",
};
/** Rounded status with a dot: Healthy, Scanning, Failed... */
export const Status = ({ tone, children }: { tone: Tone; children: ReactNode }) =>
  <span className={`status ${TONE[tone]}`}>{children}</span>;

export function RunStatusPill({ status }: { status: RunStatus | null }) {
  if (status === "running") return <Status tone="run">Scanning</Status>;
  if (status === "success") return <Status tone="ok">Succeeded</Status>;
  if (status === "failed") return <Status tone="bad">Failed</Status>;
  return <Status tone="idle">Not scanned</Status>;
}
const REVIEW: Record<ReviewStatus, [Tone, string] | null> = {
  pending: ["wait", "Waiting for review"], verified: ["ok", "Verified"], rejected: ["idle", "Rejected"],
  superseded: ["idle", "Replaced by newer scan"], none: null,
};
export function ReviewPill({ status }: { status: ReviewStatus }) {
  const r = REVIEW[status];
  return r ? <Status tone={r[0]}>{r[1]}</Status> : null;
}

/** The coloured two-letter square for a platform (UC, SF, BQ...). */
export const PlatformTile = ({ type, size = 38 }: { type: string; size?: number }) => {
  const p = platform(type);
  return <span className={`grid shrink-0 place-items-center rounded-[10px] text-xs font-bold ${p.tile}`}
               style={{ width: size, height: size }} aria-hidden="true">{p.abbr}</span>;
};

// unnamed hubs for page headers: the band is decoration, the page's own title says where you are
const BAND_HUBS: Hub[] = [5, 9, 6, 8, 4].map(weight => ({ label: "", weight }));

/** Page title + one-line description + buttons on the right, on a dark band with a small constellation (like Home). */
export const PageHeader = ({ title, hint, children }: { title: string; hint?: ReactNode; children?: ReactNode }) => {
  const [prefs] = usePrefs();
  return (
    <div className={`page-band hero-band ${prefs.motion ? "" : "still"} relative isolate flex flex-wrap items-end justify-between gap-4 overflow-hidden rounded-2xl px-6 py-6 sm:px-7 sm:py-7`}>
      <Constellation hubs={BAND_HUBS} animate={prefs.motion} variant="band" />
      <div className="min-w-0 max-w-[640px]"><h1 className="m-0 text-[26px] leading-tight font-semibold tracking-tight text-[#F4F7F1]">{title}</h1>
        {hint && <p className="mt-1.5 mb-0 text-sm text-[#C9D2DE]">{hint}</p>}</div>
      {children && <div className="flex flex-wrap items-center gap-2.5">{children}</div>}
    </div>
  );
};

/** A card's heading row: title on the left, a link or button on the right. */
export const CardHead = ({ title, children }: { title: ReactNode; children?: ReactNode }) => (
  <div className="flex items-center justify-between gap-3 border-b border-line px-5 py-3.5">
    <h2 className="m-0 text-[15px] font-semibold">{title}</h2>{children}
  </div>
);

/** What a list shows when it's empty: what's missing and what to do. */
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => (
  <div className="px-6 py-10 text-center"><div className="text-sm font-semibold">{title}</div>
    {children && <div className="hint mx-auto mt-1 max-w-md">{children}</div>}</div>
);

/** On/off switch (role="switch"). */
export const Toggle = ({ on, label, disabled, onChange }: { on: boolean; label: string; disabled?: boolean; onChange?: (v: boolean) => void }) => (
  <button type="button" role="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => onChange?.(!on)}
          className={`relative h-7 w-12 shrink-0 cursor-pointer rounded-full border-0 p-0 transition-colors disabled:cursor-not-allowed ${on ? "bg-brand" : disabled ? "bg-slate-300" : "bg-field"} ${disabled ? "opacity-60" : ""}`}>
    <span className={`absolute top-[3px] h-[22px] w-[22px] rounded-full bg-white shadow transition-[left] ${on ? "left-[23px]" : "left-[3px]"}`} />
  </button>
);

/** A row of options where one is picked (the design's cadence picker). */
export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: [T, string][]; onChange: (v: T) => void; label: string;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-1 rounded-[10px] bg-slate-100 p-1">
      {options.map(([v, text]) => (
        <button key={v} type="button" aria-pressed={v === value} onClick={() => onChange(v)}
                className={`h-9 cursor-pointer rounded-lg border-0 px-3.5 text-[13px] ${v === value ? "bg-white font-semibold text-slate-900 shadow-sm" : "bg-transparent text-slate-700"}`}>
          {text}</button>
      ))}
    </div>
  );
}

/** Clickable column header. */
export const SortTh = ({ col, label, sort, className = "" }: {
  col: string; label: string; className?: string;
  sort: { by: (k: string) => void; ariaSort: (k: string) => "ascending" | "descending" | undefined };
}) => (
  <th aria-sort={sort.ariaSort(col)} className={className}>
    <button className="th-sort" type="button" onClick={() => sort.by(col)}>{label}</button>
  </th>
);

/** A small labelled filter dropdown with an "All" choice (0 or "" means no filter). */
export function FilterSelect<T extends string | number>({ id, label, value, options, onChange, disabled = false }: {
  id: string; label: string; value: T; options: [T, string][]; onChange: (v: T) => void; disabled?: boolean;
}) {
  const numeric = typeof value === "number";
  return (
    <div className="flex min-w-[140px] flex-[1_1_140px] flex-col gap-1">
      <label htmlFor={id} className="text-[12px] font-semibold text-slate-600">{label}</label>
      <select id={id} className="input h-9 py-0 text-[13px]" value={value} disabled={disabled || (!options.length && !value)}
              onChange={e => onChange((numeric ? Number(e.target.value) : e.target.value) as T)}>
        <option value={numeric ? 0 : ""}>All</option>
        {options.map(([v, l]) => <option key={String(v)} value={v}>{l}</option>)}
      </select>
    </div>
  );
}
