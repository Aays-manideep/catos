import type { ReactNode } from "react";
import type { AppModule } from "../../app/modules";
import { Icon } from "../../ui/Icons";

// Pages from the approved design whose features aren't built yet. They're listed (marked "Soon") so
// people can see where the product is going, and each says plainly what it will do.
export function ComingSoon({ icon, title, what, needs }: { icon: ReactNode; title: string; what: string; needs: string }) {
  return (
    <div className="card mx-auto mt-6 flex max-w-2xl flex-col items-center gap-3 px-8 py-12 text-center">
      <div className="grid h-14 w-14 place-items-center rounded-2xl bg-brand-soft text-brand">{icon}</div>
      <span className="tag bg-amber-100 text-amber-800">Coming soon</span>
      <h1 className="m-0 text-2xl font-semibold">{title}</h1>
      <p className="m-0 max-w-lg text-sm leading-relaxed text-slate-700">{what}</p>
      <p className="hint m-0 max-w-lg">{needs}</p>
    </div>
  );
}

export const soonModule: AppModule = {
  name: "soon",
  alwaysOn: true,
  pages: [
    // Off the sidebar until it's built (so the live site shows only what works); the address still explains it.
    { path: "/reports", title: "Reports & KPIs", soon: true,
      element: <ComingSoon icon={<Icon.report size={26} />} title="Reports & KPIs"
        what="Power BI reports, semantic models and measures in the same search as tables, with lineage from each report back to its source tables."
        needs="Arrives with the Power BI connector (scanner API for metadata, activity events for usage)." /> },
    { path: "/quality", title: "Data quality", soon: true, replacedBy: "dq",
      element: <ComingSoon icon={<Icon.quality size={26} />} title="Data quality"
        what="Databricks DQX checks for completeness, uniqueness, freshness and validity on every onboarded table, with a score per table and data product."
        needs="An admin turns it on with MODULES=...,dq in the server settings, plus DQX_NOTEBOOK_PATH." /> },
  ],
};
