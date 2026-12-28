import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, post } from "../../lib/api";
import { useCatalog } from "../../lib/queries";
import type { Dimension, TableDetail } from "../../lib/types";
import { DIMENSIONS, dimensionLabel } from "../../ui/Dimensions";
import { Drawer } from "../../ui/Drawer";
import { errorText } from "../../ui/Toast";

export interface ColumnChoice { name: string; type: string }

type Kind = "filled" | "unique" | "one_of" | "between" | "pattern" | "recent" | "compare" | "rule" | "combine" | "match";
type RowKind = "filled" | "one_of" | "between" | "pattern" | "recent" | "compare";
type Match = "condition" | "keys" | "rows" | "totals";
type Agg = "value" | "sum" | "count" | "min" | "max";
/** One condition of a rule over two tables: a column here against a column there (or its total per key). */
interface Cross { column: string; op: string; agg: Agg; ref: string; tol: string }
const AGGS: [Agg, string][] = [["value", "Its value"], ["sum", "Sum per key"], ["count", "Count per key"], ["min", "Lowest per key"], ["max", "Highest per key"]];
const AGG_WORDS: Record<Agg, string> = { value: "", sum: "sum of ", count: "count of ", min: "lowest ", max: "highest " };
/** One condition of a combined rule; only the fields of its kind are sent. */
interface Part { kind: RowKind; column: string; other: string; op: string; allowed: string; lo: string; hi: string; pattern: string; days: string }
const blank = (kind: RowKind = "filled"): Part => ({ kind, column: "", other: "", op: "<=", allowed: "", lo: "", hi: "", pattern: "", days: "1" });
const ROW_KINDS: [RowKind, string][] = [["filled", "is filled in"], ["one_of", "is one of"], ["between", "is between"],
  ["pattern", "matches a pattern"], ["recent", "is recent (days)"], ["compare", "compared with a column"]];
const MATCHES: { key: Match; label: string; help: string; dimension: Dimension }[] = [
  { key: "condition", label: "Columns agree across both tables", help: "Join the two tables on a key, then compare columns from both, e.g. order_total equals the sum of line_total per order_id.", dimension: "consistency" },
  { key: "keys", label: "Every key exists there", help: "Each value of the key here is found in the other table, e.g. every order's customer_id is in the customer master.", dimension: "consistency" },
  { key: "rows", label: "Row counts match", help: "This table has as many rows as the other one, within the difference you allow.", dimension: "completeness" },
  { key: "totals", label: "Totals match", help: "The sum of a column here equals the sum of a column there, e.g. order lines add up to the ledger.", dimension: "accuracy" },
];

/** What a person can check, grouped by the quality dimension it measures. "rule" lets them pick the dimension. */
const KINDS: { kind: Kind; dimension: Dimension | null; label: string; help: string }[] = [
  { kind: "filled", dimension: "completeness", label: "Filled in", help: "The column is never empty." },
  { kind: "unique", dimension: "uniqueness", label: "No duplicates", help: "No two rows share the same value (or the same combination of values)." },
  { kind: "one_of", dimension: "validity", label: "One of a list of values", help: "Only the values you list are allowed." },
  { kind: "between", dimension: "validity", label: "Between two numbers", help: "Numbers stay inside a lowest and highest value." },
  { kind: "pattern", dimension: "validity", label: "Matches a pattern", help: "Text follows a format, written as a regular expression." },
  { kind: "recent", dimension: "timeliness", label: "Recent enough", help: "A load or update date is no older than a number of days." },
  { kind: "compare", dimension: "consistency", label: "Compare two columns", help: "One column against another in the same row, e.g. ship date after order date." },
  { kind: "rule", dimension: null, label: "Your own rule", help: "A condition every row must meet, written in SQL. Use it for accuracy checks against known facts." },
  { kind: "combine", dimension: null, label: "Combine conditions", help: "Two to six conditions joined into one rule: all of them must hold, or any one is enough." },
  { kind: "match", dimension: null, label: "Compare with another table", help: "Check this table against a table in another schema of the same workspace: keys, row counts or totals." },
];
const OPERATORS: [string, string][] = [["<", "is before / less than"], ["<=", "is at most"], ["=", "equals"],
  [">=", "is at least"], [">", "is after / greater than"], ["<>", "differs from"]];
