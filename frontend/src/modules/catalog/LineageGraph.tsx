import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router";
import type { TableDetail } from "../../lib/types";

/**
 * The part of the table names that every name shares, cut back to a "_" or "." so words stay whole.
 * Lineage neighbours usually share one long prefix (sales_silver_...), which is what got cut off before.
 */
export function sharedPrefix(names: string[]): string {
  if (names.length < 2) return "";
  let p = names[0];
  for (const n of names) while (!n.startsWith(p)) p = p.slice(0, -1);
  const cut = Math.max(p.lastIndexOf("_"), p.lastIndexOf("."));
  p = cut >= 0 ? p.slice(0, cut + 1) : "";
  return p.length >= 4 && names.every(n => n.length > p.length) ? p : "";
}

/** A table name that may break onto the next line only after "_" or ".", never inside a word. */
function Wrap({ name }: { name: string }) {
  return <>{name.split(/(?<=[_.])/).map((part, i) => <span key={i}>{i > 0 && <wbr />}{part}</span>)}</>;
}

interface Edge { key: string; d: string; side: "up" | "down" }

/**
 * Lineage as a small flow: the tables this one comes from, this table, and the tables it feeds.
 * Curves join each neighbour to this table and light moves along them in the direction the data flows.
 * Pointing at (or tabbing to) a neighbour lights up its path. The curves are measured from the boxes, so they
 * follow whatever the layout does: side by side on the wide Lineage tab, stacked in the narrow side card and on phones.
 */
