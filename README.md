# CatOS: Aays data catalog

Connects data sources, scans their metadata on a schedule, has people review each scan, and serves the
verified result as a catalog: tables, columns, lineage, tags, data products, line-of-business domains,
access requests, data quality scores (Databricks DQX), and what people write about each table (descriptions,
Certified / Deprecated badges, tags, owners). Roles decide who can do what; an audit log records every change.

| Folder | What | Stack |
|---|---|---|
| [`backend/`](backend) | The API: connectors, scanner, scheduler, roles, DQX runs | Python, FastAPI, Azure SQL |
| [`backend/dqx/`](backend/dqx) | The notebook CatOS starts in Databricks to run DQX | PySpark, databricks-labs-dqx |
| [`frontend/`](frontend) | The page people use | React + TypeScript (Vite), React Router, TanStack Query, Tailwind CSS |
| [`.github/workflows/`](.github/workflows) | Test and deploy on every push to `main` | GitHub Actions |
| [`DEPLOY.md`](DEPLOY.md) | One-time Azure setup: page + API, or one app on the free plan | App Service, Static Web Apps, Key Vault, Managed Identity |

Both halves are split into the same modules: **onboarding** (sources, schedules, scans, review),
**catalog** (verified tables, curation, data products, domains, access requests), **admin** (people, roles, audit log),
**dq** (data quality with DQX). `MODULES` in `backend/.env` turns them on.

## Run it on your laptop (Windows, two terminals)

