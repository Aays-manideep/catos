import { usePrefs } from "../lib/prefs";
import { startIdle } from "../lib/idle";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, Outlet, useLocation, useNavigate } from "react-router";
import { useAccessRequests, useDqAlerts, useProducts, useScans, useSla } from "../lib/queries";
import { Icon, Logo } from "../ui/Icons";
import { MODULES, type Page } from "./modules";
import { NoAccess } from "./NoAccess";
import { useSession } from "./session";
import { AccountMenu } from "./AccountMenu";

/** Pages this person can open: their module is on (or the page is a planned "Soon" page) and they have its permission. */
export function usePages(): Page[] {
  const { allowed, moduleOn, hasAccess } = useSession();
  if (!hasAccess) return [];
  return MODULES.filter(m => m.alwaysOn || moduleOn(m.name)).flatMap(m => m.pages)
    .filter(p => (!p.perm || allowed(p.perm)) && !(p.replacedBy && moduleOn(p.replacedBy)));
}

/** "/catalog/:id" matches "/catalog/12" */
const matches = (pattern: string, path: string) =>
  new RegExp("^" + pattern.replace(/:[^/]+/g, "[^/]+") + "/?$").test(path);

export function Layout() {
  const { hasAccess, loading, summary } = useSession();
  const pages = usePages();
  const { pathname } = useLocation();
  const page = pages.find(p => matches(p.path, pathname));
  const [prefs] = usePrefs();
  // Customise > Animations off: CatOS's own animations stop everywhere, not only on Home
  useEffect(() => { document.documentElement.classList.toggle("still", !prefs.motion); }, [prefs.motion]);
  useEffect(() => { startIdle(); }, []);   // ongoing decoration rests when nobody is using the page (lib/idle.ts)
  useEffect(() => { document.title = page && page.path !== "/" ? `${page.title} · CatOS` : "CatOS"; }, [page?.title]);
  useRouteFocus(pathname);
  useSearchShortcut();
  // Unknown URL, or a page this person can't open: go to the first page they can.
  if (hasAccess && summary && !page && pages.length) return <Navigate to={pages[0].path} replace />;
  if (hasAccess && page?.bare) return (
    <div className="flex min-h-screen flex-col text-slate-900">
      <a href="#main" className="sr-only-focusable fixed top-2 left-2 z-[90] rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white no-underline hover:text-white focus-visible:outline-accent">
        Skip to main content</a>
      <main id="main" tabIndex={-1} className="flex min-w-0 flex-1 flex-col"><Outlet /></main>
    </div>
  );

  return (
    <div className="tex-canvas flex min-h-screen flex-col text-slate-900">
      <a href="#main" className="sr-only-focusable fixed top-2 left-2 z-[90] rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white no-underline hover:text-white focus-visible:outline-accent">
        Skip to main content</a>
      <TopBar />
      <div className="flex min-w-0 flex-1 flex-col md:flex-row">
        {hasAccess && <Sidebar pages={pages} />}
        <main id="main" tabIndex={-1} className={`mx-auto flex w-full min-w-0 flex-1 flex-col gap-6 px-4 pt-7 pb-14 sm:px-8 ${page?.wide ? "max-w-none" : "max-w-[1240px]"}`}>
          {loading ? <p role="status" className="sr-only">Loading…</p> : hasAccess ? <>{page?.tab && adminTabs(pages).length > 0 && <AdminTabs pages={pages} />}<Outlet /></> : <NoAccess />}
        </main>
      </div>
    </div>
  );
}

/** After moving to another page, put focus on its heading so screen readers announce where you are
 *  and keyboard users start at the content, not back at the top of the sidebar. Not on first load. */
function useRouteFocus(pathname: string) {
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const t = window.setTimeout(() => {
      if (document.querySelector("[role=dialog][aria-modal=true]:not([aria-hidden=true] *)")) return;
      const target = document.querySelector<HTMLElement>("#main h1") ?? document.getElementById("main");
      if (!target) return;
      if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
      target.focus({ preventScroll: false });
    }, 80);
    return () => window.clearTimeout(t);
  }, [pathname]);
}

/** Ctrl K / Cmd K from anywhere: jump to the search box (the big one on Home, the top bar one elsewhere). */
function useSearchShortcut() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        const box = document.querySelector<HTMLInputElement>("#home-q, #global-q");
        if (box) { e.preventDefault(); box.focus(); box.select(); }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
}

