import { useId, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useWaiting } from "../../app/Layout";
import { ago, pl } from "../../lib/format";
import { STATUS } from "../../lib/format";
import type { CatalogRow, DataProduct, DqOverviewRow, DqScore, DqStats } from "../../lib/types";
import { useCountUp, useMotion } from "../../ui/Quality";

/*
 * What fills Home around the search, all of it real: the constellation's hubs are the catalog's schemas (with
 * their size and quality, and their tables a point away), and glass panels show how complete the catalog is,
 * its data quality, what changed lately, the data products, and what's waiting for you.
 */

// system schemas every database has: not interesting enough to be a hub
const SYSTEM = new Set(["information_schema", "sys", "pg_catalog"]);
export const schemaOf = (t: CatalogRow) => t.full_name.split(".").slice(-2, -1)[0] || t.source_name;
/** A database's own system tables (information_schema...): left out of the sky and the panels. */
export const isSystem = (t: CatalogRow) => SYSTEM.has(schemaOf(t).toLowerCase());

export interface SkyHub { label: string; weight: number; tables: CatalogRow[]; score: number | null }

/** The biggest schemas (up to seven), each with its tables and its average DQ score where tables were checked. */
export function skyHubs(tables: CatalogRow[], scores: Record<string, DqScore>): SkyHub[] {
  const by = new Map<string, CatalogRow[]>();
  for (const t of tables) {
    const s = schemaOf(t);
    if (SYSTEM.has(s.toLowerCase())) continue;
    by.set(s, [...(by.get(s) ?? []), t]);
  }
  return [...by.entries()].sort((a, b) => b[1].length - a[1].length).slice(0, 7).map(([label, list]) => {
    const checked = list.map(t => scores[String(t.id)]?.score).filter((x): x is number => typeof x === "number");
    return { label, weight: list.length, tables: list, score: checked.length ? checked.reduce((a, b) => a + b, 0) / checked.length : null };
  });
}

const fmt = (n: number) => `${n === 100 ? 100 : Math.min(99, Math.round(n))}%`;

/**
 * A real link on each hub of the sky: its name, size and quality. Pointing at it (or tabbing to it) opens a small
 * card with its most recently changed tables; Escape closes it.
 */
export function HubMarkers({ hubs, at, stats }: { hubs: SkyHub[]; at: { x: number; y: number }[]; stats: Record<string, DqStats> }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="pointer-events-none absolute inset-0 max-sm:hidden">
      {hubs.map((h, i) => {
        const p = at[i];
        if (!p || p.x < 0 || !h.label) return null;
        const below = p.y < 320;
        const room = typeof document === "undefined" ? 1440 : document.documentElement.clientWidth;
        const shift = p.x < 145 ? 145 - p.x : p.x > room - 145 ? room - 145 - p.x : 0;   // the card is 250 px wide
        const top = [...h.tables].sort((a, b) => (stats[String(b.id)]?.last_modified ?? b.scanned_at).localeCompare(stats[String(a.id)]?.last_modified ?? a.scanned_at)).slice(0, 4);
        const q = `/catalog?q=${encodeURIComponent(h.label)}`;
        return (
          <div key={h.label} className="sky-hub pointer-events-auto absolute" style={{ left: p.x, top: p.y, zIndex: open === i ? 5 : 1 }}
               onPointerEnter={() => setOpen(i)} onPointerLeave={() => setOpen(o => o === i ? null : o)}
               onFocus={() => setOpen(i)} onBlur={(e: { currentTarget: HTMLElement; relatedTarget: EventTarget | null }) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOpen(o => o === i ? null : o); }}
               onKeyDown={(e: { key: string }) => { if (e.key === "Escape") setOpen(null); }}>
            <Link to={q} className="sky-hub-link" aria-label={`${h.label}: ${pl(h.weight, "table")}${h.score !== null ? `, quality ${fmt(h.score)}` : ""}. Open in Data discovery`}>
              <span className="sky-hub-name" title={h.label}>{h.label}</span>
              <span className="sky-hub-meta">{pl(h.weight, "table")}{h.score !== null && <> · {fmt(h.score)}</>}</span>
            </Link>
            {open === i && (
              <div className={`sky-card glass ${below ? "sky-card-below" : "sky-card-above"}`} style={{ ["--shift" as string]: `${shift}px` }}>
                <p className="m-0 text-[12px] text-[#A6B1C2]">Recently changed in <b className="font-semibold text-[#E8EDF3]">{h.label}</b></p>
                <ul className="m-0 mt-1.5 flex list-none flex-col gap-1 p-0">
                  {top.map(t => (
                    <li key={t.id} className="flex min-w-0 items-baseline justify-between gap-3">
                      <Link to={`/catalog/${t.id}`} className="hero-link mono min-w-0 truncate text-[12.5px]" title={t.full_name}>{t.table_name}</Link>
                      <span className="shrink-0 text-[11.5px] text-[#A6B1C2]">{ago(stats[String(t.id)]?.last_modified ?? t.scanned_at)}</span>
                    </li>))}
                </ul>
                {h.weight > top.length && <Link to={q} className="hero-link mt-2 inline-block text-[12.5px]">All {pl(h.weight, "table")}</Link>}
              </div>)}
          </div>
        );
      })}
    </div>
  );
}