**Terminal 1: backend** (Python 3.11+)

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # then set ADMIN_EMAILS=your.email@aaysanalytics.com
pytest -q
uvicorn main:app --reload
```

**Terminal 2: frontend** (Node.js 20 or newer: https://nodejs.org)

```powershell
cd frontend
npm install                   # first time, and after package.json changes
npm run dev
```

Open **http://localhost:5173**. Pick who you are from the account menu (top right), under **See the app as**.
The page forwards every `/api/...` call to the backend on port 8000, exactly like Azure does, so the
code never contains a backend address.

Useful frontend commands: `npm run typecheck`, `npm run build` (type-check + production build into `dist/`).

## Sources it reads

| Source | Signs in with | Lineage from |
|---|---|---|
| Databricks Unity Catalog | `az login` / managed identity / service principal | `system.access.table_lineage` with a SQL warehouse; without one, the lineage REST API table by table |
| Snowflake Horizon | key pair (key in Key Vault) | not yet |
| SQL Server / Azure SQL | Microsoft Entra token, no password | view dependencies and foreign keys |
| PostgreSQL | Entra token (Azure Database for PostgreSQL) or a password from Key Vault | view dependencies and foreign keys |
| ADLS Gen2 / Blob Storage | `az login` / managed identity | none |
| Power BI | `az login` / managed identity (member of the workspace, Build on its models) | source table → model table → report |

**Column lineage** (Databricks): read on request from a table's Lineage tab, from `system.access.column_lineage`
or, without a SQL warehouse, the lineage REST API one column at a time. It is kept until someone reads it again.

**Power BI** maps workspace → catalog, semantic model → schema, model tables → tables (columns and measures),
reports → assets of type *Report* with a link to open them in Power BI. It uses the normal Power BI REST API as
whoever CatOS signs in as, so no Power BI admin is needed. Exact source tables need the admin scanner APIs; without
them CatOS links a model table to a scanned table with the same name in the model's SQL database, and only when exactly
one matches (`POWERBI_WORKSPACES` limits which workspaces are offered). Home's **Reports** search and Discover's
*Data / Reports* filter show reports.

Tags (Unity Catalog) come along with each scan. A table's `domain` tag puts it in that domain.
Tags and lineage are extras: if CatOS can't read them, the scan still succeeds and says so in its notes.

## Data quality (DQX)

DQX needs Spark, so CatOS starts [`backend/dqx/catos_dqx.py`](backend/dqx/catos_dqx.py) as a one-time
Databricks job run (serverless, or `DQX_CLUSTER_ID`) and reads the small summary it returns. No SQL warehouse needed.

1. **Suggest checks**: the DQX profiler looks at a sample of the table and proposes checks (not null, ranges, allowed values).
2. **Accept**: a data steward, data engineer or admin turns checks on, edits limits, or sets them to *warning*.
3. **Run checks**: the score is the share of rows that break no *error* check. Each check shows how many rows broke it,
   with one example message. Row-level results stay in Databricks.

Suggest checks also profiles each column (how filled, distinct values, and the range of numbers and dates),
shown in the table's Columns tab. Checks can run by themselves every day or week; the scheduler starts them
and collects the results with nobody watching.

Scores appear on the Discover cards, the table page's Quality tab and the **Data quality** page (worst first),
which also shows a score **per data product and per domain** (share of all checked rows that pass; a domain
includes the levels below it).

- **Alerts** in MyCat (and on the bell): a table's score fell by a point or more, or its latest suggestion/check
  run failed. Only for tables you can manage checks on; each clears by itself when a newer run succeeds.
- **Size and freshness**: every DQX run also reads `DESCRIBE DETAIL` and a row count for its table; the Data quality
  page can read a whole Databricks schema in one run. Cards and table pages then show rows, size and when the data
  last changed, in amber after 7 days without new data.
- **Cost**: each run uses Databricks serverless compute. Add `databricks-labs-dqx` once under the notebook's
  **Environment → Dependencies** so runs don't reinstall it; leave schedules on *Never* while testing.
- DQX only runs on Databricks (Unity Catalog) tables; other sources say so instead of offering checks.

Setup: [DEPLOY.md step 7](DEPLOY.md#7-data-quality-dqx).

## The screens (Hardik's sketch, 10 panels)

| # | Panel | Where |
|---|---|---|
| 1 | CatOS home: the name top left, your account top right, one search box | `/` (full screen) |
| 2 | Onboard +: start a product, see every product's progress | `/onboard` |
| 3-7 | The flow, five steps side by side: fill in form → ADB schema & tables → run profiling → quality rules → publish, review, certify | `/onboard/new`, `/onboard/{id}?step=...` |
| 8 | Data discovery: results, with filters on the right (domain, subdomain, source, analytical/product type, where) | `/catalog` |
| 9 | Domain tree: line of business → domain → subdomain → data product → tables | `/domains` |
| 10 | Table: description and owner; columns, lineage, transformation, usage (plus quality and history) | `/catalog/{id}` |

Transformation and usage come from Databricks' `system.access.table_lineage` (last 90 days): what writes the
table and what reads it, by whom, how often. Reading runs one query on the SQL warehouse, so it happens when a
curator presses **Read from Databricks**, and the result is kept until someone reads it again.

Still waiting on Databricks write access: SQL rules across tables (join/union) and saving error records as
`prd_name_tablename`. The quality-rules step shows both, marked as waiting.

## Data products: the onboarding flow

A data product is data packaged for a business purpose, with someone accountable for it. It's onboarded the
way Hardik's sketch draws it: **onboard → tables → profiling → quality rules → publish → review → certify.**

**Onboard → +** opens the form (step 1 of the flow) and saves a **draft**; tables are picked in step 2. The older
five-step form below is still how an existing product's owner and regions are edited from its product page:

1. **Product details:** name; **domain** (line of business → domain → subdomain, picked in that order; admins
   can add a missing one right there); **business description** (what it's for, the question it answers);
   **product type** (Bronze, Silver, Gold, Analytical or Source system); who uses it, how often it refreshes, notes.
2. **Owner:** who is accountable. Product owners and data stewards with rights are assigned in User management.
3. **Sources and tables:** pick a source, then a schema, then its tables (or the whole schema, whose future
   tables join automatically). Search works across every source too. Picks are saved by source + table name,
   so a re-scan keeps them.
4. **Regions and markets** (optional): type to find one, or add it on the spot.
5. **Review**, then save as draft.

The product page then shows an **Onboarding** tracker with the rest of the flow:

| Step | What happens | Who |
|---|---|---|
| Tables | Each table gets a **description**, an **SLA** (how often it's refreshed, ready by when), **data promises** (short commitments, up to 10) and a **target %** per quality dimension. "Also use these for the other tables" fills in tables that have none yet, never overwriting. | Admin, the product's owners and stewards, the table's own owners |
| Profiling | **Run profiling** starts DQX on the table (on `DQX_SAMPLE_FRACTION` of the rows) and suggests checks. Each run is a Databricks job. | Admin, data engineers, the product's stewards |
| Quality rules | The table page's quality panel, per table: accept suggestions, add checks, run them. A table is ready when every dimension with a target scores at or above it. A target with no checks behind it counts as not met. | Same as profiling |
| Publish | The owner publishes once the product's details are complete and every table is described. | Admin, the product's owners |
| Review / certify | A data steward certifies once every Databricks table is profiled, checked and meeting its targets, or **sends it back** to draft with a note. They can also take a certification away (with a note). | Admin, the product's data stewards (`products.certify`) |

Tables that DQX can't check (Power BI reports, SQL Server...) skip the quality steps and don't block
certification. If a certified product's tables change, it goes back to "in review". If a table slips below its
target after certification, the product shows **Needs attention**. Every step is in the audit log.

Promises live with the table (by source + full name), so a table in two products shares them, and a re-scan
keeps them. Products made before this flow existed count as published.

The Data products list filters by line of business, domain, subdomain, product type, source, status, and region
or market. Discover filters tables by line of business, domain, subdomain and product type. Belonging to a
product, whole schema or single table, gives the product's owners and stewards their rights on that table:
editing, data quality, access decisions and reviewing its scans.

API: `GET /api/data-products/{id}/onboarding` (the checklist), `PUT /api/catalog/tables/{id}/promises`,
`POST /api/data-products/{id}/fill-promises`, `POST /api/data-products/{id}/lifecycle`
(`publish`, `withdraw`, `send_back`, `certify`, `revoke`).

## Quality dimensions

Every check belongs to one of six dimensions, so a score can say *what* is wrong:
**completeness** (is everything there?), **uniqueness** (duplicates?), **validity** (formats and ranges),
**accuracy** (matches a trusted source?), **consistency** (agrees with itself and other tables?) and
**timeliness** (fresh enough?).

- A suggested check gets its dimension from its DQX function (`is_not_null` → completeness, `is_unique` →
  uniqueness, ranges, lists, dates and patterns → validity, freshness checks → timeliness, cross-table checks →
  consistency). Accuracy is never guessed: a steward sets it, under the check's **Edit** menu.
- The notebook counts the rows failing each dimension (a row breaking two completeness checks counts once), in the
  same pass over the data. CatOS sends which check is in which dimension as a separate `dimensions` parameter, so a
  notebook from before this still runs; its runs, and runs from before this change, show estimates marked "up to".
- The Quality tab shows a bar per dimension and groups the checks by dimension, with **Show only failing**.
  Data products show each dimension across their tables (weighted by rows).
- DQX's suggestions can only fill completeness and validity: the other four need someone who knows the data.
  **Add check** (Quality tab, stewards / data engineers / admins) offers plain choices, each turned into a DQX check
  by the server: *Filled in* (completeness), *No duplicates* (uniqueness, `is_unique`), *One of a list*, *Between
  two numbers*, *Matches a pattern* (validity), *Recent enough* (timeliness: a load/update date no older than N
  days), *Compare two columns* (consistency, e.g. ship date ≥ order date) and *Your own rule* (a SQL condition
  every row must meet, with the dimension you pick, e.g. accuracy). Timeliness, comparisons and own rules use DQX's
  `sql_expression`, so they work on any DQX version. Column names are checked against the table; own rules allow
  one condition (no `;`). Added checks are on at once and marked "added by hand"; the same check twice is refused.

## Describing tables (curation)

Most sources have few descriptions, so people write them in CatOS. On a table page, **Edit details** sets:

- **Description**: shown everywhere instead of the source's (which stays visible as "From the source").
- **Badge**: *Certified* (the right table to use) or *Deprecated* (don't build on it; optionally names the
  table to use instead, which the page links to).
- **Tags** and **table owners**: named owners are shown first and may edit that table.

Column descriptions are edited in place in the Columns tab (the pencil next to each one).

Who can edit: admins, and the product owners and data stewards of the table's data products (`catalog.curate`),
plus anyone named as an owner of the table. Everything is saved by source + table name, so a new scan never wipes
it. Discover's search also finds tables by these descriptions and tags. Nothing is written back to the source.

## Audit log

**Admin portal → Audit log** lists every change: descriptions, badges, tags, owners, people and roles, access
decisions, sources, schedules, scans, data products, domains and data quality checks. Who, what, on which thing and
when, newest first, with filters and **Export CSV**. Admins only. The app never edits or deletes entries, and
values that look like secrets are dropped before anything is written.

## Stress test

`backend/tools/stress_test.py` fills CatOS with thousands of fake tables, times every page's API calls, has several
people edit the same tables at once, checks nothing was duplicated or left out of the audit log, then removes it all.

```
cd backend
.venv\Scripts\activate
python -m tools.stress_test                    # 10,000 tables in a throw-away SQLite file
python -m tools.stress_test --tables 50000     # bigger
python -m tools.stress_test --azure            # CatOS's Azure SQL database from .env (asks first, cleans up)
python -m tools.stress_test --cleanup --azure  # only if a run was stopped half-way
```

Each call is marked OK (under 0.5 s), SLOW (0.5 to 2 s) or TOO SLOW. With `--azure` it adds a source named
`zz-stress-test` (fake rows in CatOS's own database only; no real source, Databricks or Power BI is touched).

Edits are safe with many people at once: each table's details carry a version, so a save based on an older page
gets "someone else changed this" instead of overwriting it; the database keeps one row per table (unique keys);
and a change and its audit entry are saved in one transaction, so neither is ever saved without the other.

## How the pieces talk on Azure

```
 browser ──> Static Web Apps (React page, Microsoft sign-in)      or one App Service serving both
                 │  /api/*  forwarded, with who is signed in         (App Service Authentication, free plan)
                 ▼
             App Service (FastAPI)  ── Managed Identity ──> Key Vault (secrets)
                 │                                   └──> Azure SQL (results), Databricks (scans, DQX jobs), Storage
                 └── Snowflake (key from Key Vault)
```

- Nobody's password or key is in `.env`, the code or GitHub. Secrets sit in Key Vault; everything else signs
  in with the app's Managed Identity (Azure) or your `az login` (laptop).
- Signing in with Microsoft is not enough to see data: an admin has to add the person under **User management**.

## Where things are

```
backend/app/core/        settings, database (tables, added columns, paging), connectors, roles, secrets, modules
backend/app/onboarding/  sources, schedules, scanner (tables, columns, tags, lineage), scheduler, review
backend/app/catalog/     catalog reads, curation (descriptions, badges, tags, owners), data products,
                         domains (levels 1-6), access requests
backend/app/admin/       people and roles; the audit log's page (the log itself is app/core/audit.py)
backend/app/dq/          DQX checks, runs, schedules, alerts, roll-ups, size and freshness: tables, repository,
                         runner (Databricks Jobs API), scheduler, service, router
backend/dqx/             the Databricks notebook DQX runs in
backend/tools/           stress_test.py: load and timing test with fake tables
frontend/src/app/        page shell: top bar, account menu, Admin portal tabs, sign-in/session, page registry
frontend/src/modules/    catalog/ (Home, MyCat, Discover, table page, Data products, Playbooks, Customise),
                         onboarding/ (Connectors: sources, scans, Add source; Services),
                         admin/ (User management, Domains, Audit log), dq/ (Data quality page, Quality tab),
                         soon/ (Reports & KPIs: planned, marked "Soon")
frontend/src/lib/        API client, data hooks (TanStack Query), types, formatting
frontend/src/ui/         shared pieces: dialog, menu, toggle, status pills, icons, toast, score ring
frontend/src/index.css   design tokens (colours, fonts) + a few shared classes; everything else is Tailwind
```

The database has 26 tables. Each module registers its own in `app/<module>/tables.py`; columns added after a
table first shipped are listed with `register_columns`, and every start adds any that are missing.

Adding a page: create it under `frontend/src/modules/<module>/`, then list it in that module's `index.tsx`
(path, title, top-bar label, and the permission it needs; `tab` puts it in the Admin portal).

Pages show only real data: numbers nobody measured yet (usage, scores of unchecked tables) show as
empty or "Soon", never invented.
