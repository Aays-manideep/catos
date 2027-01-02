"""
Catalog tables: data products (a business purpose, who uses it, how often it refreshes, regions and markets)
and what they're made of: whole scheduled schemas and/or single tables and reports from any source
(data_product_assets, keyed by source + full name so a re-scan keeps them),
the admin-managed lists of regions and markets (markets),
business domains: a line-of-business hierarchy (levels 1, 2, 3...) that groups data products
(a product sits in at most one domain),
access requests: someone asks for a table or data product, its owners decide,
and curation: what people write in CatOS about a table (description, badge, tags, owners, column
descriptions). Curation is keyed by source + full name, not table_metadata's id, because those ids change
with every approved scan and a re-scan must never wipe what people wrote. No foreign keys: rows go when
their source is deleted (see "source.deleting" in curation.py).
Depends on onboarding (cadence_sources), so onboarding's tables are registered first.
"""

import app.onboarding.tables  # noqa: F401  (parents first)
from app.core.database import register_columns, register_tables

TABLES = [
    ("data_products", """
    id          {PK},
    name        {NAME} NOT NULL UNIQUE,
    description {LONG},
    owner       {NAME},
    created_at  {TS} NOT NULL"""),
    ("data_product_schemas", """
    id                {PK},
    data_product_id   INTEGER NOT NULL REFERENCES data_products(id) ON DELETE CASCADE,
    cadence_source_id INTEGER NOT NULL REFERENCES cadence_sources(id) {CASCADE},
    UNIQUE (data_product_id, cadence_source_id)"""),
    ("domains", """
    id          {PK},
    name        {NAME} NOT NULL UNIQUE,
    parent_id   INTEGER REFERENCES domains(id),  -- NULL = a line of business (level 1); else the level above
    description {LONG},
    owner       {NAME},
    created_at  {TS} NOT NULL"""),
    ("domain_products", """
    id              {PK},
    domain_id       INTEGER NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    data_product_id INTEGER NOT NULL REFERENCES data_products(id) {CASCADE},
    UNIQUE (data_product_id)"""),
    ("access_requests", """
    id              {PK},
    requester       {NAME} NOT NULL,               -- email of the person asking
    target_type     {CODE} NOT NULL,               -- table | product
    full_name       {FULL},                        -- the table (catalog.schema.table), for target_type = table
    source_type     {CODE},                        -- unity, snowflake, sqlserver... (to suggest the GRANT)
    data_product_id INTEGER,                       -- for target_type = product (no FK: the request outlives the product)
    target_name     {NAME} NOT NULL,               -- what was asked for, as shown then
    access          {CODE} NOT NULL,               -- read | write
    reason          {LONG} NOT NULL,
    status          {CODE} NOT NULL,               -- pending | approved | declined | withdrawn
    decided_by      {NAME},
    decision_note   {LONG},
    created_at      {TS} NOT NULL,
    decided_at      {TS}"""),
]