/** A thin progress ring for the dark Home. */
function Ring({ value, size = 54, label }: { value: number | null; size?: number; label: string }) {
  const motion = useMotion();
  const shown = useCountUp(value ?? 0, motion && value !== null);
  const r = size / 2 - 4, c = 2 * Math.PI * r, len = value === null ? 0 : Math.max(value, 0.5) / 100 * c;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={value === null ? `${label}: not measured` : `${label}: ${fmt(value)}`}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgb(255 255 255 / .1)" strokeWidth="4" />
      {value !== null && <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#B8D896" strokeWidth="4" strokeLinecap="round"
                                 strokeDasharray={`${len} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`}
                                 className="ring-draw" style={{ ["--ring-len" as string]: `${len}px` }} />}
      <text x="50%" y="50%" dy=".35em" textAnchor="middle" fontSize={size > 70 ? 19 : 13} fontWeight="650" fill="#F4F7F1">
        {value === null ? "—" : fmt(shown)}</text>
    </svg>
  );
}

function Panel({ title, to, link, children, n }: { title: string; to?: string; link?: string; children: ReactNode; n: number }) {
  const id = useId();
  return (
    <section data-sky-avoid className={`glass home-panel rise rise-${Math.min(n + 2, 5)} px-4 py-3.5 text-left`} aria-labelledby={id}>
      <div className="mb-2.5 flex items-baseline justify-between gap-3">
        <h2 id={id} className="m-0 text-[13.5px] font-semibold text-[#F4F7F1]">{title}</h2>
        {to && <Link to={to} className="hero-link inline-flex min-h-6 shrink-0 items-center text-[12.5px]">{link}</Link>}
      </div>
      {children}
    </section>
  );
}

