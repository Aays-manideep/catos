import { useEffect, useRef } from "react";
import { isResting, onRest } from "../lib/idle";

/**
 * The home page's background: the catalog as a living constellation. Each hub is a real schema (or line of
 * business), its tables orbit it as small stars, lineage-like links join neighbours, and light pulses travel
 * from tables to their hub and on to the catalog in the middle. The mouse gently parts the stars near it.
 *
 * A canvas behind the page, hidden from screen readers. It pauses when the tab is hidden, keeps the middle
 * (wordmark and search) quiet, and draws one still frame when animation is off or reduced motion is set.
 */
export interface Hub { label: string; weight: number }

const PALETTE = { star: "184,216,150", teal: "125,211,192", link: "184,216,150", text: "214,224,206" };

interface Star { hub: number; r: number; a: number; speed: number; size: number; wobble: number; teal: boolean; x: number; y: number }
interface Pulse { from: number; to: number | "hub" | "core"; t: number; speed: number; hub: number }

/** "hero": the full Home screen, hubs around a quiet middle. "band": a page header, hubs on the right, the title side quiet. */
export function Constellation({ hubs, animate, variant = "hero", onHubs }: {
  hubs: Hub[]; animate: boolean; variant?: "hero" | "band";
  /** Home: where each hub landed (in the parent's pixels), so the page can put real links and names there. The
   *  canvas then draws no names itself. Hubs keep clear of elements marked data-sky-avoid (the side panels). */
  onHubs?: (at: { x: number; y: number }[]) => void;
}) {
  const band = variant === "band";
  const reportHubs = useRef(onHubs);
  reportHubs.current = onHubs;
  const ref = useRef<HTMLCanvasElement>(null);
  const key = hubs.map(h => `${h.label}:${h.weight}`).join("|");

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const moving = animate && !reduce;
    let w = 0, h = 0, raf = 0, last = performance.now(), spawn = 0;
    let mouse = { x: -9999, y: -9999, on: false };

    // hubs around an ellipse, leaving the middle for the wordmark and search
    const list = hubs.length ? hubs.slice(0, 7) : [{ label: "", weight: 1 }];
    const max = Math.max(...list.map(x => x.weight), 1);
    const hubPos = list.map((_, i) => {
      const a = -Math.PI * 0.86 + (i / list.length) * Math.PI * 2;
      return { a, x: 0, y: 0 };
    });
    let stars: Star[] = [];
    const pulses: Pulse[] = [];
    // a soft glow drawn once and stamped with drawImage, instead of a new radial gradient per glow per frame
    const sprite = (radius: number, inner: string, outer: string) => {
      const c = document.createElement("canvas"), d = Math.ceil(radius * 2 * 2);   // 2x for sharp edges on high-DPI screens
      c.width = c.height = d;
      const g = c.getContext("2d")!, grad = g.createRadialGradient(d / 2, d / 2, 0, d / 2, d / 2, d / 2);
      grad.addColorStop(0, inner); grad.addColorStop(1, outer);
      g.fillStyle = grad; g.fillRect(0, 0, d, d);
      return c;
    };
    const PULSE = sprite(7, "rgba(230,245,210,0.9)", "rgba(184,216,150,0)");
    const HALO = sprite(34, "rgba(184,216,150,0.26)", "rgba(184,216,150,0)");
    const CURSOR = sprite(180, "rgba(184,216,150,0.10)", "rgba(184,216,150,0)");
    const stamp = (img: HTMLCanvasElement, x: number, y: number, r: number, alpha: number) => {
      if (alpha <= 0.01) return;
      ctx.globalAlpha = Math.min(alpha, 1); ctx.drawImage(img, x - r, y - r, r * 2, r * 2); ctx.globalAlpha = 1;
    };
    // stars and links are drawn in a few batches by brightness (one path and one stroke or fill per batch), not one by one
    const LEVELS = 10;
    const linkPaths: Path2D[] = [], starPaths: Path2D[][] = [[], []];
    let ranges: [number, number][] = [];   // each hub's stars sit together in the list: [first, last + 1]
    // seeded, so laying the sky out again (a resize, a panel growing as data arrives) puts every star back where it was
    let seed = 1;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
    const rand = (a: number, b: number) => a + rnd() * (b - a);

    // Home: spots for the hubs on a few ellipses around the middle, clear of the side panels, as far apart as possible
    const freeSpots = () => {
      const base = canvas.getBoundingClientRect();
      const avoid = [...(canvas.parentElement?.querySelectorAll<HTMLElement>("[data-sky-avoid]") ?? [])]
        .map(el => el.getBoundingClientRect()).filter(r => r.width && r.height)
        .map(r => ({ l: r.left - base.left - 80, r: r.right - base.left + 80, t: r.top - base.top - 40, b: r.bottom - base.top + 80 }));   // names sit above a hub
      const small = w < 640, spots: { x: number; y: number }[] = [];
      for (const k of [0.36, 0.42, 0.47, 0.30]) {
        for (let j = 0; j < 28; j++) {
          const a = -Math.PI * 0.86 + (j / 28) * Math.PI * 2;
          const x = w / 2 + Math.cos(a) * w * (small ? k * 0.95 : k), y = h / 2 + Math.sin(a) * h * (k + 0.01);
          if (x < 50 || x > w - 50 || y < 80 || y > h - 60 || quiet(x, y) < 0.75) continue;
          if (avoid.some(r => x > r.l && x < r.r && y > r.t && y < r.b)) continue;
          spots.push({ x, y });
        }
      }
      const picked: { x: number; y: number }[] = [];
      while (picked.length < hubPos.length && spots.length) {      // farthest point first: an even spread
        let best = 0, bestD = -1;
        spots.forEach((p, i) => {
          const d = picked.length ? Math.min(...picked.map(q => Math.hypot(p.x - q.x, (p.y - q.y) * 1.4))) : -p.y - p.x * 0.01;
          if (d > bestD) { bestD = d; best = i; }
        });
        const p = spots.splice(best, 1)[0];
        if (picked.length && bestD < Math.min(w, h) * 0.16) break;  // too crowded: fewer hubs, not overlapping ones
        picked.push(p);
      }
      return picked;
    };

    const layout = () => {
      seed = 20261224;
      const rect = canvas.parentElement!.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = rect.width; h = rect.height;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`; canvas.style.height = `${h}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const small = w < 640;
      const free = band ? null : freeSpots();
      hubPos.forEach((p, i) => {
        if (free) {
          p.x = free[i]?.x ?? -999; p.y = free[i]?.y ?? -999;      // no room left for this one: off the canvas
        } else if (band) {                          // a chain across the right side, zig-zagging up and down
          const from = small ? 0.62 : 0.5, n = Math.max(hubPos.length - 1, 1);
          p.x = w * (from + (0.96 - from) * (i / n));
          p.y = h * (i % 2 ? 0.66 : 0.34);
        } else {
          p.x = w / 2 + Math.cos(p.a) * w * (small ? 0.36 : 0.40);
          p.y = h / 2 + Math.sin(p.a) * h * (small ? 0.40 : 0.37);
        }
      });
      const density = band ? (small ? 0.35 : 0.6) : Math.min(1, (w * h) / (1440 * 900)) * (small ? 0.55 : 1);
      stars = [];
      list.forEach((hub, i) => {
        const n = Math.round((6 + 16 * Math.sqrt(hub.weight / max)) * density);
        for (let k = 0; k < n; k++) {
          stars.push({ hub: i, r: band ? rand(12, Math.min(h * 0.42, 70)) : rand(26, small ? 90 : 170), a: rand(0, Math.PI * 2), speed: rand(0.02, 0.07) * (Math.random() < 0.5 ? -1 : 1),
                       size: rand(1, 2.6), wobble: rand(0, Math.PI * 2), teal: Math.random() < 0.28, x: 0, y: 0 });
        }
      });
      // a thin scatter of free stars across the sky
      for (let k = 0; k < Math.round((band ? 30 : 46) * density); k++) {
        stars.push({ hub: -1, r: 0, a: 0, speed: 0, size: rand(0.6, 1.4), wobble: rand(0, Math.PI * 2), teal: false, x: rand(0, w), y: rand(0, h) });
      }
      stars = stars.filter(s => s.hub < 0 || hubPos[s.hub].x > -999);
      ranges = hubPos.map((_, i) => {
        const first = stars.findIndex(s => s.hub === i);
        let end = first; while (end >= 0 && end < stars.length && stars[end].hub === i) end++;
        return [first, end] as [number, number];
      });
      reportHubs.current?.(hubPos.map(p => ({ x: p.x, y: p.y })));
    };

    // the middle stays calm: stars fade as they near the wordmark and search
    const quiet = (x: number, y: number) => {
      if (band) { const t = x / (w * 0.5); return t < 1 ? 0.1 + 0.9 * t * t : 1; }   // the title side stays calm
      const dx = (x - w / 2) / (w * 0.27), dy = (y - h * 0.48) / (h * 0.30);
      const d = Math.sqrt(dx * dx + dy * dy);
      return d < 1 ? 0.12 + 0.88 * d * d : 1;
    };

    const step = (dt: number, time: number) => {
      for (const s of stars) {
        if (s.hub < 0) { s.x += Math.sin(time / 9000 + s.wobble) * 0.04 * dt; s.y += Math.cos(time / 11000 + s.wobble) * 0.03 * dt; continue; }
        s.a += s.speed * dt / 1000;
        const p = hubPos[s.hub];
        const breathe = 1 + Math.sin(time / 1800 + s.wobble) * 0.06;
        let x = p.x + Math.cos(s.a) * s.r * breathe, y = p.y + Math.sin(s.a) * s.r * 0.72 * breathe;
        if (mouse.on) {                      // part around the cursor
          const dx = x - mouse.x, dy = y - mouse.y, d = Math.hypot(dx, dy);
          if (d < 150 && d > 0.1) { const push = (1 - d / 150) * 22; x += dx / d * push; y += dy / d * push; }
        }
        s.x = x; s.y = y;
      }
      if (!moving) return;
      spawn -= dt;
      if (spawn <= 0 && stars.length) {
        spawn = band ? rand(220, 420) : rand(70, 160);
        const i = Math.floor(Math.random() * stars.length);
        if (stars[i].hub >= 0) pulses.push({ from: i, to: "hub", t: 0, speed: rand(0.0006, 0.0011), hub: stars[i].hub });
      }
      for (let k = pulses.length - 1; k >= 0; k--) {
        const q = pulses[k];
        q.t += q.speed * dt;
        if (q.t >= 1) {
          if (q.to === "hub" && Math.random() < 0.45 && !(band && q.hub === hubPos.length - 1)) { q.to = "core"; q.t = 0; q.from = -1 - q.hub; q.speed *= 0.6; }
          else pulses.splice(k, 1);
        }
      }
    };

    const pos = (i: number) => i >= 0 ? stars[i] : hubPos[-1 - i];
    const onward = (i: number) => {
      const hub = hubPos[i];
      if (band) return hubPos[(i + 1) % hubPos.length];
      return { x: w / 2 + (hub.x - w / 2) * 0.32, y: h * 0.48 + (hub.y - h * 0.48) * 0.32 };
    };

    const draw = (time: number) => {
      ctx.clearRect(0, 0, w, h);
      if (mouse.on) stamp(CURSOR, mouse.x, mouse.y, 180, 1);
      // links: star to its hub (faint), and between near neighbours of the same hub, bucketed by brightness
      for (let k = 0; k < LEVELS; k++) linkPaths[k] = new Path2D();
      const level = (a: number) => Math.min(LEVELS - 1, Math.max(0, Math.round(a * LEVELS / 0.22)));
      for (const [first, end] of ranges) {
        if (first < 0) continue;
        for (let i = first; i < end; i++) {
          const s = stars[i], p = hubPos[s.hub], fade = quiet(s.x, s.y);
          const hubPath = linkPaths[level(0.07 * fade)];
          hubPath.moveTo(p.x, p.y); hubPath.lineTo(s.x, s.y);
          for (let j = i + 1; j < end; j++) {
            const o = stars[j], dx = s.x - o.x, dy = s.y - o.y, d2 = dx * dx + dy * dy;
            if (d2 >= 4900) continue;                              // 70 px, checked without a square root
            const a = (1 - Math.sqrt(d2) / 70) * 0.22 * Math.min(fade, quiet(o.x, o.y));
            const path = linkPaths[level(a)]; path.moveTo(s.x, s.y); path.lineTo(o.x, o.y);
          }
        }
      }
      ctx.lineWidth = 1;
      for (let k = 1; k < LEVELS; k++) { ctx.strokeStyle = `rgba(${PALETTE.link},${(k * 0.22 / LEVELS).toFixed(3)})`; ctx.stroke(linkPaths[k]); }
      // hubs to the core, dashed
      ctx.setLineDash([3, 9]);
      ctx.lineDashOffset = moving ? -time / 60 : 0;
      ctx.strokeStyle = `rgba(184,216,150,${band ? 0.22 : 0.16})`;
      ctx.beginPath();
      hubPos.forEach((p, i) => {
        if (p.x < -900 || (band && i === hubPos.length - 1)) return;       // the chain doesn't loop back
        const o = onward(i); ctx.moveTo(p.x, p.y); ctx.lineTo(o.x, o.y);
      });
      ctx.stroke();
      ctx.setLineDash([]);
      // stars, bucketed by colour and brightness
      for (const set of starPaths) for (let k = 0; k < LEVELS; k++) set[k] = new Path2D();
      for (const s of stars) {
        const fade = quiet(s.x, s.y);
        const tw = s.hub < 0 ? 0.35 + 0.35 * Math.sin(time / 1400 + s.wobble * 3) : 0.75 + 0.25 * Math.sin(time / 900 + s.wobble * 2);
        const k = Math.min(LEVELS - 1, Math.round(tw * fade * (LEVELS - 1)));
        if (k <= 0) continue;
        const path = starPaths[s.teal ? 1 : 0][k];
        path.moveTo(s.x + s.size, s.y); path.arc(s.x, s.y, s.size, 0, Math.PI * 2);
      }
      starPaths.forEach((set, c) => {
        for (let k = 1; k < LEVELS; k++) { ctx.fillStyle = `rgba(${c ? PALETTE.teal : PALETTE.star},${(k / (LEVELS - 1)).toFixed(3)})`; ctx.fill(set[k]); }
      });
      // pulses: light travelling toward the hub, then on toward the catalog in the middle
      for (const q of pulses) {
        const a = pos(q.from), hub = hubPos[q.hub];
        const b = q.to === "hub" ? hub : onward(q.hub);
        const x = a.x + (b.x - a.x) * q.t, y = a.y + (b.y - a.y) * q.t;
        stamp(PULSE, x, y, 7, Math.sin(q.t * Math.PI) * quiet(x, y));
      }
      // hubs: a ring, a soft halo, and the name
      ctx.font = "500 13px Inter Variable, Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      const rings = new Path2D(), cores = new Path2D();
      hubPos.forEach((p, i) => {
        if (p.x < -900) return;
        const beat = moving ? 0.5 + 0.5 * Math.sin(time / 1300 + i) : 0.6;
        const halo = band ? 22 : 34;
        stamp(HALO, p.x, p.y, halo, (0.16 + 0.1 * beat) / 0.26);
        rings.moveTo(p.x + 5.5, p.y); rings.arc(p.x, p.y, 5.5, 0, Math.PI * 2);
        cores.moveTo(p.x + 2.2, p.y); cores.arc(p.x, p.y, 2.2, 0, Math.PI * 2);
        if (!band && !reportHubs.current && list[i].label && w >= 640 && quiet(p.x, p.y) > 0.6) {
          ctx.fillStyle = `rgba(${PALETTE.text},0.72)`;
          ctx.fillText(list[i].label, p.x, p.y + (p.y < h / 2 ? -18 : 26));
        }
      });
      ctx.strokeStyle = "rgba(184,216,150,0.75)"; ctx.lineWidth = 1.5; ctx.stroke(rings);
      ctx.fillStyle = "rgba(230,245,210,0.95)"; ctx.fill(cores);
    };

    let drawn = 0;
    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      if (now - drawn < 31) return;                 // ~30 frames a second: the sky drifts slowly, so 60 only doubles the work
      const dt = Math.min(now - last, 66); last = now; drawn = now;
      step(dt, now); draw(now);
    };
    const still = () => { step(0, 0); draw(0); };

    layout();
    if (moving) raf = requestAnimationFrame(frame); else still();
    // resizing clears the canvas: draw it again at once if the loop isn't running (still, resting or off screen)
    const onResize = () => { layout(); if (!moving) still(); else if (!raf || isResting()) { const t = performance.now(); step(0, t); draw(t); } };
    const onMove = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      const r = canvas.getBoundingClientRect();
      mouse = { x: e.clientX - r.left, y: e.clientY - r.top, on: true };
    };
    const onLeave = () => { mouse = { x: -9999, y: -9999, on: false }; };
    let onScreen = true;
    const onVisible = () => {
      cancelAnimationFrame(raf); raf = 0;
      if (moving && !document.hidden && onScreen && !isResting()) { last = performance.now(); raf = requestAnimationFrame(frame); }
    };
    // rests (the last frame stays) after a while with no input, and carries on from there on the next move
    const offRest = onRest(() => onVisible());
    // also stop while the sky is scrolled out of view (a page header on a long page)
    const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; onVisible(); });
    io.observe(canvas);
    let settle = 0;
    const ro = new ResizeObserver(() => { clearTimeout(settle); settle = window.setTimeout(onResize, 120); });
    ro.observe(canvas.parentElement!);
    canvas.parentElement?.querySelectorAll("[data-sky-avoid]").forEach(el => ro.observe(el));   // panels grow as data arrives
    if (moving) { window.addEventListener("pointermove", onMove); document.addEventListener("pointerleave", onLeave); }
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect(); io.disconnect(); offRest(); clearTimeout(settle);
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [key, animate, band]);

  return <canvas ref={ref} aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10" />;
}