TABLES += [
    ("table_notes", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME},                         -- hash of source + full name: short enough to index uniquely
    description      {LONG},                         -- written in CatOS; shown instead of the source's
    description_by   {NAME},
    description_at   {TS},
    badge            {CODE},                         -- NULL | certified | deprecated
    badge_note       {LONG},                         -- why (certified: what it's good for; deprecated: why not)
    replaced_by      {FULL},                         -- deprecated: the full name of the table to use instead
    badge_by         {NAME},
    badge_at         {TS},
    version          INTEGER NOT NULL DEFAULT 0,     -- +1 on every change: catches two people editing at once
    updated_by       {NAME},
    updated_at       {TS}"""),
    ("column_notes", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME},
    column_name      {NAME} NOT NULL,
    description      {LONG} NOT NULL,
    updated_by       {NAME},
    updated_at       {TS} NOT NULL"""),
    ("table_labels", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME},
    kind             {CODE} NOT NULL,                -- tag | owner
    value            {NAME} NOT NULL,                -- the tag, or the owner's email
    value_key        {NAME},                         -- the value in lower case (one "Gold" and "gold" per table)
    added_by         {NAME},
    added_at         {TS} NOT NULL"""),
]

INDEXES = [
    ("ix_table_notes_source", "table_notes", "source_system_id"),
    ("ix_column_notes_source", "column_notes", "source_system_id"),
    ("ix_table_labels_source", "table_labels", "source_system_id"),
    # search looks notes and tags up by the table's name (names stay far below SQL Server's index key limit)
    ("ix_table_notes_lookup", "table_notes", "source_system_id, table_full_name"),
    ("ix_table_labels_lookup", "table_labels", "source_system_id, table_full_name"),
]

register_tables(TABLES, INDEXES)

# added after the table first shipped: existing databases get them on the next start
PRODUCT_TABLES = [
    ("data_product_assets", """
    id               {PK},
    data_product_id  INTEGER NOT NULL REFERENCES data_products(id) ON DELETE CASCADE,
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME} NOT NULL,                -- hash of source + full name (see curation.table_key)
    added_by         {NAME},
    added_at         {TS} NOT NULL,
    UNIQUE (data_product_id, table_key)"""),
    ("markets", """
    id          {PK},
    kind        {CODE} NOT NULL,                     -- region | market
    name        {NAME} NOT NULL,
    region_id   INTEGER,                             -- a market's region (optional)
    created_at  {TS} NOT NULL,
    UNIQUE (kind, name)"""),
    ("data_product_markets", """
    id              {PK},
    data_product_id INTEGER NOT NULL REFERENCES data_products(id) ON DELETE CASCADE,
    market_id       INTEGER NOT NULL REFERENCES markets(id),
    UNIQUE (data_product_id, market_id)"""),
]
register_tables(PRODUCT_TABLES, [
    ("ix_product_assets_key", "data_product_assets", "table_key"),
    ("ix_product_assets_source", "data_product_assets", "source_system_id"),
])

register_columns([
    ("data_products", "purpose", "{LONG}"),          # the business question it answers
    ("data_products", "used_by", "{LONG}"),          # who uses it (teams, dashboards, models)
    ("data_products", "refresh", "{CODE}"),          # how often the data changes: realtime, hourly, daily...
    ("data_products", "updated_at", "{TS}"),
    ("domains", "parent_id", "INTEGER REFERENCES domains(id)"),
    ("table_notes", "table_key", "{NAME}"), ("table_notes", "version", "INTEGER NOT NULL DEFAULT 0"),
    ("table_notes", "updated_by", "{NAME}"), ("table_notes", "updated_at", "{TS}"),
    ("column_notes", "table_key", "{NAME}"),
    ("table_labels", "table_key", "{NAME}"), ("table_labels", "value_key", "{NAME}"),
])
# The unique indexes on these keys are made by CurationRepository.prepare(), after it fills the keys of rows
# saved before the keys existed (an index can't be unique while those are still empty).

# Hardik's onboarding flow (Excel sketch): a product type, a life cycle (draft -> published -> certified, with
# a steward's review in between), and per table an SLA, plain-language promises and a target per quality
# dimension. Existing products count as published (see ProductLifecycle.prepare).
register_columns([
    ("data_products", "product_type", "{CODE}"),     # bronze | silver | gold | analytical | source_system
    ("data_products", "status", "{CODE}"),           # draft | published | certified
    ("data_products", "published_at", "{TS}"), ("data_products", "published_by", "{NAME}"),
    ("data_products", "certified_at", "{TS}"), ("data_products", "certified_by", "{NAME}"),
    ("data_products", "review_note", "{LONG}"),      # the steward's last note (why sent back, or certified with)
    ("data_products", "reviewed_by", "{NAME}"), ("data_products", "reviewed_at", "{TS}"),
])
PROMISE_TABLES = [
    ("table_promises", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME} NOT NULL UNIQUE,         -- hash of source + full name, like curation
    sla_frequency    {CODE},                         -- realtime | hourly | daily | weekly | monthly | on_demand
    sla_ready_by     {CODE},                         -- HH:MM, the time of day the data is ready (optional)
    sla_note         {LONG},
    promises_json    {LONG},                         -- a JSON list of short commitments
    targets_json     {LONG},                         -- target % per dimension, e.g. completeness 98
    version          INTEGER NOT NULL DEFAULT 0,     -- +1 on every change: catches two people editing at once
    updated_by       {NAME},
    updated_at       {TS}"""),
]
register_tables(PROMISE_TABLES, [("ix_table_promises_source", "table_promises", "source_system_id")])

# Panel 10 of the sketch: a table's transformation (what writes it) and usage (what reads it), read from
# Databricks' system.access.table_lineage when someone asks, and kept here so the page doesn't query each time.
ACTIVITY_TABLES = [
    ("table_activity", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME} NOT NULL UNIQUE,
    activity_json    {LONG},                         -- writes / reads, as the connector returned them
    read_at          {TS},
    read_by          {NAME}"""),
]
register_tables(ACTIVITY_TABLES, [("ix_table_activity_source", "table_activity", "source_system_id")])

# Column-level lineage of a table, read from Databricks when someone asks (column_lineage.py).
COLUMN_LINEAGE_TABLES = [
    ("table_column_lineage", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME} NOT NULL UNIQUE,
    lineage_json     {LONG},                         -- column to column links: names only
    read_at          {TS},
    read_by          {NAME}"""),
]
register_tables(COLUMN_LINEAGE_TABLES, [("ix_table_column_lineage_source", "table_column_lineage", "source_system_id")])


# The business glossary (glossary.py): terms and what they mean, and the columns that hold them.
GLOSSARY_TABLES = [
    ("glossary_terms", """
    id          {PK},
    name        {NAME} NOT NULL,
    name_key    {NAME} NOT NULL UNIQUE,            -- the name in lower case: one "Net sales" however it is typed
    definition  {LONG} NOT NULL,
    domain_id   INTEGER,                           -- optional: the domain the term belongs to (no FK: terms outlive domains)
    owner       {NAME},
    created_by  {NAME},
    created_at  {TS} NOT NULL,
    updated_by  {NAME},
    updated_at  {TS}"""),
    ("column_terms", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    table_key        {NAME} NOT NULL,
    column_name      {NAME} NOT NULL,
    term_id          INTEGER NOT NULL REFERENCES glossary_terms(id) {CASCADE},
    linked_by        {NAME},
    linked_at        {TS} NOT NULL,
    UNIQUE (table_key, column_name)"""),
]
register_tables(GLOSSARY_TABLES, [("ix_column_terms_term", "column_terms", "term_id"),
                                  ("ix_column_terms_source", "column_terms", "source_system_id")])
