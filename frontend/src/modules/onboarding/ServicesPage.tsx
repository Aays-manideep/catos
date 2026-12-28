import type { ReactNode } from "react";
import { Link } from "react-router";
import { usePages } from "../../app/Layout";
import { useSession } from "../../app/session";
import { ago, pl } from "../../lib/format";
import { useSchedules } from "../../lib/queries";
import { PageHeader, Toggle } from "../../ui/bits";
import { Icon } from "../../ui/Icons";

// The 13 CatOS services from the design. Discover, Onboard and Data products are built and always on;
// Data quality follows its module switch. The rest are planned: their switches stay off and locked
// until they exist, so the page never claims more than the app does.
interface Service { id: string; name: string; tag?: string; desc: string; icon: ReactNode; on: boolean; meta: string; link?: [string, string] }
const TAG: Record<string, string> = { Core: "bg-slate-200 text-slate-800", DQX: "bg-sky-100 text-sky-800", AI: "bg-violet-100 text-violet-800" };

export function ServicesPage() {
  const { summary, moduleOn } = useSession();
  const schedules = useSchedules().data ?? [];
  const last = schedules.map(s => s.last_run_at).filter(Boolean).sort().pop();
  const dqOn = moduleOn("dq");
  const planned = "Planned";
  const services: Service[] = [
    { id: "discover", name: "Discover", tag: "Core", icon: <Icon.discover size={20} />, on: true,
      desc: "Finds catalogs, schemas, tables, columns and lineage in every connected source.",
      meta: last ? `Last run ${ago(last)} · ${pl(summary?.tables ?? 0, "asset")}` : "Not run yet", link: ["/admin/connectors", "Connectors"] },
    { id: "onboard", name: "Onboard", tag: "Core", icon: <Icon.check size={20} />, on: true,
      desc: "Keeps each scan as a draft for review, then registers the approved tables in the catalog.",
      meta: `${pl(summary?.pending_reviews ?? 0, "scan")} to review`, link: ["/admin/connectors", "Scans"] },
    { id: "products", name: "Data products", tag: "Core", icon: <Icon.product size={20} />, on: true,
      desc: "Groups schemas into data products, each with an owner and stewards.",
      meta: pl(summary?.data_products ?? 0, "data product"), link: ["/products", "Data products"] },
    { id: "dq", name: "Data quality", tag: "DQX", icon: <Icon.quality size={20} />, on: dqOn,
      desc: "Runs Databricks DQX checks for completeness, uniqueness, freshness and validity, and scores each table.",
      meta: dqOn ? `${pl(summary?.dq_tables ?? 0, "table")} with checks` : "Module off", link: dqOn ? ["/quality", "Data quality"] : undefined },
    { id: "domains", name: "Data domains", tag: "Core", icon: <Icon.domains size={20} />, on: true,
      desc: "Each line of business and its levels (Supply › Manufacturing › Waste), up to six deep. Tables land in them by tag or data product.",
      meta: pl(summary?.domains ?? 0, "domain"), link: ["/admin/domains", "Domains"] },
    { id: "catmetaai", name: "CatMetaAI", tag: "AI", icon: <Icon.sparkle size={20} />, on: false,
      desc: "Drafts table and column descriptions and tags where owners have not, and queues them for review.", meta: planned },
    { id: "catai", name: "CatAI", tag: "AI", icon: <Icon.chat size={20} />, on: false,
      desc: "Answers questions about the catalog in plain language: where data lives, what it means and who owns it.", meta: planned },
    { id: "reports", name: "Reports", icon: <Icon.report size={20} />, on: false,
      desc: "Brings Power BI and Tableau reports and their KPIs into search, with lineage back to source tables.", meta: planned },
    { id: "usage", name: "Usage tracker", icon: <Icon.pulse size={20} />, on: false,
      desc: "Shows how often each table and report is used, and by how many people.", meta: planned },
    { id: "analyser", name: "Analyser", icon: <Icon.graph size={20} />, on: false,
      desc: "Profiles tables: row counts, empty values, distinct values and how they change between scans.", meta: planned },
    { id: "access", name: "Access management", tag: "Core", icon: <Icon.key size={20} />, on: true,
      desc: "Lets people request access to a table or data product, and owners approve it. Approved requests come with the GRANT to run.",
      meta: "Requests in MyCat", link: ["/me", "MyCat"] },
    { id: "finops", name: "FinOps", icon: <Icon.coin size={20} />, on: false,
      desc: "Shows storage and compute cost per table and data product.", meta: planned },
    { id: "mycat", name: "MyCat", tag: "Core", icon: <Icon.user size={20} />, on: true,
      desc: "Your own corner of CatOS: tables you own or steward, your access requests and what's waiting for your decision.",
      meta: "Personal page", link: ["/me", "MyCat"] },
  ];
  // a link only where this person can open the page (an analyst can't open Connectors, for example)
  const pages = usePages();
  for (const s of services) if (s.link && !pages.some(p => p.path === s.link![0])) s.link = undefined;
  const on = services.filter(s => s.on), off = services.filter(s => !s.on);

  return (
    <>
      <PageHeader title="Services" hint={`What CatOS can do, one service at a time. ${on.length} of ${services.length} are on; the rest switch on as they are built.`} />
      <ServiceGroup id="svc-on" title="On" items={on} />
      <ServiceGroup id="svc-planned" title="Planned" items={off} />
    </>
  );
}

function ServiceGroup({ id, title, items }: { id: string; title: string; items: Service[] }) {
  if (!items.length) return null;
  return (
    <section aria-labelledby={id} className="flex flex-col gap-3">
      <h2 id={id} className="m-0 text-[17px] font-semibold">{title} <span className="font-normal text-muted">· {items.length}</span></h2>
      <ul className="grid grid-cards m-0 list-none gap-4 p-0">
        {items.map(s => (
          <li key={s.id} className={`card flex flex-col gap-3 p-5 ${s.on ? "" : "bg-[#FBFCFD]"}`}>
            <div className="flex items-start gap-3">
              <div className={`grid h-[42px] w-[42px] shrink-0 place-items-center rounded-[11px] ${s.on ? "bg-brand-soft text-brand" : "bg-slate-100 text-slate-500"}`}>{s.icon}</div>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2"><h3 className="m-0 text-base font-semibold">{s.name}</h3>
                  {s.tag && <span className={`rounded-[5px] px-1.5 py-0.5 text-[11px] font-bold ${TAG[s.tag]}`}>{s.tag}</span>}</div>
                <div className={`mt-0.5 text-xs font-medium ${s.on ? "text-green-800" : "text-muted"}`}>{s.on ? "On" : "Off"}</div>
              </div>
              <span title={s.tag === "Core" ? "Core services always run" : "Switches on when this service is built"}>
                <Toggle on={s.on} label={s.name} disabled /></span>
            </div>
            <p className="m-0 text-[13px] leading-relaxed text-slate-700">{s.desc}</p>
            <div className="mt-auto flex items-center justify-between gap-2 border-t border-slate-100 pt-3 text-xs">
              <span className="text-muted">{s.meta}</span>
              {s.link && <Link to={s.link[0]} className="hit font-semibold">{s.link[1]}</Link>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
