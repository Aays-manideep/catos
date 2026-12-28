import type { Cadence, ProductStatus, ProductType, RoleKey } from "./types";

export const CADENCES: Record<Cadence, string> = {
  manual: "Manual only", hourly: "Hourly", every_6_hours: "Every 6 hours", daily: "Daily", weekly: "Weekly",
};

// Every source type the design shows. `ready` = the backend has a connector for it today.
export interface Platform { name: string; full: string; kind: string; abbr: string; tile: string }
export const PLATFORMS: Record<string, Platform> = {
  unity:     { name: "Unity Catalog", full: "Databricks Unity Catalog", kind: "Databricks", abbr: "UC", tile: "bg-rose-100 text-rose-800" },
  snowflake: { name: "Snowflake Horizon", full: "Snowflake Horizon", kind: "Snowflake", abbr: "SF", tile: "bg-sky-100 text-sky-800" },
  bigquery:  { name: "BigQuery", full: "Google BigQuery", kind: "Google Cloud", abbr: "BQ", tile: "bg-blue-100 text-blue-800" },
  powerbi:   { name: "Power BI", full: "Power BI", kind: "Microsoft Fabric", abbr: "PB", tile: "bg-amber-100 text-amber-800" },
  tableau:   { name: "Tableau", full: "Tableau", kind: "Reports & dashboards", abbr: "TB", tile: "bg-orange-100 text-orange-800" },
  adls:      { name: "ADLS Gen2", full: "ADLS Gen2", kind: "Azure Storage", abbr: "AD", tile: "bg-indigo-100 text-indigo-800" },
  gcs:       { name: "Cloud Storage", full: "Google Cloud Storage", kind: "Google Cloud", abbr: "GC", tile: "bg-green-100 text-green-800" },
  postgres:  { name: "PostgreSQL", full: "PostgreSQL", kind: "SQL database", abbr: "PG", tile: "bg-slate-200 text-slate-800" },
  sqlserver: { name: "SQL Server", full: "SQL Server", kind: "SQL Server, Azure SQL", abbr: "MS", tile: "bg-slate-100 text-slate-700" },
  fake:      { name: "Sample data", full: "Sample data", kind: "Built-in demo", abbr: "SD", tile: "bg-cyan-50 text-cyan-800" },
};
export const platform = (t: string): Platform => PLATFORMS[t] ?? { name: t, full: t, kind: "", abbr: t.slice(0, 2).toUpperCase(), tile: "bg-slate-100 text-slate-700" };
export const platformName = (t: string) => platform(t).name;

export const ROLE_LABEL: Record<RoleKey, string> = {
  admin: "Admin", product_owner: "Product owner", data_steward: "Data steward",
  data_engineer: "Data engineer", data_analyst: "Data analyst",
};

/** "3 tables", "1 table" */
/** "Asha Rao", "Asha Rao and Ben Li", "Asha Rao +2" for owner and steward lists. */
export const names = (people: { name: string }[], max = 2): string =>
  !people.length ? "" : people.length <= max ? people.map(p => p.name).join(" and ")
    : `${people.slice(0, max - 1).map(p => p.name).join(", ")} +${people.length - max + 1}`;
export const pl = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
export const scopeOf = (o: { container: string; schema_name: string }) => `${o.container}.${o.schema_name}`;

/** "12 min ago", "in 22 h", "never" (short, like the design) */
export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  const f = (n: number) => Math.max(1, Math.round(n));
  const span = (a: number) => a < 3600 ? `${f(a / 60)} min` : a < 86400 ? `${f(a / 3600)} h` : `${f(a / 86400)} d`;
  if (s < 0) return -s < 90 ? "in a minute" : `in ${span(-s)}`;
  return s < 60 ? "just now" : `${span(s)} ago`;
}

export function greeting(d = new Date()): string {
  const h = d.getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

/** "kolisetty.manideep@aays.com" -> "Kolisetty Manideep" when no display name was given */
export const nameFromEmail = (email: string | null | undefined) =>
  (email ?? "").split("@")[0].split(/[._-]+/).filter(Boolean).map(w => w[0].toUpperCase() + w.slice(1)).join(" ");
export const personName = (p: { display_name?: string | null; email?: string | null }) =>
  p.display_name || nameFromEmail(p.email);
export const initials = (name: string) =>
  name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map(w => w[0].toUpperCase()).join("") || "?";
export const rolesText = (roles: RoleKey[]) => roles.length ? roles.map(r => ROLE_LABEL[r] ?? r).join(", ") : "No access";

/** Sources DQX can check: it runs in Databricks, so Unity Catalog tables (and the sample data in development). */
export const DQ_SOURCES = new Set(["unity", "fake"]);
export const dqCanCheck = (sourceType?: string | null) => !!sourceType && DQ_SOURCES.has(sourceType);

/** 1536 -> "1.5 KB"; null -> null. Powers of 1024, as storage tools show them. */
export function bytes(n: number | null | undefined): string | null {
  if (n === null || n === undefined) return null;
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0, v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 10 || i === 0 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

/** Days since a time, or null. */
export const daysSince = (ts: string | null | undefined) => ts ? Math.floor((Date.now() - new Date(ts).getTime()) / 86_400_000) : null;
/** Data that hasn't changed for this many days gets a "no new data" note. */
export const STALE_DAYS = 7;

/** How often a data product's data changes, in words. */
export const REFRESH: Record<string, string> = {
  realtime: "Real time", hourly: "Every hour", daily: "Daily", weekly: "Weekly", monthly: "Monthly", on_demand: "On demand",
};

// The product types of the onboarding sketch, in its order.
export const PRODUCT_TYPES: Record<ProductType, { label: string; hint: string; tone: string }> = {
  bronze: { label: "Bronze", hint: "Raw data as it landed", tone: "bg-orange-100 text-orange-900" },
  silver: { label: "Silver", hint: "Cleaned and joined", tone: "bg-slate-200 text-slate-800" },
  gold: { label: "Gold", hint: "Business-ready", tone: "bg-amber-100 text-amber-900" },
  analytical: { label: "Analytical", hint: "Models, metrics and reports", tone: "bg-violet-100 text-violet-900" },
  source_system: { label: "Source system", hint: "Straight from an operational system", tone: "bg-sky-100 text-sky-900" },
};
export const STATUS: Record<ProductStatus, { label: string; tone: string; hint: string }> = {
  draft: { label: "Draft", tone: "bg-slate-100 text-slate-700", hint: "Being set up by its owner" },
  published: { label: "In review", tone: "bg-amber-100 text-amber-900", hint: "Published by its owner, waiting for a data steward" },
  certified: { label: "Certified", tone: "bg-green-100 text-green-800", hint: "Reviewed and certified by a data steward" },
};
