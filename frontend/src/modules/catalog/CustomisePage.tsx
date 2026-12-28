import type { ReactNode } from "react";
import { usePrefs, type Prefs } from "../../lib/prefs";
import { PageHeader, Toggle } from "../../ui/bits";
import { useToast } from "../../ui/Toast";

const SCOPES: Prefs["scope"][] = ["All", "Data", "Data products", "Reports"];
/** Customise: personal settings for Home and motion. Saved in this browser only, for this person. */
export function CustomisePage() {
  const [prefs, set, reset] = usePrefs();
  const toast = useToast();
  const change = (c: Partial<Prefs>) => { set(c); toast("Saved."); };

  return (
    <>
      <PageHeader title="Customise" hint="How CatOS looks for you. These settings are saved in this browser and only change what you see." />

      <section aria-labelledby="c-home" className="card max-w-[760px] overflow-hidden">
        <h2 id="c-home" className="m-0 border-b border-slate-100 px-5 py-4 text-[15px] font-semibold">Home page</h2>
        <Row title="Schema constellation behind the search" hint="Your biggest schemas as star clusters, each with its table count and quality. Turn it off for a plain dark background.">
          <Toggle on={prefs.homeMap} label="Schema constellation behind the search" onChange={v => change({ homeMap: v })} /></Row>
        <Row title="How complete the catalog is, and data quality" hint="The rings for described, owned and checked tables, and the overall quality score.">
          <Toggle on={prefs.homeHealth} label="How complete the catalog is, and data quality" onChange={v => change({ homeHealth: v })} /></Row>
        <Row title="Waiting for you" hint="Reviews, requests and alerts that need you. The bell shows them either way.">
          <Toggle on={prefs.homeStats} label="Waiting for you" onChange={v => change({ homeStats: v })} /></Row>
        <Row title="Data changed lately" hint="The tables whose data changed most recently.">
          <Toggle on={prefs.homeRecent} label="Data changed lately" onChange={v => change({ homeRecent: v })} /></Row>
        <Row title="Data products" hint="Data products and their status.">
          <Toggle on={prefs.homeProducts} label="Data products" onChange={v => change({ homeProducts: v })} /></Row>
        <fieldset className="m-0 border-0 border-b border-slate-100 px-5 py-4">
          <legend className="float-left mb-1 w-full text-sm font-semibold">Search in first</legend>
          <p className="hint clear-both mt-0 mb-2.5 text-[13px]">The scope Home search starts on. You can still switch it each time.</p>
          <div className="flex flex-wrap gap-2">
            {SCOPES.map(s => (
              <label key={s} className={`scope-chip flex cursor-pointer items-center gap-2 rounded-full border px-3.5 py-1.5 text-sm ${prefs.scope === s ? "border-brand bg-brand-soft font-semibold" : "border-slate-300"}`}>
                <input type="radio" name="scope" className="sr-only" checked={prefs.scope === s} onChange={() => change({ scope: s })} />{s}</label>
            ))}
          </div>
        </fieldset>
      </section>

      <section aria-labelledby="c-motion" className="card max-w-[760px] overflow-hidden">
        <h2 id="c-motion" className="m-0 border-b border-slate-100 px-5 py-4 text-[15px] font-semibold">Motion</h2>
        <Row title="Animations" hint="Movement across CatOS: the Home entrance and sky, page headers, rings and lineage. If your device is set to reduce motion, they stay off whatever this says.">
          <Toggle on={prefs.motion} label="Animations" onChange={v => change({ motion: v })} /></Row>
      </section>

      <div><button type="button" className="btn btn-ghost" onClick={() => { reset(); toast("Back to the defaults."); }}>Reset to defaults</button></div>
    </>
  );
}

function Row({ title, hint, inset, children }: { title: string; hint: string; inset?: boolean; children: ReactNode }) {
  return (
    <div className={`flex items-center gap-4 border-b border-slate-100 py-3.5 pr-5 last:border-b-0 ${inset ? "pl-8" : "pl-5"}`}>
      <div className="min-w-0 flex-1"><div className="text-sm font-medium">{title}</div><div className="text-[13px] text-muted">{hint}</div></div>
      {children}
    </div>
  );
}