/** The page links, down the left side (a row across the top on phones). Admin pages share one "Admin portal" link. */
function Sidebar({ pages }: { pages: Page[] }) {
  const nav = pages.filter(p => p.nav).sort((a, b) => a.nav!.order - b.nav!.order);
  const { pathname } = useLocation();
  const section = (s: "discover" | "admin") => nav.filter(p => p.nav!.section === s);
  const tabs = adminTabs(pages);
  const admin: Page[] = tabs.length
    ? [{ ...tabs[0], title: "Admin portal", activeFor: "/admin/", soon: false, nav: { label: "Admin portal", icon: <Icon.admin />, section: "admin", order: 10 } }]
    : [];
  if (!nav.length && !admin.length) return null;
  const Item = ({ p }: { p: Page }) => {
    const active = pathname === p.path || (!!p.activeFor && pathname.startsWith(p.activeFor));
    return (
      <li className="shrink-0">
        <Link to={p.path} className={`nav-link ${active ? "active" : ""}`} aria-current={active ? "page" : undefined}>
          {p.nav!.icon}<span className="flex-1">{p.nav!.label}</span>
          {p.soon && <><span aria-hidden="true" className="rounded-md bg-white/10 px-1.5 py-px text-[11px] font-medium text-nav">Soon</span><span className="sr-only"> (coming soon)</span></>}
        </Link>
      </li>
    );
  };
  const Group = ({ id, label, items }: { id: string; label: string; items: Page[] }) => items.length === 0 ? null : (
    <div className="flex shrink-0 gap-0.5 md:flex-col">
      <h2 id={id} className="m-0 px-2.5 pt-1 pb-1 font-sans text-xs font-semibold tracking-normal text-nav-label max-md:sr-only">{label}</h2>
      <ul aria-labelledby={id} className="m-0 flex list-none gap-0.5 p-0 md:flex-col">{items.map(p => <Item key={p.path} p={p} />)}</ul>
    </div>
  );
  return (
    <nav aria-label="Main" className="side-rail on-dark tex-night flex shrink-0 max-md:relative gap-0.5 overflow-x-auto px-3 py-2.5 md:flex-col md:gap-5 md:overflow-visible md:py-5">
      <Group id="nav-discover" label="Discover" items={section("discover")} />
      <Group id="nav-admin" label="Admin" items={[...section("admin"), ...admin]} />
    </nav>
  );
}

function TopBar() {
  const { hasAccess, summary } = useSession();
  const { pathname } = useLocation();
  const isHome = pathname === "/";
  const store = /^(Azure SQL|SQLite file) (.*)$/.exec(summary?.store ?? "");
  const storeLabel = !store ? null : store[1] === "Azure SQL" ? `Azure SQL · ${store[2].split("/")[1] ?? ""}` : "Local SQLite";

  return (
    <header className="top-bar flex items-center gap-4 border-b border-line bg-white px-4 sm:px-6 md:sticky md:top-0 md:z-30">
      <Link to="/" className="flex shrink-0 items-center gap-2.5 text-inherit no-underline" aria-label="CatOS home">
        <Logo /><span className="font-brand text-[19px] font-bold tracking-tight text-slate-900">CatOS</span>
      </Link>
      <div className="flex min-w-0 flex-1 items-center justify-end gap-2">
      {hasAccess && !isHome && <GlobalSearch />}
      {isHome && storeLabel && (
        <span className="flex h-9 items-center gap-2 rounded-lg bg-slate-100 px-3 text-[13px] text-ink-2"
              title="Where the catalog's metadata is stored">
          <span aria-hidden="true" className="h-2 w-2 rounded-full bg-green-600" /><span className="sr-only">Metadata store: </span>{storeLabel}
        </span>
      )}
      {hasAccess && <Bell />}
      <AccountMenu />
      </div>
    </header>
  );
}

/** The bell: how many things wait for this person in MyCat (scans to review, access requests, quality alerts). */
/** What's waiting for this person (the bell and Home's "Waiting for you"): one list, so both always agree. */
export function useWaiting() {
  const { hasAccess, moduleOn } = useSession();
  const scans = useScans(hasAccess && moduleOn("onboarding")).data ?? [];
  const mine = scans.filter(r => r.review_status === "pending" && r.can_review);
  const decisions = (useAccessRequests(hasAccess && moduleOn("catalog")).data?.to_decide ?? []).filter(r => r.status === "pending");
  const alerts = useDqAlerts(hasAccess && moduleOn("dq")).data ?? [];
  const products = useProducts(hasAccess && moduleOn("catalog")).data ?? [];
  const toReview = products.filter(p => p.status === "published" && p.can_certify && !p.own_review).length;
  const sentBack = products.filter(p => p.status === "draft" && p.review_note && p.reviewed_by && p.can_manage).length;
  const late = Object.values(useSla(hasAccess && moduleOn("catalog")).data ?? {}).filter(s => s.state === "late" && s.mine).length;
  const parts = [
    mine.length && `${mine.length} scan${mine.length === 1 ? "" : "s"} to review`,
    decisions.length && `${decisions.length} access request${decisions.length === 1 ? "" : "s"} to decide`,
    alerts.length && `${alerts.length} data quality alert${alerts.length === 1 ? "" : "s"}`,
    toReview && `${toReview} data product${toReview === 1 ? "" : "s"} to review`,
    sentBack && `${sentBack} data product${sentBack === 1 ? "" : "s"} sent back to you`,
    late && `${late} table${late === 1 ? "" : "s"} late against the SLA`,
  ].filter(Boolean) as string[];
  return { total: mine.length + decisions.length + alerts.length + toReview + sentBack + late, parts };
}

