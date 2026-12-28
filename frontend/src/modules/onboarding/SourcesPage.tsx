import { useState } from "react";
import { useSession } from "../../app/session";
import { del, patch, post } from "../../lib/api";
import { ago, CADENCES, platform, pl } from "../../lib/format";
import { sourceHealth, type SourceHealth } from "../../lib/health";
import { useInvalidate, useScans, useSchedules, useSources } from "../../lib/queries";
import type { Source } from "../../lib/types";
import { Empty, PageHeader, PlatformTile, Status, type Tone } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { Menu } from "../../ui/Menu";
import { errorText, useToast } from "../../ui/Toast";
import { ScansSection } from "./ScansPage";
import { AddSourceDialog } from "./AddSourceDialog";
import { SourceDrawer } from "./SourceDrawer";

// The connectors in the CatOS design, in its order. `label` is what people call the platform.
const CONNECTORS: { type: string; label: string }[] = [
  { type: "unity", label: "Databricks" }, { type: "snowflake", label: "Snowflake" }, { type: "powerbi", label: "Power BI" },
  { type: "tableau", label: "Tableau" }, { type: "adls", label: "ADLS Gen2" }, { type: "sqlserver", label: "SQL Server / Azure SQL" },
  { type: "postgres", label: "PostgreSQL" },
];

const FILTERS: [string, Tone | null][] = [["All", null], ["Healthy", "ok"], ["Scanning", "run"], ["To review", "wait"], ["Failed", "bad"], ["Paused", "idle"]];

