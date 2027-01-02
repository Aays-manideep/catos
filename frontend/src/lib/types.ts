// Shapes of what the FastAPI backend returns. Field names match the server exactly.

export type Permission =
  | "catalog.view" | "users.manage" | "sources.manage" | "scans.verify"
  | "products.create" | "products.manage" | "products.certify" | "domains.manage" | "access.decide" | "dq.manage"
  | "catalog.curate";
export type PermissionValue = boolean | "scoped";
export type RoleKey = "admin" | "product_owner" | "data_steward" | "data_engineer" | "data_analyst";
export type AuthMode = "dev" | "swa" | "easyauth";

export interface Me {
  email: string | null;
  display_name: string | null;
  known: boolean;
  roles: RoleKey[];
  owner_of: number[];
  steward_of: number[];
  permissions: Partial<Record<Permission, PermissionValue>>;
  auth_mode: AuthMode;
}

export interface Summary {
  modules: { name: string; title: string }[];
  source_types: string[];
  max_schemas_per_product: number;
  store: string;
  sources?: number; schemas?: number; tables?: number; columns?: number; lineage_edges?: number;
  pending_reviews?: number; running_scans?: number; data_products?: number; domains?: number; people?: number;
  dq_tables?: number; dq_checks?: number;
}

export type RunStatus = "running" | "success" | "failed";
export type ReviewStatus = "pending" | "verified" | "rejected" | "superseded" | "none";
export type Cadence = "manual" | "hourly" | "every_6_hours" | "daily" | "weekly";

export interface Source {
  id: number; name: string; source_type: string;
  description: string | null; connection_notes: string | null; is_active: boolean | number;
  schema_count: number; last_scan_status: RunStatus | null; last_scan_at: string | null;
}

export interface Schedule {
  id: number; source_system_id: number; source_name: string; container: string; schema_name: string;
  cadence: Cadence; is_active: boolean | number; source_is_active: boolean | number; is_running: boolean;
  last_status: RunStatus | null; last_review_status: ReviewStatus | null;
  last_run_at: string | null; next_run_at: string | null; current_tables: number;
}

export interface Scan {
  id: number; cadence_source_id: number; source_name: string; container: string; schema_name: string;
  trigger_type: "schedule" | "manual"; started_at: string; status: RunStatus; review_status: ReviewStatus;
  tables_found: number; columns_found: number; lineage_found: number; changes_found: number;
  error: string | null; notes: string | null; can_review: boolean;
}

export interface ScanChanges {
  scan: Scan;
  is_first_scan: boolean;
  added_tables: string[];
  removed_tables: string[];
  changed_tables: { table: string; added_columns: string[]; removed_columns: string[];
                    type_changes: { column: string; from: string; to: string }[] }[];
  unchanged_tables: number;
  change_count: number;
}

export interface CatalogRow {
  id: number; cadence_source_id: number; source_system_id: number; source_name: string; source_type: string;
  container: string; schema_name: string; table_name: string; full_name: string; description: string | null;
  asset_type: string | null; format: string | null; column_count: number; scanned_at: string;
  // from the data products this table's schema is in
  data_products: { id: number; name: string }[];
  // the table's own 'domain' tag wins (id null = no such domain yet), else its data product's domain
  domains: { id: number | null; name: string; via: "tag" | "product"; path: string[] }[];   // path: line of business first
  tags: Record<string, string>;            // Unity Catalog tags, e.g. { domain: "Inventory", layer: "gold" }
  owners: PersonRef[]; stewards: PersonRef[];
  // what people wrote in CatOS (curation). `description` is the CatOS one when there is one.
  description_from: "catos" | "source" | null;
  source_description: string | null;
  badge: Badge | null; badge_note: string | null;
  replaced_by: string | null;                 // deprecated: the full name of the table to use instead
  labels: string[];                           // CatOS tags (Unity Catalog's own tags are in `tags`)
  table_owners: string[];                     // emails named as owners of this table itself
}
export type Badge = "certified" | "deprecated";
export interface PersonRef { email: string | null; name: string; via?: "table" }

