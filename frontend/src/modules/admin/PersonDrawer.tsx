import { useEffect, useState, type FormEvent } from "react";
import { patch, post } from "../../lib/api";
import { useProducts } from "../../lib/queries";
import type { Person, Role, RoleKey } from "../../lib/types";
import { Drawer } from "../../ui/Drawer";
import { errorText, useToast } from "../../ui/Toast";

type ProductRole = "product_owner" | "data_steward";

// Add or edit a person. Product owner and data steward are per data product: tick the role, then its products.
export function PersonDrawer({ open, person, roles, onClose, onSaved }: {
  open: boolean; person?: Person; roles: Role[]; onClose: () => void; onSaved: () => void;
}) {
  const toast = useToast();
  const products = useProducts(open).data ?? [];
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [picked, setPicked] = useState<Set<RoleKey>>(new Set());
  const [assigned, setAssigned] = useState<Record<ProductRole, Set<number>>>({ product_owner: new Set(), data_steward: new Set() });
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setEmail(person?.email ?? ""); setName(person?.display_name ?? ""); setPicked(new Set(person?.roles ?? []));
    setAssigned({ product_owner: new Set(person?.products.product_owner.map(p => p.id)), data_steward: new Set(person?.products.data_steward.map(p => p.id)) });
  }, [open, person]);

  const toggleRole = (r: RoleKey) => setPicked(s => { const n = new Set(s); n.has(r) ? n.delete(r) : n.add(r); return n; });
  const toggleProduct = (role: ProductRole, id: number) =>
    setAssigned(a => { const n = new Set(a[role]); n.has(id) ? n.delete(id) : n.add(id); return { ...a, [role]: n }; });

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const roleList = [...picked];
    const products = {   // only for the per-product roles the person actually has
      product_owner: picked.has("product_owner") ? [...assigned.product_owner] : [],
      data_steward: picked.has("data_steward") ? [...assigned.data_steward] : [],
    };
    setSaving(true);
    try {
      if (person) { await patch(`/api/admin/users/${person.id}`, { display_name: name.trim(), roles: roleList, products }); toast("Saved."); }
      else {
        const u = await post<Person>("/api/admin/users", { email: email.trim(), display_name: name.trim() || null, roles: roleList, products });
        toast(roleList.length ? `${u.email} added.` : `${u.email} added with no role. They see nothing until you give them one.`);
      }
      onClose(); onSaved();
    } catch (err) { toast(errorText(err), true); }
    finally { setSaving(false); }
  };

  return (
    <Drawer open={open} onClose={onClose} title={person ? `Edit ${person.display_name || person.email}` : "Add a person"}
            sub="Use their work email, the one they sign in to Microsoft with."
            foot={<><button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>Cancel</button><div className="flex-1" />
                    <button type="submit" form="person-form" className="btn btn-primary btn-lg" disabled={saving}>{person ? "Save changes" : "Add person"}</button></>}>
      <form id="person-form" onSubmit={submit} className="flex flex-col gap-[18px]">
        <label className="flex flex-col gap-1.5"><span className="label">Work email</span>
          <input className="input" type="email" required maxLength={200} placeholder="name@aaysanalytics.com" autoComplete="off" disabled={!!person} value={email} onChange={e => setEmail(e.target.value)} /></label>
        <label className="flex flex-col gap-1.5"><span className="label">Name</span>
          <input className="input" maxLength={100} placeholder="How their name shows in the app" value={name} onChange={e => setName(e.target.value)} /></label>
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="label mb-2">Roles</legend>
          {roles.map(r => {
            const on = picked.has(r.key);
            return (
              <div key={r.key} className={`rounded-xl border bg-white ${on ? "border-brand ring-1 ring-brand" : "border-slate-200"}`}>
                <label className="flex cursor-pointer items-start gap-2.5 px-3.5 py-3">
                  <input type="checkbox" className="mt-0.5 h-[18px] w-[18px] accent-brand" value={r.key} checked={on} onChange={() => toggleRole(r.key)} />
                  <span><span className="block text-sm font-semibold">{r.label}</span><span className="block text-[12.5px] text-muted">{r.description}</span></span>
                </label>
                {r.per_product && on && (
                  <div className="mx-3.5 mb-3 ml-[42px] max-h-44 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5">
                    {products.length ? products.map(p => (
                      <label key={p.id} className="flex cursor-pointer items-center gap-2.5 py-1 text-[13px]">
                        <input type="checkbox" className="h-4 w-4 accent-brand" checked={assigned[r.key as ProductRole].has(p.id)} onChange={() => toggleProduct(r.key as ProductRole, p.id)} />
                        {p.name}
                      </label>))
                      : <p className="hint my-1">No data products yet. Create one first, then assign it here.</p>}
                  </div>
                )}
              </div>
            );
          })}
        </fieldset>
      </form>
    </Drawer>
  );
}
