import { useId, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { actingAs } from "../lib/api";
import { initials, personName, ROLE_LABEL, rolesText } from "../lib/format";
import type { RoleKey } from "../lib/types";
import { Icon } from "../ui/Icons";
import { usePopover } from "../ui/popover";
import { useToast } from "../ui/Toast";
import { useSession } from "./session";
import { adminTabs, usePages } from "./Layout";

/* Top right of every page: who you are, and what you can do about it.
   A disclosure (button + panel), not an ARIA menu, because the panel holds text as well as actions.
   Laptop (AUTH_MODE=dev): "See the app as" lists the test people. On Azure: "Sign out". */
export function AccountMenu() {
  const { me, devUsers, switchTo } = useSession();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  usePopover(open, () => setOpen(false), button, panel);
  const pages = usePages();
  if (!me) return null;

  // The design's dropdown: Services, Customise, Playbooks, Admin. Each shows only if this person can open it.
  const has = (path: string) => pages.some(p => p.path === path);
  const admin = adminTabs(pages)[0];
  const links: [string, string, ReactNode][] = [
    ...(has("/me") ? [["/me", "MyCat", <Icon.user size={16} />] as [string, string, ReactNode]] : []),
    ...(has("/admin/services") ? [["/admin/services", "Services", <Icon.services size={16} />] as [string, string, ReactNode]] : []),
    ...(has("/customise") ? [["/customise", "Customise", <Icon.brush size={16} />] as [string, string, ReactNode]] : []),
    ...(has("/playbooks") ? [["/playbooks", "Playbooks", <Icon.playbook size={16} />] as [string, string, ReactNode]] : []),
    ...(admin ? [[admin.path, "Admin portal", <Icon.admin size={16} />] as [string, string, ReactNode]] : []),
  ];

  const dev = me.auth_mode === "dev";
  const name = me.email ? personName(me) : dev ? "Nobody picked" : "Not signed in";
  const role = !me.email ? (dev ? "Pick a person to start" : "") : me.roles.length ? rolesText(me.roles) : "No role yet";
  const current = actingAs() || me.email || "";

  const pick = async (email: string) => {
    setOpen(false);
    button.current?.focus();
    await switchTo(email);
    toast(email ? `Now seeing the app as ${personName({ email, display_name: devUsers.find(u => u.email === email)?.display_name })}.`
                : "Nobody picked. This is what someone without access sees.");
  };
  const people = [...devUsers];
  if (current && !people.some(u => u.email === current)) people.push({ email: current, display_name: null, roles: [] });

  return (
    <div className="relative">
      <button ref={button} type="button" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen(o => !o)}
              className="flex h-10 shrink-0 cursor-pointer items-center gap-2.5 rounded-lg border border-transparent bg-transparent pr-2 pl-1.5 text-left hover:bg-slate-100">
        <Avatar label={me.email ? initials(name) : "?"} />
        <span className="min-w-0 max-sm:sr-only">
          <span className="block max-w-[180px] truncate text-[13px] leading-tight font-semibold text-slate-900">{name}</span>
          <span className="block max-w-[180px] truncate text-[11.5px] leading-tight text-muted" title={role}>{role}</span>
        </span>
        <span className="sr-only">, account menu</span>
        {dev && <span className="rounded-md bg-amber-100 px-1.5 py-0.5 text-[10.5px] font-bold text-amber-900 max-sm:hidden">Test</span>}
        <span className="text-muted"><Icon.chevron size={14} /></span>
      </button>

      {open && (
        <div ref={panel} id={panelId} role="group" aria-label="Account"
             className="menu-pop absolute right-0 z-40 flex w-[min(340px,calc(100vw-24px))] switch-menu-h flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xl">
          <div className="flex items-center gap-3 border-b border-slate-100 px-4 py-3.5">
            <Avatar label={me.email ? initials(name) : "?"} big />
            <div className="min-w-0">
              <p className="m-0 truncate text-sm font-semibold text-slate-900">{name}</p>
              {me.email && <p className="m-0 truncate text-[12.5px] text-muted">{me.email}</p>}
              {me.roles.length > 0 && <p className="m-0 mt-1.5 flex flex-wrap gap-1"><span className="sr-only">Roles: </span><RoleTags roles={me.roles} /></p>}
            </div>
          </div>

          {links.length > 0 && (
            <ul className="m-0 list-none border-b border-slate-100 p-1.5">
              {links.map(([to, label, icon]) => (
                <li key={to}>
                  <Link to={to} onClick={() => setOpen(false)}
                        className="flex h-10 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium text-slate-800 no-underline hover:bg-slate-100 hover:text-slate-900">
                    <span className="text-muted">{icon}</span>{label}</Link>
                </li>
              ))}
            </ul>
          )}

          {dev && (
            <section aria-labelledby={`${panelId}-h`} className="flex min-h-0 flex-col">
              <div className="px-4 pt-3 pb-1.5">
                <h2 id={`${panelId}-h`} className="m-0 font-sans text-[13px] font-semibold text-slate-900">See the app as</h2>
                <p className="m-0 mt-0.5 text-[12px] text-muted">Testing only. Microsoft sign-in replaces this on Azure.</p>
              </div>
              <ul className="m-0 min-h-0 list-none overflow-y-auto px-1.5 pb-1.5">
                {people.map(u => <li key={u.email}><PersonRow email={u.email} name={personName(u)} roles={u.roles} current={current} onPick={pick} /></li>)}
                <li className="mt-1 border-t border-slate-100 pt-1">
                  <PersonRow email="" name="Nobody" roles={[]} note="What someone without access sees" current={current} onPick={pick} />
                </li>
              </ul>
            </section>
          )}

          {!dev && me.email && (
            <div className="border-t border-slate-100 p-1.5">
              <a href="/.auth/logout" className="flex h-10 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium text-slate-800 no-underline hover:bg-slate-100 hover:text-slate-900">
                <Icon.logout size={16} />Sign out
              </a>
            </div>
          )}
          <p className="m-0 flex items-center gap-2 border-t border-slate-100 bg-slate-50 px-4 py-2.5 text-[12px] text-muted">
            <Icon.keyboard size={15} /><span><kbd className="rounded border border-slate-300 bg-white px-1 font-sans text-[11px] whitespace-nowrap text-slate-700">Ctrl K</kbd> searches from any page</span>
          </p>
        </div>
      )}
    </div>
  );
}

