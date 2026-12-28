# Backend (FastAPI)

The API for the metadata platform. The page is the React app in [`../frontend`](../frontend).
See the [root README](../README.md) for running both together and [DEPLOY.md](../DEPLOY.md) for Azure.

Scans metadata (tables, columns, lineage) from **Unity Catalog, Snowflake and Azure storage** on a
schedule, keeps each scan for review, and groups schemas into **data products**, all managed from
a one-page admin UI.

## Run it (Windows, VS Code terminal)

```powershell
.venv\Scripts\activate
pip install -r requirements.txt
pytest -q
uvicorn main:app --reload
```

| URL | What |
|---|---|
| http://localhost:8000/docs | API docs (try any endpoint here) |
| http://localhost:5173/ | The page, once the frontend runs (`npm run dev` in `../frontend`) |

First time: put your email in `.env` as `ADMIN_EMAILS=you@aaysanalytics.com`, restart, then pick
yourself with **Switch person** at the bottom of the sidebar. Add other people under **People and roles**.

## Modules

The code is split into modules. Each is a folder under `app/` with the same shape, and
`MODULES` in `.env` says which ones run.

| Module | What it does | Needs |
|---|---|---|
| `onboarding` | Connecting data: sources, schedules, scans, review (verify / reject) | |
| `catalog` | Verified tables, columns, lineage; data products | onboarding |
| `admin` | People, roles, sign-in. Always on | catalog (roles are per data product) |
| `dq` | Data quality. **Placeholder**, parked until approved | catalog |

Inside a module: `tables.py` (its tables), `repository.py` (SQL), `service.py` (rules + permission
checks, no web code), `router.py` (HTTP endpoints), `models.py` (request bodies), `__init__.py`
(the `MODULE` that wires it in). Modules don't import each other's internals: they talk through
services on start-up and two events (`cadence.deleting`, `product.deleting`) for clean-up.

## Roles

| Role | Can do |
|---|---|
| Admin | Everything, including people and roles |
| Product owner | Create data products; edit / delete the ones they own (placeholder for now) |
| Data steward | Verify / reject scans of schemas in **their** data products |
| Data engineer | Sources, schedules, scans; verify / reject any scan |
| Data analyst | Read the catalog, scans and data products |

Product owner and data steward are given per data product (People and roles → Edit → tick the
products). Someone not added, or added with no role, sees nothing. The full matrix is in
`app/core/auth.py` and on the People and roles page.

**Sign-in.** `AUTH_MODE=dev` (laptop): the page's **Switch person** menu picks who you are, so you can
test each role. `AUTH_MODE=easyauth` (Azure): Microsoft sign-in through App Service
Authentication; the app reads the signed-in email from the `X-MS-CLIENT-PRINCIPAL-NAME` header and
ignores **Switch person**. The app refuses to start with `AUTH_MODE=dev` on Azure.
`AUTH_MODE=swa` (Azure, the normal setup): the React app on Static Web Apps signs people in with Microsoft and
forwards `/api` calls here with the signed-in person in the `x-ms-client-principal` header.

**Secrets.** Nothing secret goes in `.env`. Set `KEY_VAULT_URL` and the app reads the secrets it needs from
Azure Key Vault at start-up (your `az login` on a laptop, the App Service's Managed Identity on Azure).
Secret names are listed at the top of `app/core/secrets.py`.
`ADMIN_EMAILS` are made admins on every start, so nobody gets locked out.

## How the scanning module works

```
Admin page ──► source_systems      register a platform (Unity / Snowflake / ADLS / sample)
           ──► cadence_sources     pick a schema + cadence (manual, hourly, 6-hourly, daily, weekly)
                     │
     scheduler (every 30 s) or "Scan now"
                     ▼
               Scanner ── connector: list tables ─► columns ─► lineage
                     │
                     ▼
     table_metadata / column_metadata / lineage_metadata   status = PENDING
                     │
     admin reviews the changes (new / removed / changed tables and columns)
          ├── Verify ─► old metadata for that schema is overwritten, pending becomes CURRENT
          └── Reject ─► pending rows deleted, catalog unchanged
                     │
     data_products ── 1 or 2 scanned schemas, same or different sources
```

**Keep first, verify, then overwrite:** a scan never changes the catalog directly. A newer scan
replaces an older unreviewed one.

## Data model (11 tables)

| Table | Holds |
|---|---|
| `source_systems` | Connected platforms (no secrets; credentials stay in `.env` / Key Vault) |
| `cadence_sources` | Schema to scan + cadence + last/next run |
| `scan_runs` | Every scan: status, counts, changes, review status, errors |
| `table_metadata` | Tables (`full_name` like `catalog.schema.table`), status pending/current |
| `column_metadata` | Columns per table |
| `lineage_metadata` | Source → target table links (Unity: `system.access.table_lineage`) |
| `data_products`, `data_product_schemas` | Products and their 1–2 schemas |
| `users`, `user_roles`, `product_assignments` | People, their roles, which products they own / steward |

## Where the tables live: SQLite or Azure SQL

`DATABASE_BACKEND` in `.env` picks the store. Same 11 tables either way; `init()` creates them on start.

| Backend | Use | Setup |
|---|---|---|
| `sqlite` (default) | Laptop, tests | Nothing. File at `DATABASE_PATH` |
| `azure_sql` | Shared, in `data-pulse-rg` | `aays-metadata-sql` / `metadata-catalog`, free offer (serverless, auto-pauses, no overage billing) |

Azure SQL sign-in uses **Microsoft Entra, no password**: your `az login` locally, the app's managed
identity in Azure. To switch:

1. Install **ODBC Driver 18 for SQL Server** (Microsoft download), then `pip install -r requirements.txt`
2. Your IP must be in the server's firewall (Server → Networking → Add your client IPv4 address)
3. `.env`: `DATABASE_BACKEND=azure_sql`, `AZURE_SQL_SERVER=aays-metadata-sql.database.windows.net`,
   `AZURE_SQL_DATABASE=metadata-catalog`
4. Restart uvicorn. The terminal shows `Metadata store: Azure SQL ...`. The first start can take
   up to a minute while a paused database wakes up (the app retries automatically).

**Keeping it free:** the scheduler does not poll. It sleeps until the next scan is due (at most
`SCHEDULER_MAX_SLEEP_SECONDS`) and is woken when a schedule changes, so the database can pause
between scans. An open admin page refreshes every 15 seconds, which keeps it awake while open.

## Lineage (Unity Catalog)

Needs `DATABRICKS_WAREHOUSE_ID` (a SQL warehouse), permission to run SQL, and `SELECT` on
`system.access`. Without these, scans still succeed and the scan notes say lineage was skipped.

## Live connector API

Same 5 endpoints for every source: `/sources/{source}/test`, `/containers`, `/schemas`, `/assets`,
`/columns`. They need a signed-in admin or data engineer (in dev: an `X-Dev-User` header). Status codes: `404` not found, `422` unreadable file, `502` platform error,
`503` not configured.

## Code map

| Path | Role |
|---|---|
| `main.py` | Entry point (`uvicorn main:app`); builds the app from `app/main.py` |
| `app/core/` | Shared: settings, database, connectors, roles (`auth.py`), module system, errors, events |
| `app/onboarding/` | Sources, schedules, `scanner`, `scheduler`, `diff`, review |
| `app/catalog/` | Catalog reads and data products |
| `app/admin/` | People and roles |
| `app/dq/` | Placeholder |
| `app/core/secrets.py` | Reads secrets from Azure Key Vault (`KEY_VAULT_URL`) |
| `test/` | Unit, role and API tests |