export interface TableDetail extends CatalogRow {
  location: string | null;
  columns: TableColumn[];
  lineage: { source_full_name: string; target_full_name: string }[];
  curation: { description_by: string | null; description_at: string | null; badge_by: string | null; badge_at: string | null;
              updated_by: string | null; updated_at: string | null; version: number };
  can_curate: boolean;
  replaced_by_id?: number | null;
  // "Use this table": the name and a first query written the platform's way, and a link to open it there
  use?: { name: string | null; query: string | null; language: string | null; open_url: string | null; open_label: string | null };
}
export interface TableColumn {
  position: number; column_name: string; data_type: string; nullable: boolean | number; description: string | null;
  source_description?: string | null; description_from?: "catos" | "source" | null;
  description_by?: string | null; description_at?: string | null;
  term?: { id: number; name: string; definition: string } | null;   // its business glossary term
}
/** A business glossary term: what the company means by a word, linked to the columns that hold it. */
export interface GlossaryTerm {
  id: number; name: string; definition: string; domain_id: number | null; domain_name: string | null; owner: string | null;
  column_count: number; created_by: string | null; created_at: string; updated_by: string | null; updated_at: string | null;
}
export interface AuditEntry {
  id: number; at: string; actor: string; action: string; target_type: string;
  target_id: string | null; target_name: string | null; details: Record<string, unknown> | null;
}
export interface AuditPage { items: AuditEntry[]; total: number; actions?: string[]; actors?: string[] }

export interface ProductSchema {
  cadence_source_id: number; container: string; schema_name: string; source_type: string; source_name: string; table_count: number;
}
export interface DataProduct {
  id: number; name: string; description: string | null; owner: string | null;
  purpose: string | null; used_by: string | null; refresh: Refresh | null;
  table_count: number; schemas: ProductSchema[]; assets: ProductAsset[]; can_manage: boolean;
  regions: { id: number; name: string }[]; markets: { id: number; name: string; region_id: number | null }[];
  domain: ProductDomain | null;
  product_type: ProductType | null; status: ProductStatus; can_certify: boolean; own_review?: boolean;
  published_at?: string | null; published_by?: string | null; certified_at?: string | null; certified_by?: string | null;
  review_note?: string | null; reviewed_by?: string | null; reviewed_at?: string | null;
  created_at: string; updated_at: string | null;
}
/** Where a product sits in the domain tree: chain[0] is its line of business. */
export interface ProductDomain {
  id: number; name: string; level?: number; path?: string[]; chain?: { id: number; name: string; level: number }[];
}
export type ProductType = "bronze" | "silver" | "gold" | "analytical" | "source_system";
export type ProductStatus = "draft" | "published" | "certified";
export type LifecycleAction = "publish" | "withdraw" | "send_back" | "certify" | "revoke";