export function SourcesPage() {
  const { allowed, summary } = useSession();
  const ready = new Set(summary?.source_types ?? []);
  const manage = allowed("sources.manage");
  const sources = useSources().data ?? [];
  const schedules = useSchedules().data ?? [];
  const scans = useScans().data ?? [];
  const toast = useToast();
  const invalidate = useInvalidate();
  const [text, setText] = useState("");
  const [filter, setFilter] = useState("All");
  const [addSource, setAddSource] = useState<{ open: boolean; existing?: Source; type?: string }>({ open: false });
  const [openId, setOpenId] = useState<number | null>(null);

  const rows = sources.map(s => ({ s, h: sourceHealth(s, schedules, scans) }));
  const tone = FILTERS.find(f => f[0] === filter)?.[1] ?? null;
  const shown = rows.filter(({ s, h }) => (!tone || h.tone === tone) &&
    (!text.trim() || `${s.name} ${platform(s.source_type).name}`.toLowerCase().includes(text.trim().toLowerCase())));

  const act = async (s: Source, what: "test" | "toggle" | "delete") => {
    try {
      if (what === "test") { const r = await post<{ ok: boolean; message: string }>(`/api/sources/${s.id}/test`); toast(`${s.name}: ${r.message}`, !r.ok); }
      if (what === "toggle") { await patch(`/api/sources/${s.id}`, { is_active: !s.is_active }); toast(s.is_active ? `${s.name} paused. Scheduled scans skip it.` : `${s.name} resumed.`); }
      if (what === "delete") {
        if (!confirm(`Delete ${s.name}? Its schedules and its tables in the catalog are removed too.`)) return;
        await del(`/api/sources/${s.id}`); toast(`${s.name} deleted.`);
      }
    } catch (e) { toast(errorText(e), true); }
    invalidate();
  };

  return (
    <>
      <PageHeader title="Connectors" hint="The platforms CatOS reads metadata from, their scheduled scans, and which connectors are available. Credentials stay in Azure Key Vault.">
        {manage && <button type="button" className="btn btn-primary btn-lg" onClick={() => setAddSource({ open: true })}><Icon.plus size={16} />Add source</button>}
      </PageHeader>

      <h2 className="m-0 -mb-1 text-[17px] font-semibold">Sources</h2>
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="flex h-10 max-w-[360px] flex-[1_1_260px] items-center gap-2 rounded-[10px] border border-field bg-white px-3 field-wrap">
          <span className="text-muted"><Icon.search size={16} /></span>
          <label htmlFor="fs" className="sr-only">Filter sources</label>
          <input id="fs" value={text} onChange={e => setText(e.target.value)} placeholder="Filter sources" className="min-w-0 flex-1 border-0 bg-transparent text-sm outline-none" />
        </div>
        <div role="group" aria-label="Status" className="flex flex-wrap gap-1.5">
          {FILTERS.map(([label, t]) => {
            const n = t ? rows.filter(r => r.h.tone === t).length : rows.length;
            if (t && !n && filter !== label) return null;
            return <button key={label} type="button" className="chip-filter" aria-pressed={filter === label} onClick={() => setFilter(label)}>{label} · {n}</button>;
          })}
        </div>
      </div>

      <section className="card overflow-hidden">
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={"Connected sources"}><table className="tbl min-w-[820px]"><caption className="sr-only">{"Connected sources"}</caption>
            <thead><tr><th>Source</th><th>Status</th><th className="text-right">Assets</th><th>Last scan</th><th>Next scan</th><th>Cadence</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {!shown.length && <tr><td colSpan={7}><Empty title={sources.length ? "No sources match" : "No sources yet"}>
                {sources.length ? "Clear the filter to see all sources." : manage ? "Use Add source to connect your first platform." : "An admin or data engineer adds them."}</Empty></td></tr>}
              {shown.map(({ s, h }) => (
                <tr key={s.id} className="cursor-pointer" onClick={() => setOpenId(s.id)}>
                  <td className="py-3.5">
                    <div className="flex items-center gap-3">
                      <PlatformTile type={s.source_type} />
                      <div><button type="button" className="-my-1 cursor-pointer border-0 bg-transparent px-0 py-1 text-left text-sm font-semibold text-slate-900 hover:text-brand"
                                   onClick={e => { e.stopPropagation(); setOpenId(s.id); }}>{s.name}</button>
                        <div className="mt-0.5 text-muted">{platform(s.source_type).full}</div></div>
                    </div>
                  </td>
                  <td><Status tone={h.tone}>{h.label}</Status>{h.note && <div className="mt-1 max-w-[260px] truncate text-xs text-red-800" title={h.note}>{h.note}</div>}</td>
                  <td className="text-right tabular-nums">{h.assets.toLocaleString()}</td>
                  <td className="text-slate-700">{h.schedules.some(x => x.is_running) ? "Running now" : ago(h.lastRun)}</td>
                  <td className="text-slate-700">{nextLabel(s, h)}</td>
                  <td className="text-slate-700">{cadenceLabel(h)}</td>
                  <td className="text-right" onClick={e => e.stopPropagation()}>
                    <Menu label={`Actions for ${s.name}`} items={[
                      { label: "Open", onSelect: () => setOpenId(s.id) },
                      ...(manage ? [
                        { label: "Add schemas", onSelect: () => setAddSource({ open: true, existing: s }) },
                        { label: "Test connection", onSelect: () => act(s, "test") },
                        { label: s.is_active ? "Pause" : "Resume", onSelect: () => act(s, "toggle") },
                        { label: "Delete", danger: true, onSelect: () => act(s, "delete") },
                      ] : []),
                    ]} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ScansSection />

      <section aria-labelledby="avail-h" className="flex flex-col gap-3">
        <div><h2 id="avail-h" className="m-0 text-[17px] font-semibold">Available connectors</h2>
          <p className="hint mt-1 mb-0 text-sm">Pick one to connect a new source. The others are planned and switch on as they are built.</p></div>
        <ul className="grid grid-connectors m-0 list-none gap-3 p-0">
          {CONNECTORS.map(c => {
            const on = ready.has(c.type), n = sources.filter(s => s.source_type === c.type).length;
            return (
              <li key={c.type} className={`card flex items-center gap-3 p-4 ${on ? "" : "border-dashed bg-[#FBFCFD]"}`}>
                <PlatformTile type={c.type} size={40} />
                <div className="min-w-0 flex-1">
                  <h3 className="m-0 text-sm font-semibold">{c.label}</h3>
                  <p className="m-0 mt-0.5 text-xs text-muted">{!on ? "Coming soon" : n ? `${pl(n, "source")} connected` : "Ready to connect"}</p>
                </div>
                {on && manage && <button type="button" className="btn btn-secondary" onClick={() => setAddSource({ open: true, type: c.type })}
                                         aria-label={`Connect ${c.label}`}>Connect</button>}
              </li>
            );
          })}
        </ul>
      </section>

      <SourceDrawer sourceId={openId} onClose={() => setOpenId(null)} onAddSchemas={s => { setOpenId(null); setAddSource({ open: true, existing: s }); }} />
      <AddSourceDialog open={addSource.open} existing={addSource.existing} startType={addSource.type} onClose={() => setAddSource({ open: false })} />
    </>
  );
}

function nextLabel(s: Source, h: SourceHealth): string {
  if (!s.is_active) return "Paused";
  if (h.schedules.some(x => x.is_running)) return "—";
  if (!h.schedules.length) return "—";
  return h.nextRun ? ago(h.nextRun) : "When started";
}
function cadenceLabel(h: SourceHealth): string {
  const kinds = [...new Set(h.schedules.map(x => x.cadence))];
  if (!kinds.length) return "—";
  return kinds.length === 1 ? CADENCES[kinds[0]] : `${h.schedules.length} schedules`;
}

