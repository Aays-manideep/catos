import { useEffect, useRef, useState } from "react";
import { usePrefs } from "../lib/prefs";

// Data quality pictures shared by the cards, the table page and the Data quality page.

/** Score bands: good from 95%, worth a look from 80%, else poor. Colours keep 4.5:1 for their text. */
export function band(score: number) {
  if (score >= 95) return { name: "Good", ring: "#3F7D3A", text: "#2F5F2B", soft: "bg-green-50 text-green-800" };
  if (score >= 80) return { name: "Worth a look", ring: "#C98A1B", text: "#7A5208", soft: "bg-amber-50 text-amber-900" };
  return { name: "Poor", ring: "#C2413A", text: "#9B2C25", soft: "bg-red-50 text-red-800" };
}

export const pct = (n: number) => `${Number.isInteger(n) ? n : n.toFixed(1)}%`;

/** Whether CatOS's own animations should play: Customise > Animations, and the system's reduce-motion setting. */
export function useMotion() {
  const [prefs] = usePrefs();
  const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return prefs.motion && !reduce;
}

/** A number that counts up from 0 to its value when it first shows (and to each new value after). Ease-out, ~0.9s. */
export function useCountUp(value: number, run: boolean, ms = 900) {
  const [shown, setShown] = useState(run ? 0 : value);
  const from = useRef(run ? 0 : value);
  useEffect(() => {
    if (!run) { setShown(value); from.current = value; return; }
    const start = performance.now(), a = from.current;
    let raf = 0;
    const tick = (now: number) => {
      const t = Math.min((now - start) / ms, 1), e = 1 - Math.pow(1 - t, 3);
      setShown(a + (value - a) * e);
      if (t < 1) raf = requestAnimationFrame(tick); else from.current = value;
    };
    raf = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(raf); from.current = value; };
  }, [value, run, ms]);
  return shown;
}

/** A whole number that counts up (for stat tiles). Screen readers get the final value. */
export function CountUp({ value }: { value: number }) {
  const run = useMotion();
  const n = useCountUp(value, run && value > 0);
  return <><span aria-hidden="true">{Math.round(n).toLocaleString()}</span><span className="sr-only">{value.toLocaleString()}</span></>;
}

/** The DQ score ring from the sketch. Without a score: a dashed ring and a dash, never a made-up number. */
export function ScoreRing({ score, size = 52, label }: { score?: number | null; size?: number; label?: string }) {
  const r = size / 2 - 6, c = 2 * Math.PI * r, mid = size / 2;
  const has = score !== undefined && score !== null;
  const b = has ? band(score) : null;
  // the arc draws in on every ring; the number counts up only on the big ones (a list of small rings counting would be noisy)
  const motion = useMotion();
  const counted = useCountUp(has ? score : 0, motion && has && size >= 58);
  const shown = has ? (size >= 58 ? counted : score) : 0;
  const len = has ? Math.max(score, 1) / 100 * c : 0;
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img"
         aria-label={has ? `DQ score ${pct(score)}, ${b!.name.toLowerCase()}` : `DQ score: ${(label ?? "not measured").toLowerCase()}`}>
      <circle cx={mid} cy={mid} r={r} fill="none" stroke="#E1E6DC" strokeWidth={size > 60 ? 7 : 4} strokeDasharray={has ? undefined : "4 4"} />
      {has && <circle cx={mid} cy={mid} r={r} fill="none" stroke={b!.ring} strokeWidth={size > 60 ? 7 : 4} strokeLinecap="round"
                      strokeDasharray={`${len} ${c}`} transform={`rotate(-90 ${mid} ${mid})`}
                      className="ring-draw" style={{ ["--ring-len" as string]: `${len}px` }} />}
      <text x={mid} y={mid + size * 0.08} textAnchor="middle" fontSize={size > 60 ? size * 0.2 : 12} fontWeight="650"
            fill={has ? "#141A24" : "#7A8699"}>{has ? `${shown === 100 ? 100 : Math.min(99, Math.round(shown))}%` : "—"}</text>
    </svg>
  );
}

/** Score over the last runs, oldest left. One run is a dot; none is a flat dashed line. */
export function TrendLine({ values, width = 96, height = 24, label = "Score trend" }: { values: number[]; width?: number; height?: number; label?: string }) {
  if (!values.length) {
    return <svg aria-hidden="true" width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="text-slate-300">
      <path d={`M2 ${height - 7} H${width - 2}`} fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="3 4" strokeLinecap="round" /></svg>;
  }
  // scaled to the runs shown (at least 2 points tall), so small changes are visible
  const lo = Math.max(0, Math.min(...values) - 1), hi = Math.min(100, Math.max(...values) + 1), pad = 3;
  const x = (i: number) => values.length === 1 ? width / 2 : pad + i * (width - 2 * pad) / (values.length - 1);
  const y = (v: number) => pad + (hi - v) / Math.max(hi - lo, 1) * (height - 2 * pad);
  const d = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(" ");
  const last = values[values.length - 1];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img"
         aria-label={`${label}: ${values.map(v => pct(v)).join(", ")}`}>
      <path d={d} fill="none" stroke="#7A8699" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={x(values.length - 1)} cy={y(last)} r="3" fill={band(last).ring} />
    </svg>
  );
}
