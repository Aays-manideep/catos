import type { Scan, Schedule, Source } from "./types";
import type { Tone } from "../ui/bits";

// One status per source, worked out from its scheduled schemas. Used by Home and Sources.
export interface SourceHealth {
  tone: Tone; label: string; note?: string;
  assets: number; schedules: Schedule[]; lastRun: string | null; nextRun: string | null;
}

export function sourceHealth(src: Source, schedules: Schedule[], scans: Scan[]): SourceHealth {
  const mine = schedules.filter(s => s.source_system_id === src.id);
  const assets = mine.reduce((n, s) => n + (s.current_tables ?? 0), 0);
  const lastRun = mine.map(s => s.last_run_at).filter(Boolean).sort().pop() ?? null;
  const nextRun = src.is_active ? mine.filter(s => s.is_active && s.next_run_at).map(s => s.next_run_at!).sort()[0] ?? null : null;
  const base = { assets, schedules: mine, lastRun, nextRun };
  if (!src.is_active) return { ...base, tone: "idle", label: "Paused" };
  if (mine.some(s => s.is_running)) return { ...base, tone: "run", label: "Scanning" };
  const failed = mine.filter(s => s.is_active && s.last_status === "failed");
  if (failed.length) {
    const err = scans.find(r => r.source_name === src.name && r.status === "failed")?.error ?? undefined;
    return { ...base, tone: "bad", label: "Failed", note: err?.split("\n")[0].slice(0, 90) };
  }
  if (mine.some(s => s.last_review_status === "pending")) return { ...base, tone: "wait", label: "To review" };
  if (mine.some(s => s.last_status === "success")) return { ...base, tone: "ok", label: "Healthy" };
  return { ...base, tone: "idle", label: mine.length ? "Not scanned" : "No schemas yet" };
}
