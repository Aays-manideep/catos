import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { del, patch, post } from "../../lib/api";
import { pl } from "../../lib/format";
import { useDomainTags, useDomains, useInvalidate, useProducts } from "../../lib/queries";
import type { Domain } from "../../lib/types";
import { Empty, PageHeader } from "../../ui/bits";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

// "Levels per LOB" from the CatOS sketch: Supply is the line of business (level 1); the levels under it
// narrow it down. Each entry is [name, parent name].
const SKETCH: [string, string | null][] = [
  ["Supply", null], ["Inventory", "Supply"], ["Manufacturing", "Supply"], ["Waste", "Manufacturing"],
  ["End-to-end", "Supply"], ["Master data", "End-to-end"],
];
const MAX_LEVELS = 6;
const LEVEL_TONE = ["bg-[#1B222D] text-accent", "bg-brand-soft text-brand", "bg-sky-100 text-sky-800",
                    "bg-amber-100 text-amber-900", "bg-violet-100 text-violet-800", "bg-slate-200 text-slate-800"];

/**
 * Domain management: each line of business and the levels under it, as a tree (levels 1 to 6).
 * A table lands in a domain by its own 'domain' tag, or else by its data product's domain.
 * Only admins see this page.
 */
export function DomainsPage() {
  const q = useDomains();
  const domains = q.data ?? [];
  const products = useProducts().data ?? [];
  const tagValues = useDomainTags().data ?? [];
  const [form, setForm] = useState<{ open: boolean; edit?: Domain; parent?: Domain }>({ open: false });
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const invalidate = useInvalidate();
  const unassigned = products.filter(p => !p.domain);
  const unmatched = tagValues.filter(v => v.domain_id === null);
  const lobs = domains.filter(d => d.level === 1);
  const byName = new Map(domains.map(d => [d.name.toLowerCase(), d]));
  // the sketch's six exist but nothing is arranged yet: offer to arrange them
  const canArrange = SKETCH.every(([n]) => byName.has(n.toLowerCase())) && SKETCH.some(([n, p]) => p && !byName.get(n.toLowerCase())!.parent_id);

  const run = async (work: () => Promise<void>, done: string) => {
    setBusy(true);
    try { await work(); toast(done); } catch (e) { toast(errorText(e), true); } finally { setBusy(false); invalidate(); }
  };
  const addSketch = () => run(async () => {
    const ids = new Map(domains.map(d => [d.name.toLowerCase(), d.id]));
    for (const [name, parent] of SKETCH) {
      const parent_id = parent ? ids.get(parent.toLowerCase()) : undefined;
      const have = ids.get(name.toLowerCase());
      if (have) { if (parent_id) await patch(`/api/domains/${have}`, { parent_id }); }
      else ids.set(name.toLowerCase(), (await post<Domain>("/api/domains", { name, parent_id, data_product_ids: [] })).id);
    }
  }, "Arranged in the suggested layout: Supply, with Inventory, Manufacturing and End-to-end under it.");
  const createFromTag = (value: string) => run(async () => { await post("/api/domains", { name: value, data_product_ids: [] }); },
    `Created ${value} as a line of business. Edit it to put it under another level.`);
  const remove = (d: Domain) => {
    const kids = d.child_count ? ` The ${pl(d.child_count, "level")} under it move up one level.` : "";
    if (!confirm(`Delete ${d.name}? Its data products stay, without a domain.${kids}`)) return;
    run(async () => { await del(`/api/domains/${d.id}`); }, `${d.name} deleted.`);
  };

  return (
    <>
      <PageHeader title="Domains" hint="Each line of business and its levels, from level 1 down. A table goes where its own 'domain' tag says, otherwise where its data product sits.">
        <button type="button" className="btn btn-primary btn-lg" onClick={() => setForm({ open: true })}><Icon.plus size={16} />New line of business</button>
      </PageHeader>

      {canArrange && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-sky-200 bg-sky-50 px-5 py-3.5 text-sm text-sky-900">
          <span className="min-w-0 flex-1">These domains are all at level 1. The suggested layout puts Inventory, Manufacturing and End-to-end under Supply, Waste under Manufacturing, and Master data under End-to-end.</span>
          <button type="button" className="btn btn-secondary h-auto min-h-10 py-2 whitespace-normal" disabled={busy} onClick={addSketch}>Use the suggested layout</button>
        </div>
      )}

      {!q.isLoading && !domains.length && (
        <div className="card"><Empty title="No lines of business yet">
          Start with a suggested layout, or create your own.
          <div className="mx-auto mt-3 w-fit text-left text-[13px]"><SketchPreview /></div>
          <div className="mt-4"><button type="button" className="btn btn-secondary" disabled={busy} onClick={addSketch}>{busy ? "Adding…" : "Use the suggested layout"}</button></div>
        </Empty></div>
      )}

      {lobs.map(lob => (
        <section key={lob.id} aria-labelledby={`lob-${lob.id}`} className="card overflow-hidden">
          <h2 id={`lob-${lob.id}`} className="sr-only">{lob.name}</h2>
          <ul aria-label={`${lob.name} and its levels`} className="m-0 list-none p-0">
            {domains.filter(d => d.path[0] === lob.name && (d.id === lob.id || d.path.length > 1)).map(d => (
              <DomainRow key={d.id} d={d} busy={busy}
                         onEdit={() => setForm({ open: true, edit: d })} onAdd={() => setForm({ open: true, parent: d })} onDelete={() => remove(d)} />
            ))}
          </ul>
        </section>
      ))}

      {tagValues.length > 0 && (
        <section aria-labelledby="tags-h" className="card overflow-hidden">
          <div className="border-b border-slate-100 px-5 py-4">
            <h2 id="tags-h" className="m-0 text-[15px] font-semibold">Domain tags found on tables</h2>
            <p className="hint mt-1 mb-0 text-[13px]">From the 'domain' tag on each table in the source. A tag that matches a domain's name, at any level, puts the table there.</p>
          </div>
          <ul className="m-0 list-none p-0">
            {tagValues.map(v => {
              const match = domains.find(d => d.id === v.domain_id);
              return (
                <li key={v.value} className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3 text-sm last:border-b-0">
                  <span className="tag bg-slate-100 font-normal text-slate-700"><span className="text-muted">domain:</span><b className="font-semibold text-slate-800">{v.value}</b></span>
                  <span className="text-muted">{pl(v.table_count, "table")}</span>
                  <span className="flex-1" />
                  {match ? <span className="flex items-center gap-1.5 text-green-800"><Icon.check size={16} />In {match.path.join(" › ")}</span>
                    : <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={() => createFromTag(v.value)}>Create domain {v.value}</button>}
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {domains.length > 0 && unassigned.length > 0 && (
        <p className="hint m-0 text-sm">{pl(unassigned.length, "data product")} not in a domain yet: {unassigned.map(p => p.name).join(", ")}.</p>
      )}
      {unmatched.length > 0 && !domains.length && <p className="hint m-0 text-sm">Tables already carry {pl(unmatched.length, "domain tag value")}; create those after the lines of business.</p>}

      <DomainForm open={form.open} edit={form.edit} parent={form.parent} domains={domains} onClose={() => setForm({ open: false })} />
    </>
  );
}

/** One domain in the tree: level badge, indent by level, its products and tables, and actions. */
function DomainRow({ d, busy, onEdit, onAdd, onDelete }: { d: Domain; busy: boolean; onEdit: () => void; onAdd: () => void; onDelete: () => void }) {
  const top = d.level === 1;
  return (
    <li className={`flex flex-wrap items-start gap-x-3 gap-y-2 border-b border-slate-100 py-3.5 pr-5 last:border-b-0 ${top ? "bg-[#FBFCFD]" : ""}`}
        style={{ paddingLeft: `${20 + (d.level - 1) * 28}px` }}>
      {!top && <span aria-hidden="true" className="mt-1.5 -ml-3 h-3 w-3 shrink-0 rounded-bl border-b-2 border-l-2 border-slate-300" />}
      <span className={`mt-0.5 shrink-0 rounded-md px-1.5 py-0.5 text-[11px] font-bold ${LEVEL_TONE[d.level - 1] ?? LEVEL_TONE[5]}`}>L{d.level}</span>
      <div className="min-w-[200px] flex-1">
        <div className={`${top ? "text-base" : "text-sm"} font-semibold`}>{d.name}
          <span className="sr-only">, level {d.level}{top ? ", line of business" : ""}</span></div>
        <div className="mt-0.5 text-xs text-muted">
          {d.owner ? `Owned by ${d.owner}` : "No owner set"}
          {d.description && <> · {d.description}</>}
        </div>
        {d.products.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1.5">{d.products.map(p => (
            <Link key={p.id} to={`/products?q=${encodeURIComponent(p.name)}`}
                  className="hit inline-flex min-h-6 items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs font-medium">
              <Icon.product size={13} />{p.name}</Link>))}</div>
        )}
      </div>
      <div className="text-right text-xs text-muted">
        <div><b className="font-semibold text-slate-800">{pl(d.table_count, "table")}</b> here</div>
        {d.child_count > 0 && <div>{pl(d.total_table_count, "table")} with the levels below</div>}
      </div>
      {d.can_manage && (
        <span className="flex gap-1.5">
          {d.level < MAX_LEVELS && <button type="button" className="btn btn-secondary btn-sm" disabled={busy} onClick={onAdd} aria-label={`Add a level under ${d.name}`}><Icon.plus size={14} />Level</button>}
          <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit} aria-label={`Edit ${d.name}`}>Edit</button>
          <button type="button" className="btn btn-danger btn-sm" disabled={busy} onClick={onDelete} aria-label={`Delete ${d.name}`}>Delete</button>
        </span>
      )}
    </li>
  );
}

