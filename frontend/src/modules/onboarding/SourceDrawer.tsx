import { useSession } from "../../app/session";
import { del, patch, post } from "../../lib/api";
import { ago, CADENCES, platform, pl, scopeOf } from "../../lib/format";
import { useInvalidate, useSchedules, useSources } from "../../lib/queries";
import type { Cadence, Schedule, Source } from "../../lib/types";
import { PlatformTile, RunStatusPill, Status } from "../../ui/bits";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";
import { CONNECTION } from "./connection";

// One source: how it connects and every schema scanned from it, with its schedule.
export function SourceDrawer({ sourceId, onClose, onAddSchemas }: { sourceId: number | null; onClose: () => void; onAddSchemas: (s: Source) => void }) {
  const { allowed } = useSession();
  const manage = allowed("sources.manage");
  const src = (useSources().data ?? []).find(s => s.id === sourceId);
  const schedules = (useSchedules().data ?? []).filter(s => s.source_system_id === sourceId);
  const toast = useToast();
  const invalidate = useInvalidate();
  const conn = src ? CONNECTION[src.source_type] : undefined;
  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    try { await fn(); if (ok) toast(ok); } catch (e) { toast(errorText(e), true); }
    invalidate();
  };

  return (
    <Drawer open={!!src} onClose={onClose} width={640} title={src?.name ?? ""}
            sub={src ? <span className="inline-flex items-center gap-2"><PlatformTile type={src.source_type} size={22} />{platform(src.source_type).full}{!src.is_active && <Status tone="idle">Paused</Status>}</span> : undefined}
            foot={manage && src ? <><button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>Close</button><div className="flex-1" />
              <button type="button" className="btn btn-primary btn-lg" onClick={() => onAddSchemas(src)}><Icon.plus size={16} />Add schemas</button></> : undefined}>
      {src && <>
        {(src.description || src.connection_notes) && (
          <div className="text-[13px] leading-relaxed text-slate-700">{src.description}{src.connection_notes && <div className="hint mt-1">{src.connection_notes}</div>}</div>
        )}
        {conn && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-[13px]">
            <div className="font-semibold">Connection</div>
            <div className="mt-1 text-slate-700">{conn.signIn}{conn.secret && <> Key Vault secret: <span className="mono">{conn.secret}</span>.</>}</div>
            {conn.settings.length > 0 && <div className="hint mt-1">Server settings: <span className="mono text-xs">{conn.settings.join(", ")}</span></div>}
          </div>
        )}
        <div>
          <h3 className="m-0 mb-2 text-base font-semibold">Schemas ({schedules.length})</h3>
          {!schedules.length && <p className="hint m-0">No schemas scheduled from this source yet.</p>}
          <div className="flex flex-col gap-2.5">
            {schedules.map(s => <ScheduleRow key={s.id} s={s} manage={manage} run={run} />)}
          </div>
        </div>
      </>}
    </Drawer>
  );
}

function ScheduleRow({ s, manage, run }: { s: Schedule; manage: boolean; run: (fn: () => Promise<unknown>, ok?: string) => void }) {
  const status = s.is_running ? <Status tone="run">Scanning</Status>
    : !s.is_active ? <Status tone="idle">Paused</Status>
    : s.last_review_status === "pending" ? <Status tone="wait">To review</Status>
    : <RunStatusPill status={s.last_status} />;
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-3">
      <div className="flex flex-wrap items-center gap-2.5">
        <div className="min-w-0 flex-1"><div className="mono truncate text-sm font-semibold">{scopeOf(s)}</div>
          <div className="text-xs text-muted">{pl(s.current_tables, "verified table")} · last scan {ago(s.last_run_at)}{s.is_active && s.cadence !== "manual" && s.next_run_at ? ` · next ${ago(s.next_run_at)}` : ""}</div></div>
        {status}
      </div>
      {manage && (
        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <label className="sr-only" htmlFor={`cad-${s.id}`}>Cadence for {scopeOf(s)}</label>
          <select id={`cad-${s.id}`} className="input h-8 w-auto rounded-lg px-2 text-xs" value={s.cadence}
                  onChange={e => { const c = e.target.value as Cadence; run(() => patch(`/api/schedules/${s.id}`, { cadence: c }), `Now scanned ${CADENCES[c].toLowerCase()}.`); }}>
            {Object.entries(CADENCES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <div className="flex-1" />
          <button type="button" className="btn btn-secondary btn-sm" disabled={s.is_running}
                  onClick={() => run(() => post(`/api/schedules/${s.id}/scan`), "Scan started. Results wait for review.")}>Scan now</button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => run(() => patch(`/api/schedules/${s.id}`, { is_active: !s.is_active }))}>{s.is_active ? "Pause" : "Resume"}</button>
          <button type="button" className="btn btn-danger btn-sm" onClick={() => {
            if (confirm(`Stop scanning ${scopeOf(s)}? Its tables are removed from the catalog.`)) run(() => del(`/api/schedules/${s.id}`), "Schedule deleted.");
          }}>Delete</button>
        </div>
      )}
    </div>
  );
}