const Avatar = ({ label, big }: { label: string; big?: boolean }) => (
  <span aria-hidden="true" className={`grid shrink-0 place-items-center rounded-full bg-accent font-semibold text-night ${big ? "h-10 w-10 text-sm" : "h-7 w-7 text-[11px]"}`}>{label}</span>
);

const RoleTags = ({ roles }: { roles: RoleKey[] }) => (
  <>{roles.map(r => <span key={r} className={`rounded px-1.5 text-[11px] font-semibold leading-[18px] ${r === "admin" ? "bg-amber-100 text-amber-900" : "bg-slate-100 text-slate-700"}`}>{ROLE_LABEL[r] ?? r}</span>)}</>
);

function PersonRow({ email, name, roles, note, current, onPick }: {
  email: string; name: string; roles: RoleKey[]; note?: string; current: string; onPick: (email: string) => void;
}) {
  const on = email === current;
  return (
    <button type="button" aria-pressed={on} onClick={() => onPick(email)}
            className={`grid w-full cursor-pointer grid-cols-[auto_1fr_auto] items-start gap-x-2.5 gap-y-1 rounded-lg border-0 px-2.5 py-2 text-left hover:bg-slate-100 ${on ? "bg-brand-soft ring-1 ring-accent" : "bg-transparent"}`}>
      <span aria-hidden="true" className="row-span-2 grid h-7 w-7 place-items-center rounded-full bg-slate-200 text-[11px] font-semibold text-slate-700">{email ? initials(name) : "–"}</span>
      <span className="min-w-0"><span className="block truncate text-[13px] font-semibold text-slate-900">{name}</span>
        <span className="block truncate text-[12px] text-muted">{email || note}</span></span>
      <span className="text-brand">{on ? <><Icon.check size={14} /><span className="sr-only">(current)</span></> : null}</span>
      {roles.length > 0 && <span className="col-start-2 flex flex-wrap gap-1"><RoleTags roles={roles} /></span>}
    </button>
  );
}