/** Home's side panels: on wide screens left and right of the search, on smaller ones underneath it. */
export function HomePanels({ tables: all, products, overview, stats, dqOn, show }: {
  tables: CatalogRow[]; products: DataProduct[]; overview: DqOverviewRow[]; stats: Record<string, DqStats>; dqOn: boolean;
  show: { health: boolean; recent: boolean; products: boolean; waiting: boolean };
}) {
  const tables = all.filter(t => !isSystem(t));
  const waiting = useWaiting();
  const n = tables.length;
  const described = tables.filter(t => t.description?.trim()).length;
  const owned = tables.filter(t => t.owners.length || t.table_owners.length).length;
  const ids = new Set(tables.map(t => t.id));
  const scored = overview.filter(r => r.score !== null && r.table_id !== null && ids.has(r.table_id));
  const share = (k: number) => n ? 100 * k / n : null;

  const rows = scored.reduce((a, r) => a + (r.rows_checked ?? 0), 0);
  const failed = scored.reduce((a, r) => a + (r.rows_failed ?? 0), 0);
  const overall = rows ? 100 * (rows - failed) / rows : null;
  const poor = scored.filter(r => r.score! < 80).length, look = scored.filter(r => r.score! >= 80 && r.score! < 95).length;
  const worst = [...scored].sort((a, b) => a.score! - b.score!)[0];

  const when = (t: CatalogRow) => stats[String(t.id)]?.last_modified ?? null;
  const changed = [...tables].filter(when).sort((a, b) => when(b)!.localeCompare(when(a)!)).slice(0, 5);
  const recent = changed.length ? changed : [...tables].sort((a, b) => b.scanned_at.localeCompare(a.scanned_at)).slice(0, 5);
  const order = { certified: 0, published: 1, draft: 2 } as const;
  const shownProducts = [...products].sort((a, b) => order[a.status] - order[b.status] || a.name.localeCompare(b.name)).slice(0, 4);
  const STATUS_DARK = { draft: "bg-[#2E3746] text-[#D7DDE6]", published: "bg-[#4A3B12] text-[#F6D98B]", certified: "bg-[#1F3D24] text-[#B8E6A8]" } as const;

  return (
    <div className="home-panels">
      <div className="home-side home-left">
        {show.health && <Panel n={0} title="How complete the catalog is">
          <ul className="m-0 grid list-none grid-cols-3 gap-2 p-0 text-center">
            {[["Described", described], ["Owned", owned], ...(dqOn ? [["Checked", scored.length] as const] : [])].map(([label, k]) => (
              <li key={label} className="flex flex-col items-center gap-1">
                <Ring value={share(k as number)} label={`${label}`} />
                <span className="text-[12.5px] font-medium text-[#E8EDF3]">{label}</span>
                <span className="text-[11.5px] text-[#A6B1C2]">{(k as number).toLocaleString()} of {n.toLocaleString()}</span>
              </li>))}
          </ul>
        </Panel>}
        {show.health && dqOn && (
          <Panel n={1} title="Data quality" to="/quality" link="All checks">
            {overall === null ? (
              <p className="m-0 text-[13px] leading-relaxed text-[#C3CCD8]">No checks have run yet. Open a Databricks table's Quality tab and choose Suggest checks to start.</p>
            ) : (
              <div className="flex items-center gap-4">
                <Ring value={overall} size={84} label="Rows passing their checks" />
                <div className="min-w-0 text-[13px] text-[#C3CCD8]">
                  <p className="m-0">of checked rows pass, across {pl(scored.length, "checked table")}.</p>
                  <p className="m-0 mt-1 text-[12.5px] text-[#A6B1C2]">{poor ? `${poor} poor` : "None poor"}{look ? ` · ${look} worth a look` : ""}</p>
                  {worst && worst.score! < 95 && <p className="m-0 mt-1 truncate text-[12.5px]">Lowest: <Link to={`/catalog/${worst.table_id}?tab=quality`} className="hero-link mono">{worst.full_name.split(".").pop()}</Link> ({fmt(worst.score!)})</p>}
                </div>
              </div>)}
          </Panel>)}
      </div>
      <div className="home-side home-right">
        {show.waiting && waiting.total > 0 && (
          <Panel n={0} title="Waiting for you" to="/me" link="Open MyCat">
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[13px] text-[#E8EDF3]">
              {waiting.parts.slice(0, 4).map(p => <li key={p} className="flex items-center gap-2"><span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />{p}</li>)}
              {waiting.parts.length > 4 && <li className="text-[12.5px] text-[#A6B1C2]">and {waiting.parts.length - 4} more in MyCat</li>}
            </ul>
          </Panel>)}
        {show.recent && <Panel n={1} title={changed.length ? "Data changed lately" : "Scanned lately"} to="/catalog" link="Data discovery">
          {!recent.length ? <p className="m-0 text-[13px] text-[#C3CCD8]">No tables yet. Connect a source and scan it to fill the catalog.</p> : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {recent.map(t => (
                <li key={t.id} className="flex min-w-0 items-baseline justify-between gap-3">
                  <span className="min-w-0 truncate"><Link to={`/catalog/${t.id}`} className="hero-link mono text-[12.5px]" title={t.full_name}>{t.table_name}</Link>
                    <span className="text-[11.5px] text-[#A6B1C2]"> · {schemaOf(t)}</span></span>
                  <span className="shrink-0 text-[11.5px] text-[#A6B1C2]">{ago(when(t) ?? t.scanned_at)}</span>
                </li>))}
            </ul>)}
        </Panel>}
        {show.products && <Panel n={2} title="Data products" to="/products" link={products.length > shownProducts.length ? `All ${products.length}` : "All products"}>
          {!products.length ? <p className="m-0 text-[13px] text-[#C3CCD8]">None yet. <Link to="/onboard" className="hero-link">Onboard the first one</Link>.</p> : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
              {shownProducts.map(p => (
                <li key={p.id} className="flex min-w-0 items-center justify-between gap-3">
                  <Link to={`/products/${p.id}`} title={p.name} className="hero-link min-h-6 min-w-0 truncate text-[13px] leading-6">{p.name}</Link>
                  <span className={`shrink-0 rounded-md px-1.5 py-0.5 text-[11px] font-semibold ${STATUS_DARK[p.status]}`}>{STATUS[p.status].label}</span>
                </li>))}
            </ul>)}
        </Panel>}
      </div>
    </div>
  );
}