/** A table's SLA, data promises and target % per quality dimension. */
export interface TablePromises {
  sla_frequency: Refresh | null; sla_ready_by: string | null; sla_note: string | null;
  promises: string[]; targets: Partial<Record<Dimension, number>>; version: number;
  updated_by: string | null; updated_at: string | null; can_edit?: boolean;
}
/** Is a table meeting its SLA, from when Databricks last changed the data. */
export interface SlaCheck {
  state: "on_time" | "late" | "unknown" | "none"; text: string;
  last_updated?: string | null; checked_at?: string | null; late_since?: string;
  frequency?: Refresh; ready_by?: string | null; mine?: boolean;
}
export interface ChecklistItem { key: string; label: string; done: boolean | null; hint: string | null }   // null = doesn't apply
export interface TargetGap { dimension: Dimension; target: number; score: number | null; text: string }
export interface OnboardingTable {
  table_id: number; table_name: string; full_name: string; source_name: string; source_type: string;
  asset_type: string | null; column_count: number | null;
  description: string | null; description_from_source: boolean; notes_version: number;
  promises: TablePromises;
  sla_check: SlaCheck | null;
  quality: {
    supported: boolean; gaps: TargetGap[]; profiled_at?: string | null; active?: number; suggested?: number;
    running?: ("profile" | "check")[]; score?: number | null; checked_at?: string | null; rows_checked?: number | null;
    dimensions?: Partial<Record<Dimension, { score: number | null }>>;
  };
  described: ChecklistItem[]; checks: ChecklistItem[];
  ready_to_publish: boolean; ready_to_certify: boolean; can_edit: boolean; can_manage_quality: boolean;
}
export interface Onboarding {
  product_id: number; status: ProductStatus; product_type: ProductType | null;
  published_at: string | null; published_by: string | null; certified_at: string | null; certified_by: string | null;
  review_note: string | null; reviewed_by: string | null; reviewed_at: string | null;
  product_items: ChecklistItem[]; tables: OnboardingTable[];
  counts: { tables: number; described: number; quality_tables: number; profiled: number; with_rules: number; meeting_targets: number };
  ready: { publish: boolean; certify: boolean }; attention: boolean; own_review?: boolean; quality_on: boolean; sample_fraction: number | null;
  quality_problem: string | null;     // why DQX can't run on this server right now (null = it can)
  actions: Record<LifecycleAction, boolean>; can_edit: boolean;
}
export type Refresh = "realtime" | "hourly" | "daily" | "weekly" | "monthly" | "on_demand";
/** A single table or report in a product. table_id is null when it isn't in the catalog right now. */
export interface ProductAsset {
  source_system_id: number; full_name: string; table_name: string; source_name: string; source_type: string;
  table_id: number | null; asset_type: string | null; missing: boolean;
}
export interface Market { id: number; kind: "region" | "market"; name: string; region_id: number | null; product_count: number; can_manage: boolean }
export interface Markets { regions: Market[]; markets: Market[]; can_add: boolean }

export interface AccessRequest {
  id: number; requester: string; target_type: "table" | "product"; target_name: string;
  full_name: string | null; data_product_id: number | null; table_id: number | null;
  access: "read" | "write"; reason: string; status: "pending" | "approved" | "declined" | "withdrawn";
  decided_by: string | null; decision_note: string | null; created_at: string; decided_at: string | null;
  can_decide: boolean; grant: string | null;     // the GRANT to run in the source, once approved
}

export interface DomainTag { value: string; table_count: number; domain_id: number | null }

/** Column lineage of one table: `column` is this table's, `other_column` the one it comes from or feeds. */
export interface ColumnLink { column: string; table: string; other_column: string; table_id: number | null; last_seen: string | null }
export interface ColumnLineage { supported: boolean; can_read: boolean; read_at: string | null; read_by: string | null; days: number; truncated: boolean; upstream: ColumnLink[]; downstream: ColumnLink[] }
export interface Domain {
  id: number; name: string; description: string | null; owner: string | null;
  parent_id: number | null; level: number; path: string[]; child_count: number;   // level 1 = line of business
  products: { id: number; name: string; table_count: number }[];
  table_count: number; total_table_count: number; can_manage: boolean;            // total: with the levels below
}

export interface Person {
  id: number; email: string; display_name: string | null; is_active: boolean | number; roles: RoleKey[];
  products: Record<"product_owner" | "data_steward", { id: number; name: string }[]>;
}
export interface Role {
  key: RoleKey; label: string; description: string; per_product: boolean;
  permissions: Partial<Record<Permission, PermissionValue>>;
}
export interface DevUser { email: string; display_name: string | null; roles: RoleKey[] }