const isDate = (t: string) => /date|time/i.test(t);
const isNumber = (t: string) => /int|long|short|byte|decimal|double|float|numeric|number/i.test(t);

/**
 * "Add check": the four dimensions DQX's suggestions can't fill (uniqueness, timeliness, consistency,
 * accuracy) need someone who knows the data. Plain choices here; the server builds the DQX check.
 */
export function AddCheck({ open, onClose, tableId, columns, onAdded }: {
  open: boolean; onClose: () => void; tableId: number; columns: ColumnChoice[]; onAdded: (msg: string) => void;
}) {
  const [kind, setKind] = useState<Kind>("unique");
  const [column, setColumn] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [other, setOther] = useState("");
  const [op, setOp] = useState("<=");
  const [allowed, setAllowed] = useState("");
  const [lo, setLo] = useState("");
  const [hi, setHi] = useState("");
  const [pattern, setPattern] = useState("");
  const [days, setDays] = useState("1");
  const [expression, setExpression] = useState("");
  const [about, setAbout] = useState("");
  const [dimension, setDimension] = useState<Dimension>("accuracy");
  const [level, setLevel] = useState<"error" | "warn">("error");
  // combined rule
  const [parts, setParts] = useState<Part[]>([blank("filled"), blank("between")]);
  const [join, setJoin] = useState<"and" | "or">("and");
  const [combineDim, setCombineDim] = useState<Dimension | "">("");
  // against another table
  const [match, setMatch] = useState<Match>("condition");
  const [cross, setCross] = useState<Cross[]>([{ column: "", op: "=", agg: "value", ref: "", tol: "0" }]);
  const [crossJoin, setCrossJoin] = useState<"and" | "or">("and");
  const [missing, setMissing] = useState<"pass" | "fail">("pass");
  const setCrossAt = (i: number, change: Partial<Cross>) => setCross(cs => cs.map((c, j) => j === i ? { ...c, ...change } : c));
  const [refId, setRefId] = useState(0);
  const [refColumn, setRefColumn] = useState("");
  const [tolerance, setTolerance] = useState("0");
  const catalog = useCatalog("").data ?? [];
  const here = catalog.find(t => t.id === tableId);
  const others = catalog.filter(t => here && t.source_system_id === here.source_system_id && t.id !== tableId && t.asset_type !== "report")
    .sort((a, b) => a.full_name.localeCompare(b.full_name));
  const ref = useQuery({ queryKey: ["table", refId], queryFn: () => api<TableDetail>(`/api/catalog/tables/${refId}`), enabled: open && kind === "match" && refId > 0 });
  const refColumns = ref.data?.columns.map(c => ({ name: c.column_name, type: c.data_type })) ?? [];
  const refName = others.find(t => t.id === refId);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const spec = KINDS.find(k => k.kind === kind)!;
  const partDims = [...new Set(parts.map(p => p.kind === "filled" ? "completeness" : p.kind === "recent" ? "timeliness" : p.kind === "compare" ? "consistency" : "validity"))] as Dimension[];
  const dim = spec.dimension ?? (kind === "combine" ? (combineDim || (partDims.length === 1 ? partDims[0] : dimension))
    : kind === "match" ? MATCHES.find(m => m.key === match)!.dimension : dimension);
  // Sensible columns first: dates for "recent", numbers for "between"; every column stays available.
  const ordered = (prefer?: (t: string) => boolean) =>
    prefer ? [...columns.filter(c => prefer(c.type)), ...columns.filter(c => !prefer(c.type))] : columns;
  const colOptions = ordered(kind === "recent" ? isDate : kind === "between" ? isNumber : undefined);

  const reset = () => { setColumn(""); setPicked([]); setOther(""); setError(""); setRefColumn(""); setParts([blank("filled"), blank("between")]); };
  const partWords = (p: Part) => {
    const c = p.column || "…";
    switch (p.kind) {
      case "filled": return `${c} is filled in`;
      case "one_of": return `${c} is one of ${p.allowed.split(/[\n,]/).map(x => x.trim()).filter(Boolean).join(", ") || "…"}`;
      case "between": return `${c} is between ${p.lo || "…"} and ${p.hi || "…"}`;
      case "pattern": return `${c} matches ${p.pattern || "…"}`;
      case "recent": return `${c} is within ${p.days || "…"} days`;
      case "compare": return `${c} ${(OPERATORS.find(o => o[0] === p.op)?.[1] ?? p.op).split(" / ")[0]} ${p.other || "…"}`;
    }
  };
  const partBody = (p: Part): Record<string, unknown> => {
    const b: Record<string, unknown> = { kind: p.kind, column: p.column };
    if (p.kind === "one_of") b.allowed = p.allowed.split(/[\n,]/).map(x => x.trim()).filter(Boolean);
    if (p.kind === "between") { b.min_limit = p.lo === "" ? null : Number(p.lo); b.max_limit = p.hi === "" ? null : Number(p.hi); }
    if (p.kind === "pattern") b.pattern = p.pattern;
    if (p.kind === "recent") b.days = Number(p.days);
    if (p.kind === "compare") { b.other_column = p.other; b.operator = p.op; }
    return b;
  };
  const setPart = (i: number, change: Partial<Part>) => setParts(ps => ps.map((p, j) => j === i ? { ...p, ...change } : p));
  const shortRef = refName ? refName.full_name.split(".").slice(1).join(".") : "the other table";
  const close = () => { reset(); onClose(); };

  const words = (() => {
    const c = column || "…";
    switch (kind) {
      case "filled": return `${c} is filled in and not empty`;
      case "unique": return `${picked.length ? picked.join(" + ") : "…"} has no duplicates`;
      case "one_of": return `${c} is one of: ${allowed.split(/[\n,]/).map(s => s.trim()).filter(Boolean).join(", ") || "…"}`;
      case "between": return `${c} is between ${lo || "…"} and ${hi || "…"}`;
      case "pattern": return `${c} matches ${pattern || "…"}`;
      case "recent": return `${c} is within the last ${days || "…"} ${days === "1" ? "day" : "days"}`;
      case "compare": return `${c} ${(OPERATORS.find(o => o[0] === op)?.[1] ?? op).split(" / ")[0]} ${other || "…"}`;
      case "rule": return about || "…";
      case "combine": return about || parts.map(partWords).join(join === "and" ? " and " : " or ");
      case "match": return match === "condition"
        ? about || `${cross.map(c => `${c.column || "…"} ${(OPERATORS.find(o => o[0] === c.op)?.[1] ?? c.op).split(" / ")[0]} ${AGG_WORDS[c.agg]}${c.ref || "…"}${Number(c.tol) ? ` (within ${c.tol}%)` : ""}`).join(crossJoin === "and" ? " and " : " or ")} in ${shortRef}, matched on ${column || "…"} = ${refColumn || "…"}`
        : match === "keys" ? `every ${column || "…"} exists in ${shortRef} (${refColumn || "…"})`
        : match === "rows" ? `row count matches ${shortRef}${Number(tolerance) ? ` within ${tolerance}%` : ""}`
        : `total of ${column || "…"} matches total of ${refColumn || "…"} in ${shortRef}${Number(tolerance) ? ` within ${tolerance}%` : ""}`;
    }
  })();

  const save = async () => {
    setError("");
    const body: Record<string, unknown> = { kind, criticality: level };
    if (kind === "unique") body.columns = picked;
    else if (kind === "combine") { body.parts = parts.map(partBody); body.join = join; if (about.trim()) body.description = about.trim(); if (combineDim) body.dimension = combineDim; }
    else if (kind === "match") {
      Object.assign(body, { match, ref_table_id: refId || null, tolerance_pct: Number(tolerance) || 0 });
      if (match === "keys" || match === "condition") { body.columns = column ? [column] : []; body.ref_columns = refColumn ? [refColumn] : []; }
      if (match === "condition") {
        body.parts = cross.map(c => ({ column: c.column, operator: c.op, ref_column: c.ref, agg: c.agg, tolerance_pct: c.op === "=" ? Number(c.tol) || 0 : 0 }));
        body.join = crossJoin; body.missing = missing; body.tolerance_pct = null;
        if (about.trim()) body.description = about.trim();
      }
      if (match === "totals") { body.column = column; body.ref_column = refColumn; }
    }
    else if (kind !== "rule") body.column = column;
    if (kind === "one_of") body.allowed = allowed.split(/[\n,]/).map(s => s.trim()).filter(Boolean);
    if (kind === "between") { body.min_limit = lo === "" ? null : Number(lo); body.max_limit = hi === "" ? null : Number(hi); }
    if (kind === "pattern") body.pattern = pattern;
    if (kind === "recent") body.days = Number(days);
    if (kind === "compare") { body.other_column = other; body.operator = op; }
    if (kind === "rule") { body.expression = expression; body.description = about; body.dimension = dimension; }
    setBusy(true);
    try {
      await post(`/api/dq/tables/${tableId}/checks`, body);
      onAdded(`Check added: ${words}. Choose Check at rest to score it.`);
      close();
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };

  // A plain function, not a component: a component made inside this one would remount (and lose focus) on every keystroke.
  const columnSelect = (value: string, set: (v: string) => void, label: string, id: string, options = colOptions) => (
    <label className="flex min-w-0 flex-col gap-1.5" htmlFor={id}><span className="label">{label}</span>
      <select id={id} className="input" value={value} onChange={e => set(e.target.value)}>
        <option value="">Choose a column…</option>
        {options.map(c => <option key={c.name} value={c.name}>{c.name} ({c.type})</option>)}
      </select></label>
  );

  return (
    <Drawer center width={640} open={open} onClose={close} title="Add a check"
            sub="For rules only someone who knows the data can set: duplicates, freshness, comparisons and your own rules."
            foot={<>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={save}>{busy ? "Adding…" : "Add check"}</button>
              <button type="button" className="btn btn-ghost" onClick={close}>Cancel</button>
            </>}>
      <label className="flex flex-col gap-1.5" htmlFor="ac-kind"><span className="label">What to check</span>
        <select id="ac-kind" className="input" value={kind} onChange={e => { setKind(e.target.value as Kind); reset(); }}>
          {DIMENSIONS.map(d => {
            const inDim = KINDS.filter(k => k.dimension === d.key);
            return inDim.length ? <optgroup key={d.key} label={d.label}>
              {inDim.map(k => <option key={k.kind} value={k.kind}>{k.label}</option>)}</optgroup> : null;
          })}
          <optgroup label="Any dimension"><option value="rule">Your own rule</option></optgroup>
          <optgroup label="Custom rules"><option value="combine">Combine conditions</option><option value="match">Compare with another table</option></optgroup>
        </select>
        <span className="hint">{spec.help}{spec.dimension && <> Counts towards <b>{dimensionLabel(spec.dimension)}</b>.</>}</span></label>

      {kind === "unique" ? (
        <fieldset className="m-0 flex flex-col gap-1.5 border-0 p-0">
          <legend className="label mb-1.5">Columns that must not repeat</legend>
          <div className="flex max-h-48 flex-col gap-1 overflow-y-auto rounded-xl border border-slate-200 p-3">
            {columns.map(c => (
              <label key={c.name} className="flex cursor-pointer items-center gap-2 text-[13px]">
                <input type="checkbox" className="h-4 w-4 accent-brand" checked={picked.includes(c.name)}
                       onChange={e => setPicked(p => e.target.checked ? [...p, c.name] : p.filter(x => x !== c.name))} />
                <span className="mono">{c.name}</span> <span className="text-muted">({c.type})</span></label>
            ))}
          </div>
          <span className="hint">Pick one column for a single key, or several when only the combination must be unique.</span>
        </fieldset>
      ) : kind !== "rule" && kind !== "combine" && kind !== "match" && (
        columnSelect(column, setColumn,
                     kind === "recent" ? "Date or time column (when the row was loaded or changed)" : kind === "compare" ? "First column" : "Column", "ac-col")
      )}

      {kind === "one_of" && (
        <label className="flex flex-col gap-1.5" htmlFor="ac-allowed"><span className="label">Allowed values</span>
          <textarea id="ac-allowed" className="input min-h-[80px]" value={allowed} onChange={e => setAllowed(e.target.value)} />
          <span className="hint">One per line, or separated by commas.</span></label>
      )}
      {kind === "between" && (
        <div className="grid grid-cols-2 gap-3">
          <label className="flex flex-col gap-1.5" htmlFor="ac-lo"><span className="label">Lowest allowed</span>
            <input id="ac-lo" type="number" className="input" value={lo} onChange={e => setLo(e.target.value)} /></label>
          <label className="flex flex-col gap-1.5" htmlFor="ac-hi"><span className="label">Highest allowed</span>
            <input id="ac-hi" type="number" className="input" value={hi} onChange={e => setHi(e.target.value)} /></label>
        </div>
      )}
      {kind === "pattern" && (
        <label className="flex flex-col gap-1.5" htmlFor="ac-pattern"><span className="label">Pattern (regular expression)</span>
          <input id="ac-pattern" className="input mono" value={pattern} onChange={e => setPattern(e.target.value)} />
          <span className="hint">For example <span className="mono">^[A-Z]{"{2}"}[0-9]{"{6}"}$</span> for two capital letters then six digits.</span></label>
      )}
      {kind === "recent" && (
        <label className="flex flex-col gap-1.5" htmlFor="ac-days"><span className="label">No older than (days)</span>
          <input id="ac-days" type="number" min={1} max={3650} className="input w-32" value={days} onChange={e => setDays(e.target.value)} />
          <span className="hint">Every row's date must fall within this many days of the time the check runs.</span></label>
      )}
      {kind === "compare" && (
        <div className="grid gap-3 sm:grid-cols-[1fr_1fr]">
          <label className="flex flex-col gap-1.5" htmlFor="ac-op"><span className="label">Must be</span>
            <select id="ac-op" className="input" value={op} onChange={e => setOp(e.target.value)}>
              {OPERATORS.map(([o, w]) => <option key={o} value={o}>{w} ({o})</option>)}</select></label>
          {columnSelect(other, setOther, "Than / to column", "ac-other")}
        </div>
      )}
      {kind === "rule" && <>
        <label className="flex flex-col gap-1.5" htmlFor="ac-expr"><span className="label">Condition every row must meet (SQL)</span>
          <textarea id="ac-expr" className="input mono min-h-[80px] text-xs" spellCheck={false} value={expression} onChange={e => setExpression(e.target.value)} />
          <span className="hint">For example <span className="mono">amount = quantity * unit_price</span> or <span className="mono">country_code IN ('IN', 'AE')</span>. Rows where it isn't true fail.</span></label>
        <label className="flex flex-col gap-1.5" htmlFor="ac-about"><span className="label">What it checks, in words</span>
          <input id="ac-about" className="input" value={about} onChange={e => setAbout(e.target.value)} /></label>
        <label className="flex flex-col gap-1.5" htmlFor="ac-dim"><span className="label">Quality dimension</span>
          <select id="ac-dim" className="input" value={dimension} onChange={e => setDimension(e.target.value as Dimension)}>
            {DIMENSIONS.map(d => <option key={d.key} value={d.key}>{d.label}: {d.question}</option>)}</select></label>
      </>}

      {kind === "combine" && <>
        <fieldset className="m-0 flex flex-wrap items-center gap-4 border-0 p-0">
          <legend className="label mb-1.5">How the conditions join</legend>
          {([["and", "All of them must hold (and)"], ["or", "Any one is enough (or)"]] as const).map(([j, l]) => (
            <label key={j} className="flex cursor-pointer items-center gap-2 text-[13px]">
              <input type="radio" name="ac-join" className="h-4 w-4 accent-brand" checked={join === j} onChange={() => setJoin(j)} />{l}</label>))}
        </fieldset>
        <ol className="m-0 flex list-none flex-col gap-2.5 p-0" aria-label="Conditions">
          {parts.map((p, i) => (
            <li key={i} className="flex flex-col gap-2 rounded-xl border border-slate-200 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-600">{i === 0 ? "Condition 1" : `${join === "and" ? "And" : "Or"} condition ${i + 1}`}</span>
                {parts.length > 2 && <button type="button" className="btn btn-ghost btn-sm" onClick={() => setParts(ps => ps.filter((_, j) => j !== i))}>Remove</button>}
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {columnSelect(p.column, v => setPart(i, { column: v }), "Column", `ac-p${i}-col`, columns)}
                <label className="flex min-w-0 flex-col gap-1.5" htmlFor={`ac-p${i}-kind`}><span className="label">Must be</span>
                  <select id={`ac-p${i}-kind`} className="input" value={p.kind} onChange={e => setPart(i, { kind: e.target.value as RowKind })}>
                    {ROW_KINDS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
              </div>
              {p.kind === "one_of" && <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-allowed`}><span className="label">Allowed values, separated by commas</span>
                <input id={`ac-p${i}-allowed`} className="input" value={p.allowed} onChange={e => setPart(i, { allowed: e.target.value })} /></label>}
              {p.kind === "between" && <div className="grid grid-cols-2 gap-2">
                <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-lo`}><span className="label">Lowest</span>
                  <input id={`ac-p${i}-lo`} type="number" className="input" value={p.lo} onChange={e => setPart(i, { lo: e.target.value })} /></label>
                <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-hi`}><span className="label">Highest</span>
                  <input id={`ac-p${i}-hi`} type="number" className="input" value={p.hi} onChange={e => setPart(i, { hi: e.target.value })} /></label></div>}
              {p.kind === "pattern" && <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-pat`}><span className="label">Pattern (regular expression)</span>
                <input id={`ac-p${i}-pat`} className="input mono" value={p.pattern} onChange={e => setPart(i, { pattern: e.target.value })} /></label>}
              {p.kind === "recent" && <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-days`}><span className="label">No older than (days)</span>
                <input id={`ac-p${i}-days`} type="number" min={1} max={3650} className="input w-32" value={p.days} onChange={e => setPart(i, { days: e.target.value })} /></label>}
              {p.kind === "compare" && <div className="grid gap-2 sm:grid-cols-2">
                <label className="flex flex-col gap-1.5" htmlFor={`ac-p${i}-op`}><span className="label">How</span>
                  <select id={`ac-p${i}-op`} className="input" value={p.op} onChange={e => setPart(i, { op: e.target.value })}>
                    {OPERATORS.map(([o, w]) => <option key={o} value={o}>{w} ({o})</option>)}</select></label>
                {columnSelect(p.other, v => setPart(i, { other: v }), "Than / to column", `ac-p${i}-other`, columns)}</div>}
            </li>))}
        </ol>
        {parts.length < 6 && <button type="button" className="btn btn-outline btn-sm self-start" onClick={() => setParts(ps => [...ps, blank()])}>Add a condition</button>}
        <label className="flex flex-col gap-1.5" htmlFor="ac-cdim"><span className="label">Quality dimension</span>
          <select id="ac-cdim" className="input" value={combineDim} onChange={e => setCombineDim(e.target.value as Dimension | "")}>
            <option value="">{partDims.length === 1 ? `Same as the conditions (${dimensionLabel(partDims[0])})` : "Choose one…"}</option>
            {DIMENSIONS.map(d => <option key={d.key} value={d.key}>{d.label}: {d.question}</option>)}</select></label>
        <label className="flex flex-col gap-1.5" htmlFor="ac-cabout"><span className="label">What it checks, in words (optional)</span>
          <input id="ac-cabout" className="input" value={about} onChange={e => setAbout(e.target.value)} placeholder="Shown when a row fails" /></label>
      </>}

      {kind === "match" && <>
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="label mb-1.5">What to compare</legend>
          {MATCHES.map(m => (
            <label key={m.key} className={`flex cursor-pointer items-start gap-2.5 rounded-xl border px-3 py-2.5 text-[13px] ${match === m.key ? "border-brand bg-brand-soft/50" : "border-slate-200"}`}>
              <input type="radio" name="ac-match" className="mt-0.5 h-4 w-4 accent-brand" checked={match === m.key}
                     onChange={() => { setMatch(m.key); setLevel(m.key === "keys" || m.key === "condition" ? "error" : "warn"); }} />
              <span><b className="font-semibold">{m.label}</b><span className="block text-slate-600">{m.help}</span></span></label>))}
        </fieldset>
        <label className="flex flex-col gap-1.5" htmlFor="ac-ref"><span className="label">The other table</span>
          <select id="ac-ref" className="input" value={refId} onChange={e => { setRefId(Number(e.target.value)); setRefColumn(""); }}>
            <option value={0}>Choose a table…</option>
            {[...new Set(others.map(t => `${t.container}.${t.schema_name}`))].map(schema => (
              <optgroup key={schema} label={schema}>
                {others.filter(t => `${t.container}.${t.schema_name}` === schema).map(t => <option key={t.id} value={t.id}>{t.table_name}</option>)}
              </optgroup>))}
          </select>
          <span className="hint">Any schema of the same workspace, so one Databricks run can read both.</span></label>
        {match !== "rows" && (
          <div className="grid gap-3 sm:grid-cols-2">
            {columnSelect(column, setColumn, match === "totals" ? "Column to total here" : "Key column here", "ac-mcol", match === "totals" ? ordered(isNumber) : columns)}
            {columnSelect(refColumn, setRefColumn, match === "totals" ? "Column to total there" : "Matching key column there", "ac-mref",
                          match === "totals" ? [...refColumns.filter(c => isNumber(c.type)), ...refColumns.filter(c => !isNumber(c.type))] : refColumns)}
          </div>)}
        {match === "condition" && <>
          <ol className="m-0 flex list-none flex-col gap-2.5 p-0" aria-label="Conditions across both tables">
            {cross.map((c, i) => (
              <li key={i} className="flex flex-col gap-2 rounded-xl border border-slate-200 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-slate-600">{i === 0 ? "Condition 1" : `${crossJoin === "and" ? "And" : "Or"} condition ${i + 1}`}</span>
                  {cross.length > 1 && <button type="button" className="btn btn-ghost btn-sm" onClick={() => setCross(cs => cs.filter((_, j) => j !== i))}>Remove</button>}
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {columnSelect(c.column, v => setCrossAt(i, { column: v }), "Column here", `ac-x${i}-col`, columns)}
                  <label className="flex min-w-0 flex-col gap-1.5" htmlFor={`ac-x${i}-op`}><span className="label">Must be</span>
                    <select id={`ac-x${i}-op`} className="input" value={c.op} onChange={e => setCrossAt(i, { op: e.target.value })}>
                      {OPERATORS.map(([o, w]) => <option key={o} value={o}>{w} ({o})</option>)}</select></label>
                  <label className="flex min-w-0 flex-col gap-1.5" htmlFor={`ac-x${i}-agg`}><span className="label">Of the other table, take</span>
                    <select id={`ac-x${i}-agg`} className="input" value={c.agg} onChange={e => setCrossAt(i, { agg: e.target.value as Agg })}>
                      {AGGS.map(([a, w]) => <option key={a} value={a}>{w}</option>)}</select></label>
                  {columnSelect(c.ref, v => setCrossAt(i, { ref: v }), "Column there", `ac-x${i}-ref`,
                                c.agg === "sum" ? refColumns.filter(x => isNumber(x.type)) : refColumns)}
                </div>
                {c.op === "=" && (columns.find(x => x.name === c.column) ? isNumber(columns.find(x => x.name === c.column)!.type) : true) && (
                  <label className="flex flex-col gap-1.5" htmlFor={`ac-x${i}-tol`}><span className="label">Allowed difference (%)</span>
                    <input id={`ac-x${i}-tol`} type="number" min={0} max={100} step="0.1" className="input w-32" value={c.tol} onChange={e => setCrossAt(i, { tol: e.target.value })} /></label>)}
              </li>))}
          </ol>
          {cross.length < 6 && <button type="button" className="btn btn-outline btn-sm self-start"
                                       onClick={() => setCross(cs => [...cs, { column: "", op: "=", agg: "value", ref: "", tol: "0" }])}>Add a condition</button>}
          {cross.length > 1 && (
            <fieldset className="m-0 flex flex-wrap items-center gap-4 border-0 p-0">
              <legend className="label mb-1.5">How the conditions join</legend>
              {([["and", "All of them must hold (and)"], ["or", "Any one is enough (or)"]] as const).map(([j, l]) => (
                <label key={j} className="flex cursor-pointer items-center gap-2 text-[13px]">
                  <input type="radio" name="ac-xjoin" className="h-4 w-4 accent-brand" checked={crossJoin === j} onChange={() => setCrossJoin(j)} />{l}</label>))}
            </fieldset>)}
          <fieldset className="m-0 flex flex-wrap items-center gap-4 border-0 p-0">
            <legend className="label mb-1.5">Rows with no match in the other table</legend>
            {([["pass", "Pass (only matched rows are compared)"], ["fail", "Fail"]] as const).map(([m, l]) => (
              <label key={m} className="flex cursor-pointer items-center gap-2 text-[13px]">
                <input type="radio" name="ac-missing" className="h-4 w-4 accent-brand" checked={missing === m} onChange={() => setMissing(m)} />{l}</label>))}
          </fieldset>
          <p className="hint m-0">If the other table has several rows per key, use the sum, count, lowest or highest. "Its value" takes one row's value per key.</p>
          <label className="flex flex-col gap-1.5" htmlFor="ac-xabout"><span className="label">What it checks, in words (optional)</span>
            <input id="ac-xabout" className="input" value={about} onChange={e => setAbout(e.target.value)} placeholder="Shown when a row fails" /></label>
        </>}
        {(match === "rows" || match === "totals") && (
          <label className="flex flex-col gap-1.5" htmlFor="ac-tol"><span className="label">Allowed difference (%)</span>
            <input id="ac-tol" type="number" min={0} max={100} step="0.1" className="input w-32" value={tolerance} onChange={e => setTolerance(e.target.value)} />
            <span className="hint">0 means they must be exactly equal.</span></label>)}
        {(match === "rows" || match === "totals") && <p className="hint m-0">This checks the table as a whole. At the Error level, a mismatch fails every row (the way DQX treats table-wide checks), so it starts as a Warning.</p>}
      </>}

      <fieldset className="m-0 flex flex-wrap items-center gap-4 border-0 p-0">
        <legend className="label mb-1.5">Level</legend>
        {(["error", "warn"] as const).map(l => (
          <label key={l} className="flex cursor-pointer items-center gap-2 text-[13px]">
            <input type="radio" name="ac-level" className="h-4 w-4 accent-brand" checked={level === l} onChange={() => setLevel(l)} />
            {l === "error" ? "Error: counts against the score" : "Warning: reported only"}</label>
        ))}
      </fieldset>

      <p className="m-0 rounded-xl bg-slate-50 px-4 py-3 text-[13px] text-slate-700" aria-live="polite">
        <b>{dimensionLabel(dim)}:</b> {words}</p>
      {error && <p className="m-0 text-[13px] text-red-800" role="alert">{error}</p>}
    </Drawer>
  );
}