function SketchPreview() {
  return (
    <ul className="m-0 list-none p-0">
      {SKETCH.map(([name, parent]) => {
        const depth = parent ? (SKETCH.find(([n]) => n === parent)![1] ? 2 : 1) : 0;
        return <li key={name} style={{ paddingLeft: depth * 18 }} className="py-0.5"><span className="mr-1.5 text-[11px] font-bold text-muted">L{depth + 1}</span>{name}</li>;
      })}
    </ul>
  );
}

/** New domain (a line of business, or a level under one), or edit one: name, where it sits, owner, products. */
function DomainForm({ open, edit, parent, domains, onClose }: { open: boolean; edit?: Domain; parent?: Domain; domains: Domain[]; onClose: () => void }) {
  const products = useProducts(open).data ?? [];
  const toast = useToast();
  const invalidate = useInvalidate();
  const [f, setF] = useState({ name: "", owner: "", description: "", parent: "" });
  const [picked, setPicked] = useState<number[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) {
      setF({ name: edit?.name ?? "", owner: edit?.owner ?? "", description: edit?.description ?? "",
             parent: String(edit?.parent_id ?? parent?.id ?? "") });
      setPicked(edit?.products.map(p => p.id) ?? []);
    }
  }, [open, edit, parent]);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF(v => ({ ...v, [k]: e.target.value }));
  // where it can go: not under itself or its own levels, and not so deep it would pass level 6
  const below = useMemo(() => new Set(edit ? domains.filter(d => d.path.length > edit.path.length && edit.path.every((n, i) => d.path[i] === n)).map(d => d.id) : []), [edit, domains]);
  const height = edit ? Math.max(0, ...domains.filter(d => below.has(d.id)).map(d => d.level - edit.level)) : 0;
  const places = domains.filter(d => d.id !== edit?.id && !below.has(d.id) && d.level + 1 + height <= MAX_LEVELS);
  const level = f.parent ? (domains.find(d => String(d.id) === f.parent)?.level ?? 0) + 1 : 1;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const where = f.parent ? { parent_id: Number(f.parent) } : edit ? { clear_parent: true } : {};
    const body = { name: f.name, owner: f.owner, description: f.description, data_product_ids: picked, ...where };
    try {
      const d = edit ? await patch<Domain>(`/api/domains/${edit.id}`, body) : await post<Domain>("/api/domains", body);
      toast(`${edit ? "Saved" : "Created"} ${d.path.join(" › ")}, level ${d.level}.`);
      onClose();
    } catch (err) { toast(errorText(err), true); }
    finally { setSaving(false); }
    invalidate();
  };

  const title = edit ? `Edit ${edit.name}` : parent ? `New level under ${parent.name}` : "New line of business";
  return (
    <Drawer open={open} onClose={onClose} title={title}
            sub="Level 1 is the line of business. Each level under it narrows it down, up to level 6."
            foot={<><button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>Cancel</button><div className="flex-1" />
                    <button type="submit" form="domain-form" className="btn btn-primary btn-lg" disabled={saving}>{edit ? "Save changes" : "Create"}</button></>}>
      <form id="domain-form" onSubmit={submit} className="flex flex-col gap-[18px]">
        <label className="flex flex-col gap-1.5"><span className="label">Name</span>
          <input className="input" required maxLength={100} placeholder={level === 1 ? "Supply" : "Inventory"} value={f.name} onChange={set("name")} /></label>
        <label className="flex flex-col gap-1.5"><span className="label">Sits under</span>
          <select className="input" value={f.parent} onChange={set("parent")} aria-describedby="lvl-hint">
            <option value="">Nothing: it's a line of business (level 1)</option>
            {places.map(d => <option key={d.id} value={d.id}>{d.path.join(" › ")} (level {d.level})</option>)}
          </select>
          <span id="lvl-hint" className="hint text-xs">This will be level {level}.{edit && edit.child_count ? ` The ${pl(edit.child_count, "level")} under it move with it.` : ""}</span></label>
        <label className="flex flex-col gap-1.5"><span className="label">Owner</span>
          <input className="input" placeholder="Team or person responsible" value={f.owner} onChange={set("owner")} /></label>
        <label className="flex flex-col gap-1.5"><span className="label">Description</span>
          <textarea className="input" placeholder="What this part of the business covers" value={f.description} onChange={set("description")} /></label>
        <fieldset className="m-0 rounded-xl border border-slate-200 px-3.5 py-3">
          <legend className="px-1 text-[13px] font-semibold">Data products</legend>
          {!products.length && <p className="hint my-1.5">Create a data product first, under Data products.</p>}
          {products.map(p => {
            const checked = picked.includes(p.id);
            const elsewhere = p.domain && p.domain.id !== edit?.id ? p.domain.name : null;
            return (
              <label key={p.id} className="flex cursor-pointer items-center gap-2.5 py-1.5 text-[13px]">
                <input type="checkbox" className="h-[18px] w-[18px] accent-brand" checked={checked}
                       onChange={() => setPicked(v => checked ? v.filter(x => x !== p.id) : [...v, p.id])} />
                <span className="font-semibold">{p.name}</span>
                <span className="text-muted">{pl(p.table_count, "table")}{elsewhere && (checked ? ` · moves from ${elsewhere}` : ` · in ${elsewhere}`)}</span>
              </label>
            );
          })}
        </fieldset>
      </form>
    </Drawer>
  );
}