// ----------------------------------------------------------------- data quality (Databricks DQX)
/** A DQX check as DQX writes it: { check: { function, arguments }, filter?, ... } */
export interface DqCheckBody { check?: { function?: string; arguments?: Record<string, unknown> }; filter?: string; [k: string]: unknown }
export interface DqRule {
  id: number; name: string; criticality: "error" | "warn"; status: "suggested" | "active" | "off";
  origin: "profiler" | "edited" | "person"; check: DqCheckBody; updated_by: string | null; updated_at: string;
  dimension: Dimension | null;
}
export type Dimension = "completeness" | "uniqueness" | "validity" | "accuracy" | "consistency" | "timeliness";
/** One dimension on the table page: its score in the latest run (null = no error checks measured it). */
export interface DqDimension {
  key: Dimension; label: string; question: string; score: number | null; rows_failed: number | null;
  exact: boolean; warn_rows: number; checks_in_run: number; active_checks: number;
}
export interface DqCheckResult { name: string; criticality: string; rows: number; columns: string[]; example: string | null; dimension?: Dimension; scope?: "table" }
/** Failing rows a check run brought back: text values are "•••" unless the table shows them. */
export interface DqSamples { columns: string[]; masked: boolean; rows: { values: (string | null)[]; errors: string[]; warnings: string[] }[] }
export interface DqErrorRecords { keep_samples: boolean; show_text: boolean; quarantine_table: string | null; updated_by: string | null; updated_at: string | null }
export interface DqPipeline { table: string; checks: unknown[]; count: number; snippet: string; skipped: string[]; results_table: string | null; can_manage: boolean }
/** One run of the checks inside the pipeline that writes the table. It never changes the table's own score. */
export interface DqPipelineRun { id: number; finished_at: string; started_by: string | null; rows_checked: number; rows_failed: number; rows_warned: number; score: number | null; checks: DqCheckResult[] }
export interface DqRun {
  id: number; kind: "profile" | "check" | "details" | "collect"; table_full_name?: string; status: RunStatus; run_url: string | null;
  started_by: string | null; started_at: string; finished_at: string | null;
  rows_checked: number | null; rows_failed: number | null; rows_warned: number | null; score: number | null;
  result: { checks?: DqCheckResult[]; suggested?: number; samples?: DqSamples | null; samples_hidden?: boolean;
            quarantine?: { table: string; rows: number | null; error: string | null } } | null; message: string | null;
}
/** One column as DQX's profile run saw it. min/max only for numbers and dates (text values stay in Databricks). */
export interface DqColumnProfile { name: string; nulls: number; empty: number; distinct: number; min: string | null; max: string | null }
export interface DqProfile { rows: number; sampled: boolean; exact?: boolean; columns: DqColumnProfile[]; profiled_at: string }
export interface DqSchedule { cadence: "daily" | "weekly"; next_run_at: string; updated_by: string | null; updated_at: string }
export interface DqTableView {
  table_id: number; full_name: string; can_manage: boolean;
  schedule: DqSchedule | null; error_records?: DqErrorRecords; profile: DqProfile | null; stats: DqStats | null;
  setup: { ready: boolean; problem: string | null; compute: string | null };
  rules: DqRule[]; runs: DqRun[]; score: number | null; history: number[]; dimensions: DqDimension[];
  pipeline?: { results_table: string | null; runs: DqPipelineRun[] };
}
export interface DqScore { score: number; checked_at: string; history: number[] }
export interface DqOverviewRow {
  table_id: number | null; source_system_id: number; full_name: string; active: number; suggested: number;
  score: number | null; checked_at: string | null; rows_checked: number | null; rows_failed: number | null; history: number[];
}
/** Size and freshness of a table, from DESCRIBE DETAIL in Databricks. */
export interface DqStats { size_bytes: number | null; num_files: number | null; row_count: number | null; last_modified: string | null; checked_at: string }
export interface DqAlert {
  kind: "score_drop" | "run_failed"; table_id: number; table_name: string; full_name: string; message: string; at: string;
  score?: number; previous?: number; run_id?: number;
}
export interface DqRollup {
  score: number | null; tables: number; tables_checked: number; worst: { table_id: number; name: string; score: number } | null;
  dimensions?: Partial<Record<Dimension, { score: number | null; tables: number }>>;
}
export interface DqRollups { products: Record<string, DqRollup>; domains: Record<string, DqRollup> }