export function Bell() {
  const navigate = useNavigate();
  const { total: waiting, parts } = useWaiting();
  return (
    <button type="button" className="icon-btn relative shrink-0" onClick={() => navigate("/me")}
            aria-label={waiting ? `${waiting} thing${waiting === 1 ? "" : "s"} waiting for you in MyCat` : "Notifications: nothing waiting"}
            title={waiting ? parts.join(", ") : "Nothing waiting"}>
      <Icon.bell />
      {waiting > 0 && <span key={waiting} aria-hidden="true" className="count-pop absolute -top-1.5 -right-1.5 grid h-5 min-w-5 place-items-center rounded-full border-2 border-white bg-red-700 px-1 text-[10px] font-bold text-white">{waiting}</span>}
    </button>
  );
}

/** The Admin portal's tabs this person can open, in order. Empty when they can only open pages that are
 *  open to everyone (Services): then there's no Admin portal for them at all, just those pages. */
export const adminTabs = (pages: Page[]) => {
  const tabs = pages.filter(p => p.tab).sort((a, b) => a.tab!.order - b.tab!.order);
  return tabs.some(t => !t.tab!.everyone) ? tabs : [];
};

/** Tabs across the top of every Admin portal page. They are links (each tab is its own page and URL),
 *  so this is a nav with aria-current, not an ARIA tablist. */
function AdminTabs({ pages }: { pages: Page[] }) {
  const { pathname } = useLocation();
  const tabs = adminTabs(pages);
  return (
    <nav aria-label="Admin portal" className="relative -mt-2 overflow-x-auto overflow-y-hidden shadow-[inset_0_-1px_0_var(--color-line)]">
      <ul className="m-0 flex list-none gap-1 p-0">
        {tabs.map(t => {
          const on = pathname === t.path;
          return (
            <li key={t.path} className="shrink-0">
              <Link to={t.path} aria-current={on ? "page" : undefined}
                    className={`flex items-center gap-1.5 border-b-2 px-3.5 py-2.5 text-sm whitespace-nowrap no-underline ${on ? "border-brand font-semibold text-brand" : "border-transparent font-medium text-muted hover:text-slate-900"}`}>
                {t.tab!.label}
                {t.soon && <><span aria-hidden="true" className="rounded bg-slate-100 px-1.5 text-[11px] font-medium text-slate-600">Soon</span><span className="sr-only"> (coming soon)</span></>}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

/** "Search everything…" in the top bar. Ctrl K (or Cmd K) jumps here from anywhere (see useSearchShortcut). */
export function GlobalSearch() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const submit = (e: FormEvent) => { e.preventDefault(); navigate(`/catalog${q.trim() ? `?q=${encodeURIComponent(q.trim())}` : ""}`); };
  return (
    <form role="search" aria-label="Catalog" onSubmit={submit}
          className="field-wrap flex h-10 max-w-[400px] min-w-0 flex-[1_1_200px] items-center gap-2.5 rounded-lg border border-field bg-white px-3 max-sm:hidden">
      <span className="text-muted"><Icon.search size={16} /></span>
      <label htmlFor="global-q" className="sr-only">Search the catalog</label>
      <input id="global-q" type="search" value={q} onChange={e => setQ(e.target.value)} placeholder="Search…"
             aria-keyshortcuts="Control+K Meta+K" enterKeyHint="search"
             className="min-w-0 flex-1 border-0 bg-transparent text-sm text-slate-900 outline-none" />
      <kbd aria-hidden="true" className="rounded-[5px] border border-slate-300 px-1.5 py-0.5 font-sans text-[11px] text-muted max-sm:hidden">Ctrl K</kbd>
    </form>
  );
}
