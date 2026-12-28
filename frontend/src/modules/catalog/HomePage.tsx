import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { AccountMenu } from "../../app/AccountMenu";
import { Bell } from "../../app/Layout";
import { useSession } from "../../app/session";
import { pl, platformName } from "../../lib/format";
import { useCatalog, useDqOverview, useDqScores, useDqStats, useProducts, useSources } from "../../lib/queries";
import { Icon, Logo } from "../../ui/Icons";
import { usePrefs } from "../../lib/prefs";
import { Constellation } from "../../ui/Constellation";
import { HomePanels, HubMarkers, skyHubs } from "./HomeSky";

// What the search covers. Reports come from Power BI sources.
const SCOPES: { label: string; to?: string; type?: string }[] = [
  { label: "All", to: "/catalog" }, { label: "Data", to: "/catalog", type: "data" }, { label: "Data products", to: "/products" },
  { label: "Reports", to: "/catalog", type: "report" },
];

/**
 * Home, as Hardik's sketch draws it: one full-screen CatOS panel. The name at the top left, who you are at the
 * top right, and one search box in the middle, like a search engine's front page. Everything else is a
 * click away: the shortcuts under the search go to onboarding, discovery, the domain tree and the rest.
 */
export function HomePage() {
  const { summary, moduleOn, allowed } = useSession();
  const onboarding = moduleOn("onboarding");
  const tables = useCatalog("").data ?? [];
  const sources = useSources(onboarding).data ?? [];
  const recent = useMemo(() => [...tables].sort((a, b) => b.scanned_at.localeCompare(a.scanned_at)).slice(0, 3), [tables]);
  const [prefs] = usePrefs();
  const dqOn = moduleOn("dq");
  const scores = useDqScores(dqOn).data ?? {};
  const stats = useDqStats(dqOn).data ?? {};
  const overview = useDqOverview(dqOn).data ?? [];
  const products = useProducts().data ?? [];
  // the sky's hubs are the catalog's real schemas (the biggest seven), sized by how many tables they hold
  const sky = useMemo(() => skyHubs(tables, scores), [tables, scores]);
  const hubs = useMemo(() => sky.length >= 5 ? sky : [...sky, ...Array.from({ length: 6 - sky.length }, () => ({ label: "", weight: 4, tables: [], score: null }))], [sky]);
  const [hubAt, setHubAt] = useState<{ x: number; y: number }[]>([]);
  const store = /^(Azure SQL|SQLite file) (.*)$/.exec(summary?.store ?? "");
  const storeLabel = !store ? null : store[1] === "Azure SQL" ? `Azure SQL · ${store[2].split("/")[1] ?? ""}` : "Local SQLite";
  const shortcuts: { to: string; label: string; icon: ReactNode; show: boolean }[] = [
    { to: "/onboard", label: "Onboard", icon: <Icon.plus size={16} />, show: true },
    { to: "/catalog", label: "Data discovery", icon: <Icon.browse size={16} />, show: true },
    { to: "/domains", label: "Domains", icon: <Icon.domains size={16} />, show: true },
    { to: "/products", label: "Data products", icon: <Icon.product size={16} />, show: true },
    { to: "/quality", label: "Data quality", icon: <Icon.quality size={16} />, show: moduleOn("dq") },
    { to: "/me", label: "MyCat", icon: <Icon.user size={16} />, show: true },
    { to: "/admin/connectors", label: "Admin portal", icon: <Icon.admin size={16} />, show: allowed("sources.manage") },
  ];
  return (
    <div className={`hero-band home-screen ${prefs.motion ? "" : "still"} relative isolate flex min-h-screen flex-col overflow-hidden text-[#E8EDF3]`}>
      {prefs.homeMap && <Constellation hubs={hubs} animate={prefs.motion} onHubs={setHubAt} />}
      <header className="relative z-10 flex items-center justify-between gap-3 px-4 py-3 sm:px-7 sm:py-4">
        <Link to="/" aria-label="CatOS home" className="flex items-center gap-2.5 text-[#F4F7F1] no-underline hover:text-white">
          <Logo /><span className="font-brand text-[19px] font-bold tracking-tight">CatOS</span>
        </Link>
        <div className="flex items-center gap-1 rounded-xl bg-white/95 py-1 pr-1 pl-1.5 shadow-[0_6px_24px_rgb(0_0_0/.25)]">
          <Bell /><AccountMenu />
        </div>
      </header>

      <div className="relative flex flex-1 flex-col items-center justify-center px-5 pt-4 pb-16 text-center sm:pb-24">
        <Search recent={recent} startScope={prefs.scope} />
        <nav data-sky-avoid aria-label="Go to" className="rise rise-5 relative mt-9 w-full max-w-[760px]">
          <ul className="m-0 flex list-none flex-wrap justify-center gap-2.5 p-0">
            {shortcuts.filter(s => s.show).map(s => (
              <li key={s.to}>
                <Link to={s.to} className="home-tile flex min-h-11 items-center gap-2 rounded-xl border border-[#3A4557] bg-[#202834]/90 px-4 text-[14px] font-medium text-[#E8EDF3] no-underline hover:border-accent hover:text-white">
                  <span className="text-accent">{s.icon}</span>{s.label}</Link>
              </li>))}
          </ul>
        </nav>
      </div>

      <HomePanels tables={tables} products={products} overview={overview} stats={stats} dqOn={dqOn}
                  show={{ health: prefs.homeHealth, recent: prefs.homeRecent, products: prefs.homeProducts, waiting: prefs.homeStats }} />
      {/* after the search and panels in the page's order, so Tab reaches the search first */}
      {prefs.homeMap && <HubMarkers hubs={hubs} at={hubAt} stats={stats} />}

      <footer className="relative flex flex-wrap items-center justify-center gap-x-5 gap-y-1 px-5 pb-5 text-[12.5px] text-[#A6B1C2]">
        <span className="flex items-center gap-2">
          <span aria-hidden="true" className={`h-2 w-2 rounded-full ${sources.some(s => s.is_active) ? "bg-[#7FCB7A]" : "bg-[#A6B1C2]"}`} />
          {sources.some(s => s.is_active) ? `Connected: ${[...new Set(sources.filter(s => s.is_active).map(s => platformName(s.source_type)))].join(", ")}` : "No sources connected yet"}
        </span>
        {summary && <span>{pl(summary.tables ?? 0, "table")} · {pl(summary.data_products ?? 0, "data product")}</span>}
        {storeLabel && <span title="Where the catalog's metadata is stored">{storeLabel}</span>}
      </footer>
    </div>
  );
}

