import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { api, del, patch, post } from "../../lib/api";
import { CADENCES, PLATFORMS, platform, pl } from "../../lib/format";
import { useInvalidate } from "../../lib/queries";
import type { Cadence, DataProduct, Schedule, Source } from "../../lib/types";
import { PlatformTile, Segmented } from "../../ui/bits";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { InfoBox } from "../../ui/Menu";
import { errorText, useToast } from "../../ui/Toast";
import { CONNECTION } from "./connection";

const CADENCE_OPTIONS = Object.entries(CADENCES) as [Cadence, string][];
type Test = { ok: boolean; message: string; containers?: number } | null;

// Add a source in one pop-up, as in the design: name and connection details, Test connection,
// then what to scan and how often, then Save. Test connection saves the source as a draft first (the
// server needs it to test the real connection); Cancel removes that draft again.
// `existing` opens straight at "What to scan" for a source that's already connected;
// `startType` (a tile in Available connectors) picks the source type up front.
export function AddSourceDialog({ open, existing, startType, onClose }: {
  open: boolean; existing?: Source; startType?: string; onClose: () => void;
}) {
  const { summary, allowed } = useSession();
  const toast = useToast();
  const invalidate = useInvalidate();
  const [type, setType] = useState("");
  const [form, setForm] = useState({ name: "", description: "", connection_notes: "" });
  const [source, setSource] = useState<Source | null>(null);
  const [saved, setSaved] = useState(form);     // what the draft source holds, to know when to save it again
  const [test, setTest] = useState<Test>(null);
  const [testing, setTesting] = useState(false);
  const [container, setContainer] = useState("");
  const [schemas, setSchemas] = useState<string[]>([]);
  const [cadence, setCadence] = useState<Cadence>("daily");
  const [group, setGroup] = useState({ on: false, name: "" });
  const [busy, setBusy] = useState(false);
  const max = summary?.max_schemas_per_product || Infinity;      // 0 = no limit

  useEffect(() => {
    if (!open) return;
    const f = { name: existing?.name ?? "", description: existing?.description ?? "", connection_notes: existing?.connection_notes ?? "" };
    setType(existing?.source_type ?? startType ?? ""); setSource(existing ?? null); setForm(f); setSaved(f);
    setTest(existing ? { ok: true, message: "Already connected." } : null);
    setContainer(""); setSchemas([]); setCadence("daily"); setGroup({ on: false, name: "" });
  }, [open, existing, startType]);

  const connected = !!source && !!test?.ok;
  const containers = useQuery({
    queryKey: ["containers", source?.id], enabled: open && connected, staleTime: 60_000, retry: false,
    queryFn: () => api<{ name: string }[]>(`/api/sources/${source!.id}/containers`),
  });
  const schemaList = useQuery({
    queryKey: ["schemas", source?.id, container], enabled: open && connected && !!container, staleTime: 60_000, retry: false,
    queryFn: () => api<{ name: string }[]>(`/api/sources/${source!.id}/containers/${encodeURIComponent(container)}/schemas`),
  });

  const cancel = async () => {
    // a source made here with nothing scheduled yet is a draft: remove it
    if (source && !existing) { try { await del(`/api/sources/${source.id}`); } catch { /* already gone */ } invalidate(); }
    onClose();
  };

  /** Save the draft source (or its edits), then test the connection. */
  const testConnection = async () => {
    if (!type) return toast("Choose a source type.", true);
    if (!form.name.trim()) return toast("Give the source a name.", true);
    setTesting(true); setTest(null);
    try {
      let s = source;
      if (!s) s = await post<Source>("/api/sources", { ...form, source_type: type });
      else if (JSON.stringify(form) !== JSON.stringify(saved)) s = await patch<Source>(`/api/sources/${s.id}`, form);
      setSource(s); setSaved(form); invalidate();
      const r = await post<{ ok: boolean; message: string }>(`/api/sources/${s.id}/test`);
      const n = r.ok ? (await api<{ name: string }[]>(`/api/sources/${s.id}/containers`).catch(() => [])).length : undefined;
      setTest({ ok: r.ok, message: r.message, containers: n });
    } catch (e) { setTest({ ok: false, message: errorText(e) }); }
    finally { setTesting(false); }
  };

  const save = async () => {
    if (!source || !container || !schemas.length) return toast("Choose a catalog and at least one schema.", true);
    setBusy(true);
    try {
      if (!existing && JSON.stringify(form) !== JSON.stringify(saved)) await patch(`/api/sources/${source.id}`, form);
      const made: Schedule[] = [];
      for (const name of schemas) {
        const s = await post<Schedule>("/api/schedules", { source_system_id: source.id, container, schema_name: name, cadence });
        made.push(s);
        await post(`/api/schedules/${s.id}/scan`);
      }
      if (group.on && group.name.trim()) {
        await post<DataProduct>("/api/data-products", { name: group.name.trim(), cadence_source_ids: made.map(s => s.id) })
          .catch(e => toast(`Scans started, but the data product wasn't created: ${errorText(e)}`, true));
      }
      toast(`${pl(made.length, "schema")} scheduled. First scans are running; results wait for review under Scans.`);
      invalidate();
      onClose();
    } catch (e) { toast(errorText(e), true); invalidate(); }
    finally { setBusy(false); }
  };

  const conn = CONNECTION[type];
  const available = new Set(summary?.source_types ?? []);
  const types = Object.entries(PLATFORMS).filter(([k]) => k !== "fake" || available.has("fake"));

  return (
    <Drawer center width={720} open={open} onClose={cancel}
            title={existing ? `Add schemas from ${existing.name}` : type ? `Add a ${platform(type).name} source` : "Add a source"}
            sub="The scanner reads metadata only. It never copies your data."
            foot={<>
              <button type="button" className="btn btn-ghost btn-lg" onClick={cancel}>Cancel</button><div className="flex-1" />
              {!connected && <span className="text-[13px] text-muted max-sm:hidden">Test the connection to choose what to scan</span>}
              <button type="button" className="btn btn-primary btn-lg" disabled={busy || testing || !connected || !schemas.length} onClick={save}>
                {busy ? "Saving…" : "Save & run first scan"}</button>
            </>}>

      {!existing && <>
        <Part title="Source">
          {startType ? (
            <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3">
              <PlatformTile type={type} size={36} />
              <span className="min-w-0 flex-1"><span className="block text-sm font-semibold text-slate-900">{platform(type).name}</span>
                <span className="block text-xs text-muted">{platform(type).full}</span></span>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3" role="group" aria-label="Source type">
              {types.map(([k, p]) => {
                const ready = available.has(k), on = type === k;
                return (
                  <button key={k} type="button" aria-pressed={on} disabled={!ready || !!source} onClick={() => { setType(k); setTest(null); }}
                          className={`flex items-center gap-2.5 rounded-xl p-2.5 text-left enabled:cursor-pointer disabled:opacity-55 ${on ? "border-2 border-brand bg-brand-soft" : "m-px border border-slate-200 bg-white"}`}>
                    <PlatformTile type={k} size={30} />
                    <span className="min-w-0"><span className="block truncate text-[13px] font-semibold text-slate-900">{p.name}</span>
                      <span className="block truncate text-xs text-muted">{ready ? p.kind : "Coming soon"}</span></span>
                  </button>
                );
              })}
            </div>
          )}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1.5"><span className="label">Name</span>
              <input className="input" required maxLength={100} placeholder="Sales lakehouse" value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} /></label>
            <label className="flex flex-col gap-1.5"><span className="label">Description <span className="font-normal text-muted">(optional)</span></span>
              <input className="input" placeholder="What this source holds" value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} /></label>
          </div>
          <label className="flex flex-col gap-1.5"><span className="label">Notes <span className="font-normal text-muted">(optional)</span></span>
            <input className="input" placeholder="Owner team, workspace, anything non-secret" value={form.connection_notes} onChange={e => setForm({ ...form, connection_notes: e.target.value })} /></label>
        </Part>

        <Part title="Connection details">
          {!type ? <p className="hint m-0">Choose a source type to see how it connects.</p> : <>
            <dl className="m-0 grid grid-cols-1 gap-x-6 gap-y-2.5 text-[13px] sm:grid-cols-[auto_1fr]">
              <dt className="text-muted">Signs in with</dt><dd className="m-0 text-slate-800">{conn?.signIn ?? "Set by the server."}</dd>
              {conn && conn.settings.length > 0 && <><dt className="text-muted">Server settings</dt>
                <dd className="m-0 mono text-xs leading-relaxed text-slate-800">{conn.settings.join(", ")}</dd></>}
              {conn?.secret && <><dt className="text-muted">Key Vault secret</dt><dd className="m-0 mono text-xs text-slate-800">{conn.secret}</dd></>}
            </dl>
            <InfoBox>Secrets stay in <b>Azure Key Vault</b>. The scanner reads them at run time with its managed identity; nothing goes into .env or the database.</InfoBox>
          </>}
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn btn-outline btn-lg" disabled={testing || !type} onClick={testConnection}>
              <Icon.bolt size={16} />{testing ? "Testing…" : test ? "Test again" : "Test connection"}</button>
            {!source && <span className="text-xs text-muted">Saves the source as a draft. Cancel removes it.</span>}
          </div>
          {test && (
            <div className={`rounded-xl border px-4 py-3 text-[13px] ${test.ok ? "border-green-200 bg-green-50" : "border-red-200 bg-red-50"}`} role="status">
              <div className={`flex items-center gap-2 font-bold ${test.ok ? "text-green-800" : "text-red-800"}`}>
                {test.ok ? <Icon.check size={16} /> : <Icon.close size={16} />}{test.ok ? "Connected" : "Couldn't connect"}</div>
              <p className={`mt-1.5 mb-0 ${test.ok ? "text-green-900" : "text-red-900"}`}>
                {test.message}{/[.!?]$/.test(test.message) ? "" : "."}{test.containers !== undefined && <> {pl(test.containers, "catalog")} visible.</>}
                {!test.ok && <> Fix the server settings or the secret, then test again.</>}</p>
            </div>
          )}
        </Part>
      </>}

      <Part title="What to scan" off={!connected}>
        <label className="flex flex-col gap-1.5"><span className="label">Catalog / database</span>
          <select className="input" value={container} disabled={!connected || containers.isLoading || !!containers.error}
                  onChange={e => { setContainer(e.target.value); setSchemas([]); }}>
            <option value="">{!connected ? "Test the connection first" : containers.isLoading ? "Reading the source…" : containers.error ? "Couldn't read the source" : "Choose"}</option>
            {containers.data?.map(c => <option key={c.name} value={c.name}>{c.name}</option>)}
          </select>
          {containers.error && <span className="text-xs text-red-800">{containers.error.message}</span>}
        </label>
        {container && (
          <fieldset className="m-0 rounded-xl border border-slate-200 px-3.5 py-3">
            <legend className="px-1 text-[13px] font-semibold">Schemas</legend>
            {schemaList.isLoading && <p className="hint my-1.5">Reading schemas…</p>}
            {schemaList.data && !schemaList.data.length && <p className="hint my-1.5">No schemas in this catalog.</p>}
            <div className="grid max-h-48 grid-cols-1 overflow-y-auto sm:grid-cols-2">
              {schemaList.data?.map(sc => (
                <label key={sc.name} className="mono flex min-h-9 cursor-pointer items-center gap-2.5 text-[13px]">
                  <input type="checkbox" className="h-[18px] w-[18px] shrink-0 accent-brand" checked={schemas.includes(sc.name)}
                         onChange={() => setSchemas(v => v.includes(sc.name) ? v.filter(x => x !== sc.name) : [...v, sc.name])} />
                  <span className="min-w-0 break-all">{sc.name}</span>
                </label>
              ))}
            </div>
          </fieldset>
        )}
      </Part>

      <Part title="Schedule" off={!connected}>
        <div><div className="label mb-2">How often to scan</div>
          <Segmented label="How often to scan" value={cadence} options={CADENCE_OPTIONS} onChange={setCadence} /></div>
        {allowed("products.create") && schemas.length > 0 && (
          <div className="rounded-xl border border-slate-200 px-3.5 py-3">
            <label className={`flex items-start gap-2.5 text-[13px] ${schemas.length > max ? "opacity-50" : "cursor-pointer"}`}>
              <input type="checkbox" className="mt-px h-[18px] w-[18px] accent-brand" disabled={schemas.length > max} checked={group.on && schemas.length <= max}
                     onChange={e => setGroup({ ...group, on: e.target.checked })} />
              <span><b>Group into a data product</b>{Number.isFinite(max) && ` (up to ${max} schemas)`}{schemas.length > max && <span className="hint block">Pick {max} or fewer schemas to group them.</span>}</span>
            </label>
            {group.on && schemas.length <= max && (
              <input className="input mt-2.5" placeholder="Data product name, e.g. Finance Core" value={group.name} onChange={e => setGroup({ ...group, name: e.target.value })} aria-label="Data product name" />
            )}
          </div>
        )}
        <p className="m-0 text-[13px] leading-relaxed text-slate-700"><b>Verify before replacing.</b> Each scan waits as a draft until someone reviews it under Scans, then it replaces what the catalog shows.</p>
      </Part>
    </Drawer>
  );
}

/** One part of the pop-up. `off` greys it out until the connection test passes. */
function Part({ title, off = false, children }: { title: string; off?: boolean; children: ReactNode }) {
  return (
    <section className={`flex flex-col gap-3.5 border-b border-slate-100 pb-5 last:border-0 last:pb-0 ${off ? "opacity-60" : ""}`} aria-disabled={off || undefined}>
      <h3 className="m-0 text-[15px] font-semibold text-slate-900">{title}</h3>
      {children}
    </section>
  );
}
