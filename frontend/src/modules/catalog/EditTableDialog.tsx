import { useEffect, useId, useState, type FormEvent, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError, patch } from "../../lib/api";
import { useCatalog } from "../../lib/queries";
import type { Badge, TableDetail } from "../../lib/types";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

const MAX_DESCRIPTION = 4000;
const BADGES: { value: Badge | ""; label: string; hint: string }[] = [
  { value: "", label: "No badge", hint: "" },
  { value: "certified", label: "Certified", hint: "The right table to use. Checked and looked after." },
  { value: "deprecated", label: "Deprecated", hint: "Don't build new things on it. Point people to what replaces it." },
];

/**
 * Edit what CatOS says about a table: description, badge, tags and the table's own owners.
 * Only what changed is sent; the server records each change in the audit log.
 */
export function EditTableDialog({ t, open, onClose }: { t: TableDetail; open: boolean; onClose: () => void }) {
  const toast = useToast();
  const qc = useQueryClient();
  const tables = useCatalog("").data ?? [];
  const listId = useId();
  const [description, setDescription] = useState("");
  const [badge, setBadge] = useState<Badge | "">("");
  const [note, setNote] = useState("");
  const [replacedBy, setReplacedBy] = useState("");
  const [tags, setTags] = useState<string[]>([]);
  const [owners, setOwners] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState("");
  const catosText = t.description_from === "catos" ? t.description ?? "" : "";

  // fill the form when it opens (not when the table reloads behind it, so nothing typed is lost)
  useEffect(() => {
    if (!open) return;
    setDescription(catosText); setBadge(t.badge ?? ""); setNote(t.badge_note ?? "");
    setReplacedBy(t.replaced_by ?? ""); setTags(t.labels); setOwners(t.table_owners); setConflict("");
  }, [open]);

  const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = {};
    if (description.trim() !== catosText) body.description = description.trim();
    if ((badge || null) !== t.badge || note.trim() !== (t.badge_note ?? "") || (badge === "deprecated" && replacedBy.trim() !== (t.replaced_by ?? ""))) {
      body.badge = badge || null;
      body.badge_note = badge ? note.trim() || null : null;
      body.replaced_by = badge === "deprecated" ? replacedBy.trim() || null : null;
    }
    if (!same(tags, t.labels)) body.tags = tags;
    if (!same(owners, t.table_owners)) body.owners = owners;
    if (!Object.keys(body).length) { onClose(); return; }
    body.version = t.curation.version;        // the server refuses if someone saved since this page loaded
    setSaving(true);
    try {
      const updated = await patch<TableDetail>(`/api/catalog/tables/${t.id}/notes`, body);
      qc.setQueryData(["table", t.id], updated);
      qc.invalidateQueries({ queryKey: ["catalog"] });
      toast("Saved.");
      onClose();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflict(err.message);                         // keep what they typed; load the other person's version
        qc.invalidateQueries({ queryKey: ["table", t.id] });
      } else toast(errorText(err), true);
    }
    finally { setSaving(false); }
  };

  return (
    <Drawer open={open} onClose={onClose} center width={620} title={`Edit ${t.table_name}`}
            sub="What you write here is shown to everyone in CatOS. The source itself isn't changed."
            foot={<><button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>Cancel</button><div className="flex-1" />
                    <button type="submit" form="table-notes" className="btn btn-primary btn-lg" disabled={saving}>{saving ? "Saving…" : "Save changes"}</button></>}>
      <form id="table-notes" onSubmit={submit} className="flex flex-col gap-[22px]">
        {conflict && (
          <div role="alert" className="flex gap-2.5 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-[13.5px] text-amber-950">
            <span className="mt-0.5 text-amber-800"><Icon.warn size={17} /></span><span>{conflict}</span>
          </div>)}
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${listId}-d`} className="label">Description</label>
          <textarea id={`${listId}-d`} aria-describedby={`${listId}-dh`} className="input h-auto min-h-[110px] resize-y py-2.5 leading-relaxed"
                    maxLength={MAX_DESCRIPTION} value={description}
                    placeholder="What's in this table, what one row means, and what it's good for."
                    onChange={e => setDescription(e.target.value)} />
          <span id={`${listId}-dh`} className="hint flex justify-between gap-3">
            <span>{t.source_description ? "Shown instead of the source's description. Leave empty to show the source's again." : "The source has no description for this table."}</span>
            <span aria-hidden="true" className="shrink-0">{description.length}/{MAX_DESCRIPTION}</span></span>
          {t.source_description && <span className="rounded-lg bg-slate-50 px-3 py-2 text-[13px] text-slate-700"><span className="font-semibold">From the source: </span>{t.source_description}</span>}
        </div>

        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="label mb-1.5 p-0">Badge</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {BADGES.map(b => (
              <label key={b.value} className={`flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2.5 text-sm font-medium ${badge === b.value ? "border-brand bg-brand-soft" : "border-slate-200 hover:border-slate-300"}`}>
                <input type="radio" name="badge" value={b.value} checked={badge === b.value} onChange={() => setBadge(b.value)} className="accent-[var(--color-brand)]" />
                {b.value === "certified" ? <Icon.seal size={16} /> : b.value === "deprecated" ? <Icon.warn size={16} /> : null}{b.label}
              </label>))}
          </div>
          {badge && <p className="hint m-0">{BADGES.find(b => b.value === badge)?.hint}</p>}
        </fieldset>

        {badge && (
          <label className="flex flex-col gap-1.5">
            <span className="label">{badge === "certified" ? "What it's good for" : "Why it's deprecated"} <span className="font-normal text-muted">(optional)</span></span>
            <input className="input" maxLength={500} value={note} onChange={e => setNote(e.target.value)}
                   placeholder={badge === "certified" ? "e.g. The source of truth for monthly revenue" : "e.g. Replaced by the new orders model in March"} />
          </label>
        )}
        {badge === "deprecated" && (
          <label className="flex flex-col gap-1.5">
            <span className="label">Use this table instead <span className="font-normal text-muted">(optional)</span></span>
            <input className="input mono text-[13px]" list={listId} value={replacedBy} onChange={e => setReplacedBy(e.target.value)}
                   placeholder="Start typing a table name" autoComplete="off" />
            <datalist id={listId}>{tables.filter(x => x.full_name !== t.full_name).slice(0, 2000).map(x => <option key={x.id} value={x.full_name} />)}</datalist>
            <span className="hint">People opening this table get a link to it.</span>
          </label>
        )}

        <ChipInput label="Tags" values={tags} onChange={setTags} max={20} maxLength={50}
                   placeholder="e.g. finance, gold, pii" hint="Press Enter or a comma after each tag." />
        <ChipInput label="Table owners" values={owners} onChange={setOwners} max={20} maxLength={255} email
                   placeholder="name@company.com"
                   hint="Named owners are shown first and can edit this table. The data product's owners still apply." />
      </form>
    </Drawer>
  );
}

/** A text box that turns what you type into removable chips (tags, or email addresses). */
function ChipInput({ label, values, onChange, placeholder, hint, max, maxLength, email = false }: {
  label: string; values: string[]; onChange: (v: string[]) => void; placeholder: string; hint: string;
  max: number; maxLength: number; email?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const add = (raw: string) => {
    const parts = raw.split(/[,;\n]/).map(s => s.trim()).filter(Boolean);
    if (!parts.length) return true;
    const next = [...values];
    for (const p0 of parts) {
      const p = email ? p0.toLowerCase() : p0.replace(/\s+/g, " ");
      if (email && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(p)) { setError(`"${p0}" doesn't look like an email address.`); return false; }
      if (!next.some(v => v.toLowerCase() === p.toLowerCase())) next.push(p);
    }
    if (next.length > max) { setError(`At most ${max}.`); return false; }
    onChange(next); setError(""); return true;
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); if (add(text)) setText(""); }
    else if (e.key === "Backspace" && !text && values.length) onChange(values.slice(0, -1));
  };
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="label">{label}</label>
      <div className="input flex h-auto min-h-[44px] flex-wrap items-center gap-1.5 py-1.5 focus-within:outline-[3px] focus-within:outline-offset-2 focus-within:outline-brand focus-within:outline-solid">
        {values.map(v => (
          <span key={v} className="tag gap-1 bg-indigo-50 pr-1 font-medium text-indigo-900">{v}
            <button type="button" className="grid h-6 w-6 cursor-pointer place-items-center rounded-full border-0 bg-transparent text-indigo-900 hover:bg-indigo-100"
                    aria-label={`Remove ${v}`} onClick={() => onChange(values.filter(x => x !== v))}><Icon.close size={11} /></button></span>))}
        <input id={id} className="min-w-[160px] flex-1 border-0 bg-transparent p-1 text-sm outline-none" value={text} maxLength={maxLength}
               placeholder={values.length ? "" : placeholder} aria-describedby={`${id}-h`} aria-invalid={!!error || undefined}
               onChange={e => { setText(e.target.value); setError(""); }} onKeyDown={onKey}
               onBlur={() => { if (text.trim() && add(text)) setText(""); }} />
      </div>
      <span id={`${id}-h`} className={error ? "text-[13px] font-medium text-red-800" : "hint"} role={error ? "alert" : undefined}>{error || hint}</span>
    </div>
  );
}
