"""
Data quality tables (Databricks DQX).

dq_rules  the checks for a table, as DQX writes them. The DQX profiler suggests them (status 'suggested');
          a data steward or engineer turns them on ('active') or off ('off'). Only active checks run.
dq_runs   every DQX job CatOS started: a profile (suggests checks, profiles columns), a check run (scores the table) or
          a collect run (picks up pipeline results). Kind 'pipeline' is a run of the checks inside someone's pipeline:
          it covers the rows that run was writing, so it never changes the table's own score.
dq_schedules  tables whose checks run by themselves (daily or weekly), and when next.
dq_table_stats  size, files, rows and when the data last changed, per table (from DESCRIBE DETAIL in Databricks).

A table is named by its source and full name (catalog.schema.table), not by table_metadata's id: those ids
change every time a newer scan is approved, but the checks and the score history belong to the table.
No foreign keys: when a source is deleted, the repository removes its rows (see "source.deleting").
"""

import app.catalog.tables  # noqa: F401  (parents first)
from app.core.database import register_columns, register_tables

TABLES = [
    ("dq_rules", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    name             {NAME} NOT NULL,
    criticality      {CODE} NOT NULL,               -- error (counts against the score) | warn (reported only)
    check_json       {LONG} NOT NULL,               -- the DQX check as JSON: its function, arguments and filter
    status           {CODE} NOT NULL,               -- suggested | active | off
    origin           {CODE} NOT NULL,               -- profiler | edited
    updated_by       {NAME},
    updated_at       {TS} NOT NULL"""),
    ("dq_runs", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    kind             {CODE} NOT NULL,               -- profile | check
    status           {CODE} NOT NULL,               -- running | success | failed
    external_id      {NAME},                        -- the Databricks run id
    run_url          {FULL},                        -- link to the run in Databricks
    started_by       {NAME},
    started_at       {TS} NOT NULL,
    finished_at      {TS},
    rows_checked     INTEGER,
    rows_failed      INTEGER,                       -- rows breaking at least one 'error' check
    rows_warned      INTEGER,                       -- rows breaking at least one 'warn' check
    score            {NUM},                         -- % of rows with no errors
    result_json      {LONG},                        -- per check: rows that broke it and one example message
    message          {LONG}"""),
    ("dq_schedules", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    cadence          {CODE} NOT NULL,               -- daily | weekly
    next_run_at      {TS} NOT NULL,
    updated_by       {NAME},
    updated_at       {TS} NOT NULL"""),
    ("dq_table_options", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    keep_samples     INTEGER NOT NULL,              -- 1: keep up to 100 failing rows of each run, to show in CatOS
    show_text        INTEGER NOT NULL,              -- 1: those rows show text values too (else masked as •••)
    quarantine_table {FULL},                        -- catalog.schema.table that gets every failing row, or NULL
    updated_by       {NAME},
    updated_at       {TS} NOT NULL"""),
    ("dq_table_stats", """
    id               {PK},
    source_system_id INTEGER NOT NULL,
    table_full_name  {FULL} NOT NULL,
    size_bytes       {BIG},
    num_files        INTEGER,
    row_count        {BIG},
    last_modified    {TS},                          -- when the table's data last changed
    checked_at       {TS} NOT NULL"""),
]

INDEXES = [
    ("ix_dq_rules_source", "dq_rules", "source_system_id"),
    ("ix_dq_runs_source", "dq_runs", "source_system_id"),
    ("ix_dq_schedules_source", "dq_schedules", "source_system_id"),
    ("ix_dq_stats_source", "dq_table_stats", "source_system_id"),
    ("ix_dq_options_source", "dq_table_options", "source_system_id"),
]

register_tables(TABLES, INDEXES)
# added later: which of the six quality dimensions a check measures (see dimensions.py)
register_columns([("dq_rules", "dimension", "{CODE}"),
                  # where this table's pipeline saves the result of each run (catalog.schema.table), for CatOS to pick up
                  ("dq_table_options", "results_table", "{FULL}"),
                  # a check run's rows failing per dimension, small, for product and domain roll-ups:
                  # {"completeness": 12, ...} (only dimensions with error checks in that run)
                  ("dq_runs", "dimensions_json", "{LONG}")])
