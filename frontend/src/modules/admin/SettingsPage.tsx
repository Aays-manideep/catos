import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useSession } from "../../app/session";
import { del, patch } from "../../lib/api";
import { initials, personName, ROLE_LABEL } from "../../lib/format";
import { usePeople, useRoles } from "../../lib/queries";
import type { Permission, PermissionValue, Person } from "../../lib/types";
import { CardHead, Empty, PageHeader, Status } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { Menu } from "../../ui/Menu";
import { errorText, useToast } from "../../ui/Toast";
import { PersonDrawer } from "./PersonDrawer";

// The role matrix columns, in order. Keys are the server's permission names.
const PERM_COLUMNS: [Permission, string][] = [
  ["catalog.view", "Discover tables"], ["sources.manage", "Sources & scans"], ["scans.verify", "Verify scans"],
  ["products.create", "Create products"], ["products.manage", "Edit products"], ["products.certify", "Certify products"], ["domains.manage", "Domains"], ["access.decide", "Access requests"],
  ["catalog.curate", "Describe & badge tables"], ["users.manage", "People & roles"],
];
const PermCell = ({ v }: { v?: PermissionValue }) =>
  v === true ? <span className="tag bg-green-100 text-green-800">Yes</span>
  : v === "scoped" ? <span className="tag bg-amber-100 text-amber-800" title="Only for the data products assigned to them">Their products</span>
  : <span className="text-xs text-slate-500">No</span>;

export function SettingsPage() {
  const { me } = useSession();
  const people = usePeople().data ?? [];
  const roles = useRoles().data ?? [];
  const toast = useToast();
  const qc = useQueryClient();
  const [drawer, setDrawer] = useState<{ open: boolean; person?: Person }>({ open: false });
  const changed = () => qc.invalidateQueries();      // also refreshes the "Switch person" list

  const toggle = async (u: Person) => {
    try { await patch(`/api/admin/users/${u.id}`, { is_active: !u.is_active });
      toast(u.is_active ? `${u.email} deactivated. They can't use the app until reactivated.` : `${u.email} reactivated.`); }
    catch (e) { toast(errorText(e), true); }
    changed();
  };
  const remove = async (u: Person) => {
    if (!confirm(`Remove ${u.email}? They lose access and their product assignments.`)) return;
    try { await del(`/api/admin/users/${u.id}`); toast(`${u.email} removed.`); } catch (e) { toast(errorText(e), true); }
    changed();
  };

  return (
    <>
      <PageHeader title="User management" hint="Who can use CatOS and what they can do. People who sign in without a role see nothing.">
        <button type="button" className="btn btn-primary btn-lg" onClick={() => setDrawer({ open: true })}><Icon.plus size={16} />Add person</button>
      </PageHeader>
      <section className="card overflow-hidden">
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={"People and their roles"}><table className="tbl min-w-[760px]"><caption className="sr-only">{"People and their roles"}</caption>
            <thead><tr><th>Person</th><th>Roles</th><th>Data products</th><th>Status</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {!people.length && <tr><td colSpan={5}><Empty title="Nobody added yet">Use Add person.</Empty></td></tr>}
              {people.map(u => {
                const self = u.email === me?.email, name = personName(u);
                const owns = u.products.product_owner, stewards = u.products.data_steward;
                const scopedButEmpty = u.roles.some(r => (r === "product_owner" || r === "data_steward") && !u.products[r].length);
                return (
                  <tr key={u.id} className={u.is_active ? "" : "bg-slate-50"}>
                    <td><div className="flex items-center gap-3">
                      <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-200 text-xs font-semibold text-slate-700">{initials(name)}</span>
                      <div className="min-w-0"><div className="truncate font-semibold">{name}{self && <span className="font-normal text-muted"> (you)</span>}</div>
                        <div className="truncate text-xs text-muted">{u.email}</div></div></div></td>
                    <td><div className="flex flex-wrap gap-1">{u.roles.length ? u.roles.map(r => <span key={r} className="tag bg-slate-100 text-slate-700">{ROLE_LABEL[r] ?? r}</span>) : <span className="text-xs text-muted">No role</span>}</div></td>
                    <td className="text-xs text-muted">
                      {owns.length > 0 && <div>Owns {owns.map(p => p.name).join(", ")}</div>}
                      {stewards.length > 0 && <div>Stewards {stewards.map(p => p.name).join(", ")}</div>}
                      {!owns.length && !stewards.length && (scopedButEmpty ? "No products assigned yet" : "—")}
                    </td>
                    <td>{u.is_active ? <Status tone="ok">Active</Status> : <Status tone="idle">Deactivated</Status>}</td>
                    <td className="text-right">
                      <Menu label={`Actions for ${u.email}`} items={[
                        { label: "Edit", onSelect: () => setDrawer({ open: true, person: u }) },
                        ...(self ? [] : [
                          { label: u.is_active ? "Deactivate" : "Reactivate", onSelect: () => toggle(u) },
                          { label: "Remove", danger: true, onSelect: () => remove(u) },
                        ]),
                      ]} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="border-t border-slate-100 px-5 py-3 text-[13px] text-muted">{activeText(people.filter(p => p.is_active).length)}{people.some(p => !p.is_active) ? ` · ${people.filter(p => !p.is_active).length} deactivated` : ""}</div>
      </section>

      <section className="card overflow-hidden">
        <CardHead title="What each role can do"><span className="text-xs text-muted">"Their products" = only the data products assigned to them</span></CardHead>
        <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={"What each role can do"}><table className="tbl min-w-[860px]"><caption className="sr-only">{"What each role can do"}</caption>
            <thead><tr><th>Role</th>{PERM_COLUMNS.map(([k, label]) => <th key={k} className="text-center">{label}</th>)}</tr></thead>
            <tbody>{roles.map(r => (
              <tr key={r.key}><td><div className="font-semibold">{r.label}</div><div className="mt-0.5 max-w-[260px] text-xs text-muted">{r.description}</div></td>
                {PERM_COLUMNS.map(([k]) => <td key={k} className="text-center"><PermCell v={r.permissions[k]} /></td>)}</tr>))}
            </tbody>
          </table>
        </div>
      </section>

      <PersonDrawer open={drawer.open} person={drawer.person} roles={roles} onClose={() => setDrawer({ open: false })} onSaved={changed} />
    </>
  );
}

const activeText = (n: number) => `${n} active ${n === 1 ? "person" : "people"}`;
