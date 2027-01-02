import { useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, post } from "../../lib/api";
import { ago, pl } from "../../lib/format";
import type { ColumnLineage as Lineage, ColumnLink, TableDetail } from "../../lib/types";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

const short = (n: string) => n.split(".").pop() ?? n;
const MAP_LIMIT = 80;      // more links than this and a list reads better than a web of lines

/**
 * Column-level lineage: which columns each column comes from and which it feeds, read from Databricks on request and kept.
 * `wide` (the Lineage tab) draws it as a map on large screens, with the same links as a list; elsewhere only the list.
 */
export function ColumnLineageCard({ t, wide = false }: { t: TableDetail; wide?: boolean }) {
  const toast = useToast();
  const qc = useQueryClient();
  const key = ["column-lineage", t.id];
  const q = useQuery({ queryKey: key, queryFn: () => api<Lineage>(`/api/catalog/tables/${t.id}/column-lineage`) });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [view, setView] = useState<"map" | "list">("map");
  const id = useId();
  const a = q.data;
  const read = async () => {
    setBusy(true); setError("");
    try {
      qc.setQueryData(key, await post<Lineage>(`/api/catalog/tables/${t.id}/column-lineage`));
      toast("Column lineage read from Databricks.");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  const links = a ? a.upstream.length + a.downstream.length : 0;
  const canMap = wide && links > 0 && links <= MAP_LIMIT;
  return (
    <section className="card px-5 py-[18px]" aria-labelledby={id}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-[620px] min-w-0">
          <h2 id={id} className="m-0 text-base font-semibold">Column lineage</h2>
          <p className="hint m-0 mt-1">{a?.read_at ? `${pl(links, "link")} between columns. Read ${ago(a.read_at)}${a.read_by ? ` by ${a.read_by}` : ""}, last ${a.days} days.`
            : "Which columns each column here comes from, and which columns it feeds."}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {canMap && <div role="group" aria-label="Show column lineage as" className="flex gap-1 rounded-lg bg-slate-100 p-1 max-lg:hidden">
            {(["map", "list"] as const).map(x => <button key={x} type="button" aria-pressed={view === x} onClick={() => setView(x)}
              className={`min-h-8 rounded-md border-0 px-3 text-[13px] font-medium ${view === x ? "bg-white text-slate-900 shadow-sm" : "bg-transparent text-slate-700"}`}>{x === "map" ? "Map" : "List"}</button>)}</div>}
          {a?.supported && a.can_read && <button type="button" className="btn btn-outline btn-sm" disabled={busy} onClick={read}>
            <Icon.history size={15} />{busy ? "Reading…" : a.read_at ? "Read again" : "Read from Databricks"}</button>}
        </div>
      </div>
      {error && <p role="alert" className="m-0 mt-3 rounded-lg bg-red-50 px-3 py-2 text-[13.5px] font-medium text-red-900">{error}</p>}
      {!a ? <p className="m-0 mt-4 text-[13.5px] text-muted">{q.error ? q.error.message : "Loading…"}</p>
        : !a.supported ? <p className="m-0 mt-4 text-[13.5px] text-slate-700">Databricks records which column fed which, so this is shown for Databricks (Unity Catalog) tables.</p>
        : !a.read_at ? <p className="m-0 mt-4 rounded-xl bg-slate-50 px-4 py-3 text-[13.5px] text-slate-700">Not read yet. {a.can_read
            ? "Read it once and it's kept here until someone reads it again."
            : "This table's owners, its data products' owners and stewards, or an admin can read it from Databricks."}</p>
        : !links ? <p className="m-0 mt-4 rounded-xl bg-slate-50 px-4 py-3 text-[13.5px] text-slate-700">Databricks has no column links for this table in the last {a.days} days. They appear after a query or job builds one table from another.</p>
        : <>
          {canMap && view === "map" && <div className="max-lg:hidden"><Map t={t} a={a} /></div>}
          <div className={canMap && view === "map" ? "lg:hidden" : ""}><List t={t} a={a} /></div>
          {a.truncated && <p className="hint m-0 mt-3">Databricks returned more links than CatOS keeps, so some are missing here.</p>}
        </>}
    </section>
  );
}

const inOrder = (t: TableDetail, a: Lineage) => {
  const used = new Set([...a.upstream, ...a.downstream].map(l => l.column));
  const known = t.columns.map(c => c.column_name).filter(c => used.has(c));
  return [...known, ...[...used].filter(c => !known.includes(c))];      // a column renamed since the last scan still shows
};

function Ref({ l }: { l: ColumnLink }) {
  const text = <><span className="text-slate-600">{short(l.table)}.</span><span className="font-semibold">{l.other_column}</span></>;
  return <li className="mono text-[12.5px] break-words" title={`${l.table}.${l.other_column}`}>{l.table_id ? <Link to={`/catalog/${l.table_id}?tab=lineage`} className="hit text-slate-900">{text}</Link> : text}</li>;
}

function List({ t, a }: { t: TableDetail; a: Lineage }) {
  const cell = (links: ColumnLink[], none: string) => links.length
    ? <ul className="m-0 flex list-none flex-col gap-1 p-0">{links.map(l => <Ref key={`${l.table}.${l.other_column}`} l={l} />)}</ul>
    : <span className="text-muted">{none}</span>;
  return (
    <div className="mt-4 overflow-x-auto" tabIndex={0} role="region" aria-label="Column lineage list">
      <table className="tbl min-w-[520px]">
        <caption className="sr-only">Columns of {t.table_name}, where each comes from and what it feeds</caption>
        <thead><tr><th>Comes from</th><th>Column here</th><th>Feeds</th></tr></thead>
        <tbody>{inOrder(t, a).map(c => (
          <tr key={c}>
            <td className="align-top">{cell(a.upstream.filter(l => l.column === c), "Nothing recorded")}</td>
            <td className="mono align-top text-[12.5px] font-semibold whitespace-nowrap">{c}</td>
            <td className="align-top">{cell(a.downstream.filter(l => l.column === c), "Nothing recorded")}</td>
          </tr>))}</tbody>
      </table>
    </div>
  );
}

interface Line { from: string; to: string; column: string; d: string }

/** Source columns → this table's columns → the columns they feed. Pointing at a column lights up everything joined to it. */
function Map({ t, a }: { t: TableDetail; a: Lineage }) {
  const box = useRef<HTMLDivElement>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [at, setAt] = useState<string | null>(null);
  const mine = useMemo(() => inOrder(t, a), [t, a]);
  const groups = (links: ColumnLink[]) => {
    const m: Record<string, { id: number | null; columns: string[] }> = {};
    for (const l of links) {
      const g = (m[l.table] ??= { id: l.table_id, columns: [] });
      if (!g.columns.includes(l.other_column)) g.columns.push(l.other_column);
    }
    return Object.entries(m);
  };
  const edges = useMemo(() => [
    ...a.upstream.map(l => ({ from: `u:${l.table}.${l.other_column}`, to: `c:${l.column}`, column: l.column })),
    ...a.downstream.map(l => ({ from: `c:${l.column}`, to: `d:${l.table}.${l.other_column}`, column: l.column })),
  ], [a]);

  useLayoutEffect(() => {
    const root = box.current;
    if (!root) return;
    const measure = () => {
      const base = root.getBoundingClientRect();
      const spot: Record<string, DOMRect> = {};
      root.querySelectorAll<HTMLElement>("[data-col]").forEach(el => { spot[el.dataset.col!] = el.getBoundingClientRect(); });
      setSize({ w: base.width, h: base.height });
      setLines(edges.flatMap(e => {
        const f = spot[e.from], g = spot[e.to];
        if (!f || !g) return [];
        const x1 = f.right - base.left, y1 = f.top + f.height / 2 - base.top, x2 = g.left - base.left, y2 = g.top + g.height / 2 - base.top, m = (x1 + x2) / 2;
        return [{ ...e, d: `M${x1} ${y1} C${m} ${y1} ${m} ${y2} ${x2} ${y2}` }];
      }));
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(root);
    return () => ro.disconnect();
  }, [edges]);

  // what is joined to the column pointed at: from a column here, both sides; from another table's column, through this table
  const touched = useMemo(() => {
    if (!at) return null;
    const cols = new Set(at.startsWith("c:") ? [at.slice(2)] : edges.filter(e => e.from === at || e.to === at).map(e => e.column));
    const whole = at.startsWith("c:");
    const used = edges.filter(e => whole ? cols.has(e.column) : e.from === at || e.to === at || (cols.has(e.column) && (at.startsWith("u:") ? e.from.startsWith("c:") : e.to.startsWith("c:"))));
    return { lines: new Set(used.map(e => `${e.from}>${e.to}`)), spots: new Set(used.flatMap(e => [e.from, e.to])) };
  }, [at, edges]);

  const col = (key: string, name: string, self = false) => {
    const lit = touched?.spots.has(key), dim = touched && !lit;
    return (
      <li key={key}><button type="button" data-col={key} onPointerEnter={() => setAt(key)} onPointerLeave={() => setAt(null)} onFocus={() => setAt(key)} onBlur={() => setAt(null)}
        onClick={() => setAt(key)} title={name}
        className={`mono block w-full truncate rounded-md border px-2.5 py-1 text-left text-[12.5px] transition-opacity duration-150 ${lit ? "border-brand bg-brand-soft font-semibold text-slate-900" : self ? "border-slate-300 bg-white text-slate-900" : "border-transparent bg-slate-50 text-slate-800"} ${dim ? "opacity-45" : ""}`}>{name}</button></li>);
  };
  const side = (links: ColumnLink[], p: "u" | "d", label: string, none: string) => (
    <div className="flex min-w-0 flex-col gap-3">
      <h3 className="m-0 text-xs font-semibold text-slate-700">{label}</h3>
      {groups(links).map(([table, g]) => (
        <div key={table} className="min-w-0 rounded-xl border border-slate-200 bg-white p-2">
          <div className="mono truncate px-1 pb-1.5 text-[12.5px] font-semibold" title={table}>{g.id ? <Link to={`/catalog/${g.id}?tab=lineage`}>{short(table)}</Link> : short(table)}</div>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">{g.columns.map(c => col(`${p}:${table}.${c}`, c))}</ul>
        </div>))}
      {!links.length && <p className="hint m-0">{none}</p>}
    </div>);
  return (
    <div ref={box} className="relative isolate mt-5 grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)] items-start gap-x-16">
      <svg aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 overflow-visible" width={size.w} height={size.h}>
        {lines.map(l => {
          const k = `${l.from}>${l.to}`, on = touched?.lines.has(k);
          return <path key={k} d={l.d} fill="none" stroke={on ? "#5E9C3A" : "#B9C6AE"} strokeWidth={on ? 2.5 : 1.5} style={{ opacity: touched && !on ? 0.25 : 1, transition: "opacity .15s ease" }} />;
        })}
      </svg>
      {side(a.upstream, "u", "Comes from", "No source columns recorded.")}
      <div className="flex min-w-0 flex-col gap-3">
        <h3 className="m-0 text-xs font-semibold text-slate-700">This table</h3>
        <div className="rounded-xl border-2 border-brand bg-brand-soft p-2">
          <div className="mono truncate px-1 pb-1.5 text-[12.5px] font-bold" title={t.full_name}>{t.table_name}</div>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">{mine.map(c => col(`c:${c}`, c, true))}</ul>
        </div>
      </div>
      {side(a.downstream, "d", "Feeds", "No columns fed from here recorded.")}
    </div>
  );
}
