// Personal preferences from the Customise page. They belong to this person in this browser
// (localStorage), so they never change what anyone else sees. Storage can be blocked (private mode,
// strict settings): then the defaults apply and nothing breaks.
import { useEffect, useState } from "react";

export interface Prefs {
  homeMap: boolean;          // the schema constellation behind the Home search
  motion: boolean;           // CatOS's own animations (the system "reduce motion" setting always wins)
  scope: "All" | "Data" | "Data products" | "Reports";   // where Home search looks first
  homeStats: boolean; homeRecent: boolean; homeProducts: boolean; homeHealth: boolean;
}
export const DEFAULT_PREFS: Prefs = {
  homeMap: true, motion: true, scope: "All", homeStats: true, homeRecent: true, homeProducts: true, homeHealth: true,
};

const KEY = "mc.prefs";
const EVENT = "mc-prefs";

function read(): Prefs {
  try {
    const saved = { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") };
    return ["All", "Data", "Data products", "Reports"].includes(saved.scope) ? saved : { ...saved, scope: "All" };   // e.g. a scope that was removed
  } catch { return DEFAULT_PREFS; }
}

export function usePrefs(): [Prefs, (change: Partial<Prefs>) => void, () => void] {
  const [prefs, setPrefs] = useState<Prefs>(read);
  useEffect(() => {
    const sync = () => setPrefs(read());
    window.addEventListener(EVENT, sync);
    window.addEventListener("storage", sync);       // another tab changed them
    return () => { window.removeEventListener(EVENT, sync); window.removeEventListener("storage", sync); };
  }, []);
  const save = (next: Prefs) => {
    setPrefs(next);
    try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* storage blocked: keep for this visit */ }
    window.dispatchEvent(new Event(EVENT));
  };
  return [prefs, change => save({ ...prefs, ...change }), () => save(DEFAULT_PREFS)];
}
