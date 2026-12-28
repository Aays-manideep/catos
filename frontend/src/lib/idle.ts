/**
 * Whether the person is using the page right now. CatOS's always-moving decoration (the Home sky, the header
 * bands, the lineage flow) rests after REST_MS without a pointer move, key, scroll or touch, and wakes on the next
 * one. A moving background nobody is looking at only costs battery; nothing the person reads changes.
 *
 * While resting, <html> carries the class "resting", so CSS animations can pause too (index.css).
 */
const REST_MS = 15000;
const listeners = new Set<(resting: boolean) => void>();
let resting = false, timer = 0, started = false;

function set(next: boolean) {
  if (next === resting) return;
  resting = next;
  document.documentElement.classList.toggle("resting", resting);
  listeners.forEach(fn => fn(resting));
}

function poke() {
  set(false);
  clearTimeout(timer);
  timer = window.setTimeout(() => set(true), REST_MS);
}

/** Starts watching for input (once, for the whole app; Layout calls it). */
export function startIdle() {
  if (started || typeof window === "undefined") return;
  started = true;
  for (const ev of ["pointermove", "pointerdown", "keydown", "wheel", "scroll", "touchstart", "focusin"])
    window.addEventListener(ev, poke, { passive: true, capture: true });
  poke();
}

/** Calls `fn(true)` when the page goes to rest and `fn(false)` when it wakes. Returns the unsubscribe. */
export function onRest(fn: (resting: boolean) => void): () => void {
  startIdle();
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}

export const isResting = () => resting;
