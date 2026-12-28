"""
PostgreSQL connector: PostgreSQL anywhere, including Azure Database for PostgreSQL (flexible server).

Mapping to our common shape:
    database        -> Container
    schema          -> Schema
    table / view    -> Asset     (id = "database.schema.table")
    column          -> Column
    view -> table it reads, foreign key -> table it points to  -> LineageEdge

Library: psycopg 3 (pip install "psycopg[binary]")
Auth:    Microsoft Entra by default, no passwords: the access token IS the password
         (laptop: your `az login`; Azure: the managed identity). POSTGRES_USER is that identity's
         role name in Postgres, e.g. your email, or the managed identity's name.
         For a server without Entra sign-in: POSTGRES_AUTH=password, and the password comes from
         Key Vault secret "postgres-password" (never .env).
Settings: POSTGRES_HOST, POSTGRES_USER, optional POSTGRES_PORT, POSTGRES_DATABASES, POSTGRES_AUTH.

Where metadata comes from (system catalogs, definitions only, never table rows):
    pg_database                   databases
    pg_namespace / pg_class       schemas; tables (r, p), views (v, m), foreign tables (f)
    pg_attribute + format_type    columns and their types as Postgres writes them
    obj_description / col_description   descriptions (COMMENT ON ...)
    pg_depend + pg_rewrite        which tables each view reads  -> lineage
    pg_constraint (contype f)     foreign keys                  -> lineage

A Postgres connection is to one database, so we open one per database.
Values go in as %s parameters; a database name is passed as a connection argument, not SQL text.
"""

import time
from contextlib import contextmanager
from typing import Any, Callable, Optional

from app.core.connectors.base import (
    DEFAULT_PAGE_SIZE, BaseConnector, ConnectorError, NotConfiguredError, NotFoundError,
)
from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, LineageEdge, Schema

_VIEW_KINDS = {"v", "m"}
_KIND = {"r": "TABLE", "p": "TABLE", "f": "TABLE", "v": "VIEW", "m": "VIEW"}
_HIDDEN_SCHEMAS = ("information_schema",)


def _quote(name: str) -> str:
    """sales, Order Lines -> "sales", "Order Lines" (and " doubled), for to_regclass()."""
    return '"' + name.replace('"', '""') + '"'


def _split(asset_id: str) -> tuple[str, str, str]:
    parts = asset_id.split(".")
    if len(parts) != 3:
        raise NotFoundError(f"PostgreSQL asset id must be 'database.schema.table', got '{asset_id}'")
    return parts[0], parts[1], parts[2]


