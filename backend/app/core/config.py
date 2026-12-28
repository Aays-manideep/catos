"""
Settings read from the .env file (or real environment variables).

pydantic-settings matches variable names automatically:
  DATABRICKS_HOST in .env  ->  settings.databricks_host

Everything is Optional, so the app starts even when a source isn't
configured yet. Each connector checks for the values it needs and
returns a clear "not configured" error otherwise.
"""

from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "metadata-connectors"
    page_size: int = 500  # batch size for listing calls to every source
    enable_fake_source: bool = True  # set ENABLE_FAKE_SOURCE=false in Azure to hide sample data
    demo_data: bool = False          # DEMO_DATA=true (local only): the sample source also serves the Loomstead demo catalog
    web_dir: Optional[str] = None    # built React app to serve from this API (default: backend/web if it exists)

    # Scanning module
    database_backend: str = "sqlite"                  # sqlite (local file) or azure_sql
    database_path: str = "data/metadata_catalog.db"   # used when database_backend = sqlite
    azure_sql_server: Optional[str] = None            # e.g. aays-metadata-sql.database.windows.net
    azure_sql_database: Optional[str] = None          # e.g. metadata-catalog
    azure_sql_driver: str = "ODBC Driver 18 for SQL Server"
    # Modules to run (admin is always on). dq = data quality with Databricks DQX.
    modules: str = "onboarding,catalog,admin,dq"

    # Secrets: read from Azure Key Vault at start-up (laptop: your az login; Azure: the app's Managed Identity).
    # Nothing secret goes in .env. See app/core/secrets.py for the secret names.
    key_vault_url: Optional[str] = None             # e.g. https://aays-metadata-kv.vault.azure.net/

    # Sign-in: "dev" = the page's "Switch person" menu (laptop only),
    #          "swa" = Azure Static Web Apps sign-in (the React app forwards /api to this backend),
    #          "easyauth" = App Service sign-in directly in front of this backend
    auth_mode: str = "dev"
    admin_emails: str = ""                          # comma-separated; these people are always admins
    dev_default_user: Optional[str] = None          # who you are in dev mode if the page doesn't say

    scheduler_enabled: bool = True                    # background thread that runs scans on their cadence
    scheduler_interval_seconds: int = 30              # the scheduler never checks more often than this
    scheduler_max_sleep_seconds: int = 21600          # ...and never sleeps longer than this (6 hours)
    max_schemas_per_product: int = 0                  # most whole schemas in one data product (0 = no limit)

    # SQL Server / Azure SQL (as a SOURCE to catalog; sign-in is Microsoft Entra, no passwords).
    # Empty -> CatOS's own AZURE_SQL_SERVER and AZURE_SQL_DATABASE are offered, so it can describe itself.
    sqlserver_server: Optional[str] = None            # e.g. sales-sql.database.windows.net
    sqlserver_databases: Optional[str] = None         # optional comma list; empty = every database you can see
    sqlserver_driver: Optional[str] = None            # default: the same ODBC driver as AZURE_SQL_DRIVER

    # PostgreSQL / Azure Database for PostgreSQL (a source). Default sign-in: Microsoft Entra token as password.
    postgres_host: Optional[str] = None               # e.g. sales-pg.postgres.database.azure.com
    postgres_port: int = 5432
    postgres_user: Optional[str] = None               # the Postgres role of the signed-in identity
    postgres_databases: Optional[str] = None          # optional comma list; empty = every database you can see
    postgres_auth: str = "entra"                      # entra | password (password from Key Vault "postgres-password")
    postgres_password: Optional[str] = None           # filled from Key Vault only

    # Unity Catalog (Databricks)
    databricks_host: Optional[str] = None
    databricks_token: Optional[str] = None          # personal access token (if allowed)
    databricks_client_id: Optional[str] = None      # service principal (OAuth)
    databricks_client_secret: Optional[str] = None
    databricks_tenant_id: Optional[str] = None      # set = the secret was made in Azure (Entra), not in Databricks
    databricks_auth_type: Optional[str] = None      # e.g. azure-cli (az login) or azure-msi
    databricks_warehouse_id: Optional[str] = None   # SQL warehouse for lineage (system.access.table_lineage)

    # Power BI: the workspaces CatOS's identity is a member of (your az login / the app's managed identity)
    powerbi_mode: str = "user"                      # user = normal REST API, no admin needed (admin: later)
    powerbi_workspaces: Optional[str] = None        # comma list of workspace names to offer; empty = all

    # Data quality (DQX). CatOS starts the notebook backend/dqx/catos_dqx.py as a one-time Databricks job run.
    dqx_notebook_path: Optional[str] = None         # where that notebook sits in the workspace, e.g. /Workspace/Users/you@aays.com/catos_dqx
    dqx_cluster_id: Optional[str] = None            # empty = serverless jobs compute; else an existing cluster's id
    dqx_sample_fraction: float = 0.3                # share of rows the profiler looks at when suggesting checks
    sla_utc_offset_minutes: int = 330               # SLA "ready by" times are in this time zone (India = UTC+5:30)
    dqx_timeout_seconds: int = 3600                 # a run still going after this is stopped by Databricks

    # Snowflake
    snowflake_account: Optional[str] = None
    snowflake_user: Optional[str] = None
    snowflake_role: Optional[str] = None
    snowflake_warehouse: Optional[str] = None
    snowflake_private_key: Optional[str] = None       # key TEXT, from Key Vault secret "snowflake-private-key"
    snowflake_private_key_path: Optional[str] = None  # key FILE (local development)
    snowflake_private_key_password: Optional[str] = None
    snowflake_authenticator: Optional[str] = None   # e.g. externalbrowser (SSO)
    snowflake_password: Optional[str] = None        # trial accounts only

    # Azure Storage (ADLS Gen2 or Blob Storage v2)
    azure_storage_connection_string: Optional[str] = None
    azure_storage_account: Optional[str] = None     # used with DefaultAzureCredential (az login)


settings = Settings()