/** The wordmark and the one search box, with what it searches in. */
function Search({ recent, startScope }: { startScope: string; recent: { id: number; table_name: string }[] }) {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [scope, setScope] = useState(startScope);
  const search = (e: FormEvent) => {
    e.preventDefault();
    const pick = SCOPES.find(s => s.label === scope);
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (pick?.type) params.set("type", pick.type);
    const qs = params.toString();
    navigate(`${pick?.to ?? "/catalog"}${qs ? `?${qs}` : ""}`);
  };

  return (
    <section aria-labelledby="home-h" className="relative w-full">
      <h1 id="home-h" data-sky-avoid className="hero-mark home-mark rise font-brand relative m-0 mx-auto w-fit font-bold text-[#F4F7F1]">Cat<span className="text-accent">OS</span></h1>
      <p data-sky-avoid className="rise rise-2 relative mx-auto mt-3 mb-8 max-w-[520px] text-base leading-relaxed text-[#C3CCD8]">
        Every table, data product and report your teams rely on, in one place.</p>

      <form data-sky-avoid role="search" aria-label="CatOS" onSubmit={search}
            className="hero-search rise rise-3 relative mx-auto flex w-full max-w-[720px] items-center gap-3 rounded-full bg-[#F4F7F1] py-1.5 pr-1.5 pl-5 text-left">
        <span className="text-brand"><Icon.search size={20} /></span>
        <label htmlFor="home-q" className="sr-only">Search CatOS</label>
        <input id="home-q" type="search" value={q} onChange={e => setQ(e.target.value)} autoComplete="off" autoFocus
               aria-keyshortcuts="Control+K Meta+K" enterKeyHint="search" placeholder="Search data, data products and reports"
               className="h-12 min-w-0 flex-1 border-0 bg-transparent text-base text-ink outline-none placeholder:text-[#7A8699]" />
        <kbd aria-hidden="true" className="rounded-md border border-[#C9D1C2] px-1.5 py-0.5 font-sans text-xs text-muted max-sm:hidden">Ctrl K</kbd>
        <button type="submit" className="hero-go h-12 cursor-pointer rounded-full border-0 bg-brand px-6 text-[15px] font-semibold text-white">Search</button>
      </form>

      <div role="group" aria-label="Search in" className="rise rise-4 relative mt-4 flex flex-wrap justify-center gap-2">
        {SCOPES.map(s => {
          const on = s.label === scope, soon = !s.to;
          return (
            <button key={s.label} type="button" aria-pressed={on} disabled={soon} onClick={() => setScope(s.label)}
                    className={`hero-chip min-h-9 rounded-full px-3.5 text-[13px] font-medium ${on ? "border border-brand-soft bg-brand-soft text-[#1B222D]"
                      : soon ? "border border-dashed border-[#46536A] bg-[#1E2531] text-[#A6B1C2]" : "cursor-pointer border border-[#3A4557] bg-[#232B38] text-nav"}`}>
              {s.label}{soon && <span className="ml-1.5 text-[11px]">soon</span>}
            </button>
          );
        })}
      </div>

      {recent.length > 0 && (
        <p className="rise rise-5 relative m-0 mt-5 flex min-w-0 max-w-full flex-wrap items-baseline justify-center gap-x-2 text-[13px] text-[#A6B1C2]">Try
          {recent.map((t, i) => (
            <span key={t.id} className="inline-flex min-w-0 items-baseline gap-2">{i > 0 && <span aria-hidden="true">·</span>}<Link to={`/catalog/${t.id}`} title={t.table_name}
                  className="hero-link hit mono inline-block max-w-[240px] truncate align-bottom">{t.table_name}</Link></span>
          ))}
        </p>
      )}
    </section>
  );
}
