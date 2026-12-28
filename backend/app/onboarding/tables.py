"""
Onboarding tables: connected sources, what to scan and how often, every scan, and what scans found.
Tokens like {PK} and {NAME} are filled in per database (SQLite / Azure SQL) by app/core/database.py.
"""

from app.core.database import register_columns, register_tables

TABLES = [
    ("source_systems", """
    id               {PK},
    name             {NAME} NOT NULL UNIQUE,
    source_type      {CODE} NOT NULL,          -- connector key: unity / snowflake / adls / fake
    description      {LONG},
    connection_notes {LONG},                   -- non-secret details only; secrets stay in .env / Key Vault
    is_active        INTEGER NOT NULL DEFAULT 1,
    created_at       {TS} NOT NULL,
    updated_at       {TS} NOT NULL"""),
    ("cadence_sources", """
    id               {PK},
    source_system_id INTEGER NOT NULL REFERENCES source_systems(id) {CASCADE},
    container        {NAME} NOT NULL,          -- catalog / database / storage container
    schema_name      {NAME} NOT NULL,
    cadence          {CODE} NOT NULL,          -- manual / hourly / every_6_hours / daily / weekly
    is_active        INTEGER NOT NULL DEFAULT 1,
    last_run_at      {TS},
    next_run_at      {TS},
    created_at       {TS} NOT NULL,
    UNIQUE (source_system_id, container, schema_name)"""),
    ("scan_runs", """
    id                {PK},
    cadence_source_id INTEGER NOT NULL REFERENCES cadence_sources(id) {CASCADE},
    trigger_type      {CODE} NOT NULL,         -- manual / schedule
    status            {CODE} NOT NULL,         -- running / success / failed
    review_status     {CODE} NOT NULL DEFAULT 'none',  -- none / pending / verified / rejected / superseded
    started_at        {TS} NOT NULL,
    finished_at       {TS},
    reviewed_at       {TS},
    tables_found      INTEGER NOT NULL DEFAULT 0,
    columns_found     INTEGER NOT NULL DEFAULT 0,
    lineage_found     INTEGER NOT NULL DEFAULT 0,
    changes_found     INTEGER NOT NULL DEFAULT 0,
    notes             {LONG},
    error             {LONG}"""),
    ("table_metadata", """
    id                {PK},
    cadence_source_id INTEGER NOT NULL REFERENCES cadence_sources(id) {CASCADE},
    scan_run_id       INTEGER NOT NULL REFERENCES scan_runs(id) {CASCADE},
    source_system_id  INTEGER NOT NULL,
    container         {NAME} NOT NULL,
    schema_name       {NAME} NOT NULL,
    table_name        {NAME} NOT NULL,
    full_name         {FULL} NOT NULL,         -- e.g. catalog.schema.table
    asset_type        {CODE},
    format            {CODE},
    description       {LONG},
    location          {LONG},
    column_count      INTEGER NOT NULL DEFAULT 0,
    status            {CODE} NOT NULL,         -- pending / current
    scanned_at        {TS} NOT NULL"""),
    ("column_metadata", """
    id          {PK},
    table_id    INTEGER NOT NULL REFERENCES table_metadata(id) ON DELETE CASCADE,
    column_name {NAME} NOT NULL,
    data_type   {LONG} NOT NULL,
    nullable    INTEGER NOT NULL,
    position    INTEGER NOT NULL,
    description {LONG}"""),
    ("tag_metadata", """
    id        {PK},
    table_id  INTEGER NOT NULL REFERENCES table_metadata(id) ON DELETE CASCADE,
    tag_key   {NAME} NOT NULL,                 -- e.g. domain, layer, source_system (Unity Catalog tags)
    tag_value {LONG}"""),
    ("lineage_metadata", """
    id                {PK},
    cadence_source_id INTEGER NOT NULL REFERENCES cadence_sources(id) {CASCADE},
    scan_run_id       INTEGER NOT NULL REFERENCES scan_runs(id) {CASCADE},
    source_full_name  {FULL} NOT NULL,
    target_full_name  {FULL} NOT NULL,
    source_type       {CODE},
    target_type       {CODE},
    last_seen         {TS},
    status            {CODE} NOT NULL          -- pending / current"""),
]

INDEXES = [
    ("ix_table_status", "table_metadata", "cadence_source_id, status"),
    ("ix_table_run", "table_metadata", "scan_run_id"),
    ("ix_column_table", "column_metadata", "table_id"),
    ("ix_tag_table", "tag_metadata", "table_id"),
    ("ix_lineage_run", "lineage_metadata", "scan_run_id"),
    ("ix_run_cadence", "scan_runs", "cadence_source_id"),
]

register_tables(TABLES, INDEXES)
# added later: which running copy of CatOS started a scan (laptop or Azure). Both can share one database, and
# on start-up each copy only marks its *own* leftover "running" scans as failed.
register_columns([("scan_runs", "started_on", "{NAME}")])
