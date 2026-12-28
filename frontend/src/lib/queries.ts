// All data the pages read, as TanStack Query hooks. Each hook caches its data under a key;
// after a change, invalidate() reloads everything on screen (like the old Refresh button).
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "./api";
import type { AccessRequest, CatalogRow, DataProduct, Domain, GlossaryTerm, DomainTag, DqAlert, DqOverviewRow, DqRollups, DqRun, DqScore, DqStats, DqTableView, Markets, Onboarding, Person, Role, Scan, Schedule, SlaCheck, Source } from "./types";

/** Every 15 s, or every 2.5 s while a scan is running so the page shows it finishing. */
export const pollEvery = (qc: QueryClient) => () =>
  (qc.getQueryData<Schedule[]>(["schedules"]) ?? []).some(s => s.is_running) ? 2500 : 15000;

export function useSources(enabled = true) {
  const qc = useQueryClient();
  return useQuery({ queryKey: ["sources"], queryFn: () => api<Source[]>("/api/sources"), enabled, refetchInterval: pollEvery(qc) });
}
export function useSchedules(enabled = true) {
  const qc = useQueryClient();
  return useQuery({ queryKey: ["schedules"], queryFn: () => api<Schedule[]>("/api/schedules"), enabled, refetchInterval: pollEvery(qc) });
}
export function useScans(enabled = true) {
  const qc = useQueryClient();
  return useQuery({ queryKey: ["scans"], queryFn: () => api<Scan[]>("/api/scans"), enabled, refetchInterval: pollEvery(qc) });
}
export function useProducts(enabled = true) {
  return useQuery({ queryKey: ["products"], queryFn: () => api<DataProduct[]>("/api/data-products"), enabled });
}
export function useProduct(id: number) {
  return useQuery({ queryKey: ["product", id], queryFn: () => api<DataProduct>(`/api/data-products/${id}`), enabled: id > 0 });
}
/** The product page's onboarding checklist. Polls while DQX is profiling or checking one of its tables. */
export function useOnboarding(id: number, enabled = true) {
  return useQuery({
    queryKey: ["onboarding", id], queryFn: () => api<Onboarding>(`/api/data-products/${id}/onboarding`),
    enabled: enabled && id > 0,
    refetchInterval: q => q.state.data?.tables.some(t => t.quality.running?.length) ? 3000 : false,
  });
}
export function useMarkets(enabled = true) {
  return useQuery({ queryKey: ["markets"], queryFn: () => api<Markets>("/api/markets"), enabled });
}
export function useGlossary(enabled = true) {
  return useQuery({ queryKey: ["glossary"], queryFn: () => api<{ terms: GlossaryTerm[]; can_edit: boolean }>("/api/glossary"), enabled });
}
export function useDomains(enabled = true) {
  return useQuery({ queryKey: ["domains"], queryFn: () => api<Domain[]>("/api/domains"), enabled });
}
export function useDomainTags(enabled = true) {
  return useQuery({ queryKey: ["domain-tags"], queryFn: () => api<DomainTag[]>("/api/domains/tags"), enabled });
}
export function useAccessRequests(enabled = true) {
  return useQuery({ queryKey: ["access"], queryFn: () => api<{ mine: AccessRequest[]; to_decide: AccessRequest[] }>("/api/access-requests"), enabled });
}
/** Data quality for one table. While a DQX run is going, asks again every 3 seconds. */
export function useDqTable(tableId: number, enabled = true) {
  return useQuery({
    queryKey: ["dq", tableId], queryFn: () => api<DqTableView>(`/api/dq/tables/${tableId}`), enabled: enabled && tableId > 0,
    refetchInterval: q => q.state.data?.runs.some(r => r.status === "running") ? 3000 : false,
  });
}
/** Each table's SLA check (tables with an SLA only). `mine`: this person looks after the table. */
export function useSla(enabled = true) {
  return useQuery({ queryKey: ["sla"], queryFn: () => api<Record<string, SlaCheck>>("/api/catalog/sla"), enabled, staleTime: 60_000 });
}
/** How much each table is used, for tables whose usage has been read from Databricks (Usage tab). */
export interface TableUsage { reads: number; people: number; days: number; read_at: string }
export function useUsage(enabled = true) {
  return useQuery({ queryKey: ["usage"], queryFn: () => api<Record<string, TableUsage>>("/api/catalog/usage"), enabled, staleTime: 60_000 });
}
export function useDqScores(enabled = true) {
  return useQuery({ queryKey: ["dq-scores"], queryFn: () => api<Record<string, DqScore>>("/api/dq/scores"), enabled, staleTime: 60_000 });
}
export function useDqOverview(enabled = true) {
  return useQuery({ queryKey: ["dq-overview"], queryFn: () => api<DqOverviewRow[]>("/api/dq/overview"), enabled });
}
export function useDqAlerts(enabled = true) {
  return useQuery({ queryKey: ["dq-alerts"], queryFn: () => api<DqAlert[]>("/api/dq/alerts"), enabled, staleTime: 60_000 });
}
export function useDqRollups(enabled = true) {
  return useQuery({ queryKey: ["dq-rollups"], queryFn: () => api<DqRollups>("/api/dq/rollups"), enabled, staleTime: 60_000 });
}
export function useDqStats(enabled = true) {
  return useQuery({ queryKey: ["dq-stats"], queryFn: () => api<Record<string, DqStats>>("/api/dq/stats"), enabled, staleTime: 60_000 });
}
/** Recent size-and-freshness runs; while one is going, asks again every 3 seconds. */
export function useDqDetailsRuns(enabled = true) {
  return useQuery({
    queryKey: ["dq-details-runs"], queryFn: () => api<DqRun[]>("/api/dq/details-runs"), enabled,
    refetchInterval: q => q.state.data?.some(r => r.status === "running") ? 3000 : false,
  });
}
const PAGE = 1000;   // rows per request; the server allows up to 2000

/** Every table in the catalog: asks for page after page until one comes back short. */
async function allTables(q: string): Promise<CatalogRow[]> {
  const rows: CatalogRow[] = [];
  for (let offset = 0; ; offset += PAGE) {
    const params = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (q) params.set("search", q);
    const page = await api<CatalogRow[]>(`/api/catalog/tables?${params}`);
    rows.push(...page);
    if (page.length < PAGE) return rows;
  }
}

export function useCatalog(search: string) {
  const q = search.trim();
  return useQuery({
    queryKey: ["catalog", q],
    queryFn: () => allTables(q),
    placeholderData: (previous) => previous,     // keep the old rows on screen while typing
  });
}
export function usePeople(enabled = true) {
  return useQuery({ queryKey: ["people"], queryFn: () => api<Person[]>("/api/admin/users"), enabled });
}
export function useRoles() {
  return useQuery({ queryKey: ["roles"], queryFn: () => api<Role[]>("/api/roles"), staleTime: Infinity });
}

/** Reload everything after a change. */
export function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries();
}