class PostgresConnector(BaseConnector):
    source_name = "postgres"

    def __init__(self, connect: Callable[[str], Any], default_database: str = "postgres",
                 databases: Optional[list[str]] = None, host: str = "", batch_size: int = DEFAULT_PAGE_SIZE):
        # `connect(database)` returns a new DB-API connection to that database.
        # Tests pass a fake one; from_settings() passes psycopg.
        self._connect = connect
        self.default_database = default_database
        self.databases = databases or []
        self.host = host
        self.batch_size = batch_size

    @classmethod
    def from_settings(cls, settings, credential=None) -> "PostgresConnector":
        host, user = getattr(settings, "postgres_host", None), getattr(settings, "postgres_user", None)
        missing = [n for n, v in (("POSTGRES_HOST", host), ("POSTGRES_USER", user)) if not v]
        if missing:
            raise NotConfiguredError("PostgreSQL is not configured: set " + ", ".join(missing) + " in .env")
        port = int(getattr(settings, "postgres_port", None) or 5432)
        auth = (getattr(settings, "postgres_auth", None) or "entra").lower()
        databases = [d.strip() for d in (getattr(settings, "postgres_databases", None) or "").split(",") if d.strip()]
        if auth == "password":
            secret = getattr(settings, "postgres_password", None)
            if not secret:
                raise NotConfiguredError("POSTGRES_AUTH=password needs Key Vault secret 'postgres-password'")
            password: Callable[[], str] = lambda: secret
        elif auth == "entra":
            password = _EntraToken(credential).get
        else:
            raise NotConfiguredError("POSTGRES_AUTH must be entra or password")

        def connect(database: str):
            import psycopg   # imported here so the app runs without the driver
            return psycopg.connect(host=host, port=port, dbname=database, user=user, password=password(),
                                   sslmode="require", connect_timeout=30, application_name="catos")

        return cls(connect, default_database=databases[0] if databases else "postgres", databases=databases,
                   host=host, batch_size=settings.page_size)

    # ---- the 5 contract methods ----

    def test_connection(self) -> ConnectionStatus:
        row = self._query(self.default_database, "SELECT current_user AS who, current_database() AS db",
                          action=f"connect to PostgreSQL {self.host}")[0]
        return ConnectionStatus(source=self.source_name, ok=True, message=f"Connected to {row['db']} as {row['who']}")

    def list_containers(self) -> list[Container]:
        if self.databases:
            return [Container(name=d, source=self.source_name) for d in self.databases]
        rows = self._query(self.default_database,
                           "SELECT datname, shobj_description(oid, 'pg_database') AS description FROM pg_database "
                           "WHERE NOT datistemplate AND datallowconn ORDER BY datname", action="list databases")
        return [Container(name=r["datname"], source=self.source_name, description=r["description"])
                for r in rows if r["datname"] not in ("azure_maintenance", "azure_sys")]

    def list_schemas(self, container: str) -> list[Schema]:
        rows = self._query(container,
                           "SELECT nspname, obj_description(oid, 'pg_namespace') AS description FROM pg_namespace "
                           "WHERE nspname NOT LIKE %s ORDER BY nspname", ("pg\\_%",),   # pg_catalog, pg_toast...
                           action=f"list schemas in '{container}'")
        return [Schema(name=r["nspname"], container=container, description=r["description"])
                for r in rows if r["nspname"] not in _HIDDEN_SCHEMAS]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        rows = self._query(container,
                           "SELECT c.relname, c.relkind, obj_description(c.oid, 'pg_class') AS description FROM pg_class c "
                           "JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm', 'f') AND NOT c.relispartition "
                           "ORDER BY c.relname", (schema,), action=f"list tables in '{container}.{schema}'")
        if not rows and not self._query(container, "SELECT 1 AS ok FROM pg_namespace WHERE nspname = %s", (schema,),
                                        action=f"check schema '{container}.{schema}'"):
            raise NotFoundError(f"Schema '{container}.{schema}' not found (or no access)")
        return [
            Asset(id=f"{container}.{schema}.{r['relname']}", name=r["relname"],
                  asset_type=AssetType.VIEW if r["relkind"] in _VIEW_KINDS else AssetType.TABLE,
                  container=container, schema_name=schema, format="postgres", description=r["description"])
            for r in rows
        ]

    def get_columns(self, asset_id: str) -> list[Column]:
        database, schema, table = _split(asset_id)
        rows = self._query(database,
                           "SELECT a.attname, format_type(a.atttypid, a.atttypmod) AS data_type, NOT a.attnotnull AS nullable, "
                           "a.attnum, col_description(a.attrelid, a.attnum) AS description FROM pg_attribute a "
                           "WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
                           (f"{_quote(schema)}.{_quote(table)}",), action=f"read columns of '{asset_id}'")
        if not rows:
            raise NotFoundError(f"Table '{asset_id}' not found (or no access)")
        return [Column(name=r["attname"], data_type=r["data_type"], nullable=bool(r["nullable"]),
                       position=int(r["attnum"]) - 1, description=r["description"]) for r in rows]

    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """Views and the tables they read, plus foreign keys, touching this schema (either end)."""
        views = (
            "SELECT DISTINCT sn.nspname AS src_schema, sc.relname AS src_name, sc.relkind AS src_kind, "
            "vn.nspname AS tgt_schema, v.relname AS tgt_name, v.relkind AS tgt_kind "
            "FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid "
            "JOIN pg_class v ON v.oid = r.ev_class JOIN pg_namespace vn ON vn.oid = v.relnamespace "
            "JOIN pg_class sc ON sc.oid = d.refobjid JOIN pg_namespace sn ON sn.oid = sc.relnamespace "
            "WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass "
            "AND sc.oid <> v.oid AND v.relkind IN ('v', 'm') AND sc.relkind IN ('r', 'p', 'v', 'm', 'f') "
            "AND (vn.nspname = %s OR sn.nspname = %s)")
        keys = (
            "SELECT DISTINCT rn.nspname AS src_schema, rc.relname AS src_name, rc.relkind AS src_kind, "
            "cn.nspname AS tgt_schema, cc.relname AS tgt_name, cc.relkind AS tgt_kind "
            "FROM pg_constraint k JOIN pg_class cc ON cc.oid = k.conrelid JOIN pg_namespace cn ON cn.oid = cc.relnamespace "
            "JOIN pg_class rc ON rc.oid = k.confrelid JOIN pg_namespace rn ON rn.oid = rc.relnamespace "
            "WHERE k.contype = 'f' AND k.conrelid <> k.confrelid AND (cn.nspname = %s OR rn.nspname = %s)")
        edges: dict[tuple[str, str], LineageEdge] = {}
        for sql, what in ((views, "views"), (keys, "foreign keys")):
            for r in self._query(container, sql, (schema, schema), action=f"read {what} in '{container}.{schema}'"):
                src, tgt = f"{container}.{r['src_schema']}.{r['src_name']}", f"{container}.{r['tgt_schema']}.{r['tgt_name']}"
                edges.setdefault((src, tgt), LineageEdge(source=src, target=tgt, source_type=_KIND.get(r["src_kind"]),
                                                         target_type=_KIND.get(r["tgt_kind"])))
        return list(edges.values())

    # ---- helpers ----

    def _query(self, database: str, sql: str, params: tuple = (), *, action: str) -> list[dict]:
        with self._errors(action):
            conn = self._connect(database)
            try:
                cur = conn.cursor()
                cur.execute(sql, params or None)
                columns = [d[0] for d in cur.description]
                rows: list[dict] = []
                while True:
                    batch = cur.fetchmany(self.batch_size)
                    if not batch:
                        break
                    rows.extend(dict(zip(columns, r)) for r in batch)
                return rows
            finally:
                conn.close()

    @contextmanager
    def _errors(self, action: str):
        try:
            yield
        except (NotFoundError, ConnectorError, NotConfiguredError):
            raise
        except Exception as exc:     # psycopg errors: keep the driver's message, explain the common ones
            text = str(exc)
            if "password authentication failed" in text or "28P01" in text:
                raise ConnectorError(f"Could not {action}: sign-in failed. With Entra sign-in, POSTGRES_USER must be a "
                                     "Postgres role created for that identity (pgaadauth_create_principal).") from exc
            if "does not exist" in text and "database" in text:
                raise NotFoundError(f"Could not {action}: database not found") from exc
            if "no pg_hba.conf entry" in text or "timeout" in text.lower():
                raise ConnectorError(f"Could not {action}: the server refused the connection. Check its firewall "
                                     "allows this machine's IP address.") from exc
            raise ConnectorError(f"Could not {action}: {text}") from exc


class _EntraToken:
    """A Microsoft Entra token for Azure Database for PostgreSQL, used as the password, reused until near expiry."""

    def __init__(self, credential=None):
        self._credential = credential
        self._cached: Optional[tuple[str, float]] = None

    def get(self) -> str:
        if self._credential is None:
            from azure.identity import DefaultAzureCredential
            self._credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        if self._cached is None or time.time() > self._cached[1] - 300:
            access = self._credential.get_token("https://ossrdbms-aad.database.windows.net/.default")
            self._cached = (access.token, float(access.expires_on))
        return self._cached[0]