export function LineageCard({ t, upstream, downstream, wide = false }: { t: TableDetail; upstream: string[]; downstream: string[]; wide?: boolean }) {
  const short = (n: string) => n.split(".").pop() ?? n;
  const prefix = sharedPrefix([t.table_name, ...upstream.map(short), ...downstream.map(short)]);
  const max = wide ? 8 : 4;
  const up = upstream.slice(0, max), down = downstream.slice(0, max);
  const box = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState<Edge[]>([]);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [active, setActive] = useState<string | null>(null);
  const names = [...up, ...down].join("|");

  useLayoutEffect(() => {
    const root = box.current;
    if (!root) return;
    const measure = () => {
      const base = root.getBoundingClientRect();
      const centre = root.querySelector<HTMLElement>("[data-node='this']")?.getBoundingClientRect();
      if (!centre) return;
      const rel = (r: DOMRect) => ({ l: r.left - base.left, r: r.right - base.left, t: r.top - base.top, b: r.bottom - base.top,
                                     cx: r.left - base.left + r.width / 2, cy: r.top - base.top + r.height / 2 });
      const c = rel(centre);
      const curve = (x1: number, y1: number, x2: number, y2: number, across: boolean) => across
        ? `M${x1} ${y1} C${(x1 + x2) / 2} ${y1} ${(x1 + x2) / 2} ${y2} ${x2} ${y2}`
        : `M${x1} ${y1} C${x1} ${(y1 + y2) / 2} ${x2} ${(y1 + y2) / 2} ${x2} ${y2}`;
      const next: Edge[] = [];
      root.querySelectorAll<HTMLElement>("[data-node]").forEach(el => {
        const side = el.dataset.side as "up" | "down" | undefined;
        if (!side) return;
        const n = rel(el.getBoundingClientRect());
        const d = side === "up"
          ? (n.r <= c.l - 8 ? curve(n.r, n.cy, c.l, c.cy, true) : curve(n.cx, n.b, c.cx, c.t, false))
          : (n.l >= c.r + 8 ? curve(c.r, c.cy, n.l, n.cy, true) : curve(c.cx, c.b, n.cx, n.t, false));
        next.push({ key: `${side}:${el.dataset.node}`, d, side });
      });
      setEdges(next);
      setSize({ w: base.width, h: base.height });
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(root);
    return () => ro.disconnect();
  }, [names, wide, prefix]);

  // plain functions, not components: a component made inside this one would remount on every hover and lose keyboard focus
  const node = (name: string, side: "up" | "down") => {
    const parts = name.split(".");
    const table = parts.pop() ?? name;
    const key = `${side}:${name}`;
    const on = active === key;
    return (
      <Link key={name} to={`/catalog?q=${encodeURIComponent(table)}`} title={name} data-node={name} data-side={side}
            onPointerEnter={() => setActive(key)} onPointerLeave={() => setActive(null)} onFocus={() => setActive(key)} onBlur={() => setActive(null)}
            className={`lineage-node relative block min-w-0 rounded-lg border bg-white px-2.5 py-2 text-inherit no-underline ${on ? "border-brand shadow-[0_6px_18px_-10px_rgb(56_70_96_/_.6)]" : "border-slate-200"}`}>
        <div className="mono clamp-2 font-semibold break-words text-slate-900">{prefix && <span aria-hidden="true" className="text-slate-500">…</span>}
          <span className="sr-only">{prefix}</span><Wrap name={table.slice(prefix.length)} /></div>
        <div className="truncate text-muted">{parts.join(".")}</div>
      </Link>
    );
  };
  const column = (list: string[], all: string[], side: "up" | "down", label: string) => (
    <div className="flex min-w-0 flex-col gap-2">
      <h3 className="m-0 text-xs font-semibold text-slate-700">{label}</h3>
      {list.map(n => node(n, side))}
      {all.length > list.length && <div className="text-muted">+{all.length - list.length} more</div>}
    </div>
  );

  return (
    <section className="card px-5 py-[18px]">
      <h2 className="m-0 mb-3.5 text-base font-semibold">Lineage</h2>
      {!upstream.length && !downstream.length ? (
        <p className="hint m-0">No lineage recorded for this table yet. Lineage appears after a table is built from another one (CREATE TABLE AS, INSERT ... SELECT) and the source is rescanned and approved.</p>
      ) : (
        <div className="text-xs">
          {prefix && <p className="m-0 mb-3 text-muted">Names below drop the shared start <span className="mono text-slate-700">{prefix}</span></p>}
          <div ref={box} className={`lineage relative isolate ${wide ? "grid gap-y-8 lg:grid-cols-[1fr_1fr_1fr] lg:items-center lg:gap-x-16" : "flex flex-col gap-6"}`}>
            {/* the curves, drawn from the boxes' measured positions (decoration: the columns already say which way data goes) */}
            <svg aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 overflow-visible" width={size.w} height={size.h}>
              {edges.map(e => {
                const dim = active !== null && active !== e.key, on = active === e.key;
                return (
                  <g key={e.key} className="lineage-edge" style={{ opacity: dim ? 0.25 : 1 }}>
                    <path d={e.d} fill="none" stroke={on ? "#384660" : "#B9C6AE"} strokeWidth={on ? 2.5 : 1.5} />
                    <path d={e.d} fill="none" stroke={on ? "#5E9C3A" : "#77A651"} strokeWidth={on ? 2.5 : 1.75} strokeLinecap="round"
                          className="lineage-flow" strokeDasharray="2 10" />
                  </g>
                );
              })}
            </svg>
            {/* a spark travelling each curve, upstream → this table → downstream */}
            {edges.map((e, i) => (
              <span key={`dot-${e.key}`} aria-hidden="true" className={`lineage-dot ${active === e.key ? "on" : ""}`}
                    style={{ offsetPath: `path("${e.d}")`, animationDelay: `${(e.side === "up" ? 0 : 1.2) + (i % 4) * 0.35}s`,
                             filter: active !== null && active !== e.key ? "opacity(.2)" : undefined }} />
            ))}
            {up.length > 0 ? column(up, upstream, "up", "Comes from") : wide && <div className="max-lg:hidden" />}
            <div data-node="this" className="lineage-this self-center rounded-xl border-2 border-brand bg-brand-soft px-3 py-2.5 text-center">
              <div className="mono font-bold break-words text-slate-900"><Wrap name={t.table_name} /></div>
              <div className="text-brand">this table</div>
            </div>
            {down.length > 0 && column(down, downstream, "down", "Feeds into")}
          </div>
        </div>
      )}
    </section>
  );
}
