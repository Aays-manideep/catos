"""
SQL Server connector: SQL Server, Azure SQL Database and Azure SQL Managed Instance (same engine).

Mapping to our common shape:
    database        -> Container
    schema          -> Schema
    table / view    -> Asset     (id = "database.schema.table")
    column          -> Column
    view -> table it reads, foreign key -> table it points to  -> LineageEdge

Library: pyodbc + "ODBC Driver 18 for SQL Server" (already needed for CatOS's own Azure SQL store)
Auth:    Microsoft Entra, no passwords (project rule). Laptop: your `az login`. Azure: the App Service's
         managed identity. That identity needs a user in each database it reads:
             CREATE USER [aays-meta-api] FROM EXTERNAL PROVIDER;
             ALTER ROLE db_datareader ADD MEMBER [aays-meta-api];   -- or just GRANT VIEW DEFINITION
Settings: SQLSERVER_SERVER (e.g. myserver.database.windows.net), optional SQLSERVER_DATABASES (comma list
         of databases to offer). If SQLSERVER_SERVER is empty, CatOS's own AZURE_SQL_SERVER is used, so
         CatOS can describe its own database out of the box.

Where metadata comes from (catalog views, metadata only, never table rows):
    sys.databases                  databases on the server
    sys.schemas / sys.objects      schemas, tables (U) and views (V)
    sys.columns / sys.types        columns and their types
    sys.extended_properties        descriptions ('MS_Description', what SSMS shows as Description)
    sys.sql_expression_dependencies  which tables each view reads  -> lineage
    sys.foreign_keys               which table each table points to -> lineage ("references")

Azure SQL can't query across databases, so we open one connection per database.
Values go in as ? parameters; a database name goes in the connection string, so it is checked first.
"""

import struct
import time
from contextlib import contextmanager
from typing import Any, Callable, Optional

from app.core.connectors.base import (
    DEFAULT_PAGE_SIZE, BaseConnector, ConnectorError, NotConfiguredError, NotFoundError,
)
from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, LineageEdge, Schema

_SQL_TOKEN_ATTR = 1256          # SQL_COPT_SS_ACCESS_TOKEN: hand a Microsoft Entra token to the ODBC driver
_SYSTEM_DATABASES = {"master", "tempdb", "model", "msdb"}
_HIDDEN_SCHEMAS = {"sys", "INFORMATION_SCHEMA", "guest"}
_DESC = ("CAST(ep.value AS NVARCHAR(4000))")
_SIZED = {"varchar", "char", "varbinary", "binary"}
_UNICODE = {"nvarchar", "nchar"}
_SCALED = {"decimal", "numeric"}
_TIMED = {"datetime2", "datetimeoffset", "time"}


def format_type(type_name: str, max_length: int, precision: int, scale: int) -> str:
    """sys.columns -> how SSMS writes it: nvarchar(255), nvarchar(max), decimal(18,2), datetime2(7)."""
    t = type_name.lower()
    if t in _SIZED or t in _UNICODE:
        if max_length == -1:
            return f"{t}(max)"
        return f"{t}({max_length // 2 if t in _UNICODE else max_length})"
    if t in _SCALED:
        return f"{t}({precision},{scale})"
    if t in _TIMED:
        return f"{t}({scale})"
    return t


def _check_database_name(name: str) -> str:
    """A database name goes into the connection string, where ; { } would change its meaning."""
    if not name or any(ch in name for ch in ";{}=") or len(name) > 128:
        raise NotFoundError(f"'{name}' is not a valid database name")
    return name


def _split(asset_id: str) -> tuple[str, str, str]:
    parts = asset_id.split(".")
    if len(parts) != 3:
        raise NotFoundError(f"SQL Server asset id must be 'database.schema.table', got '{asset_id}'")
    return parts[0], parts[1], parts[2]


def _bracket(name: str) -> str:
    """dbo, Sales Order -> [dbo], [Sales Order] (and ] doubled), for OBJECT_ID('[schema].[table]')."""
    return "[" + name.replace("]", "]]") + "]"


class SqlServerConnector(BaseConnector):
    source_name = "sqlserver"

    def __init__(self, connect: Callable[[str], Any], default_database: str = "master",
                 databases: Optional[list[str]] = None, server: str = "", batch_size: int = DEFAULT_PAGE_SIZE):
        # `connect(database)` returns a new DB-API connection to that database.
        # Tests pass a fake one; from_settings() passes pyodbc with a Microsoft Entra token.
        self._connect = connect
        self.default_database = default_database
        self.databases = databases or []
        self.server = server
        self.batch_size = batch_size

    @classmethod
    def from_settings(cls, settings, credential=None) -> "SqlServerConnector":
        server = getattr(settings, "sqlserver_server", None) or getattr(settings, "azure_sql_server", None)
        if not server:
            raise NotConfiguredError("SQL Server is not configured: set SQLSERVER_SERVER in .env "
                                     "(e.g. myserver.database.windows.net)")
        server = server if "." in server or "\\" in server else f"{server}.database.windows.net"
        driver = getattr(settings, "sqlserver_driver", None) or getattr(settings, "azure_sql_driver", None) \
            or "ODBC Driver 18 for SQL Server"
        databases = [d.strip() for d in (getattr(settings, "sqlserver_databases", None) or "").split(",") if d.strip()]
        if not databases and not getattr(settings, "sqlserver_server", None) and getattr(settings, "azure_sql_database", None):
            databases = [settings.azure_sql_database]     # falling back to CatOS's own server: offer its database
        default_db = databases[0] if databases else "master"
        token = _EntraToken(credential)

        def connect(database: str):
            database = _check_database_name(database)
            import pyodbc   # imported here so the app runs without the driver
            conn_str = (f"Driver={{{driver}}};Server=tcp:{server},1433;Database={database};"
                        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;")
            return pyodbc.connect(conn_str, attrs_before={_SQL_TOKEN_ATTR: token.struct()})

        return cls(connect, default_database=default_db, databases=databases, server=server,
                   batch_size=settings.page_size)

    # ---- the 5 contract methods ----

    def test_connection(self) -> ConnectionStatus:
        row = self._query(self.default_database, "SELECT SUSER_SNAME() AS who, DB_NAME() AS db",
                          action=f"connect to SQL Server {self.server}")[0]
        return ConnectionStatus(source=self.source_name, ok=True, message=f"Connected to {row['db']} as {row['who']}")

    def list_containers(self) -> list[Container]:
        if self.databases:
            names = self.databases
        else:
            rows = self._query(self.default_database, "SELECT name FROM sys.databases WHERE state = 0 ORDER BY name",
                               action="list databases")
            names = [r["name"] for r in rows if r["name"] not in _SYSTEM_DATABASES]
        return [Container(name=n, source=self.source_name) for n in names]

    def list_schemas(self, container: str) -> list[Schema]:
        sql = (f"SELECT s.name, {_DESC} AS description FROM sys.schemas s "
               "LEFT JOIN sys.extended_properties ep ON ep.class = 3 AND ep.major_id = s.schema_id "
               "AND ep.name = 'MS_Description' "
               "WHERE s.schema_id < 16384 ORDER BY s.name")      # 16384+ are the db_owner, db_datareader... role schemas
        rows = self._query(container, sql, action=f"list schemas in '{container}'")
        return [Schema(name=r["name"], container=container, description=r["description"])
                for r in rows if r["name"] not in _HIDDEN_SCHEMAS]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        sql = (f"SELECT o.name, o.type, {_DESC} AS description FROM sys.objects o "
               "JOIN sys.schemas s ON s.schema_id = o.schema_id "
               "LEFT JOIN sys.extended_properties ep ON ep.class = 1 AND ep.major_id = o.object_id AND ep.minor_id = 0 "
               "AND ep.name = 'MS_Description' "
               "WHERE s.name = ? AND o.type IN ('U', 'V') AND o.is_ms_shipped = 0 ORDER BY o.name")
        rows = self._query(container, sql, (schema,), action=f"list tables in '{container}.{schema}'")
        if not rows and not self._query(container, "SELECT 1 AS ok FROM sys.schemas WHERE name = ?", (schema,),
                                        action=f"check schema '{container}.{schema}'"):
            raise NotFoundError(f"Schema '{container}.{schema}' not found (or no access)")
        return [
            Asset(id=f"{container}.{schema}.{r['name']}", name=r["name"],
                  asset_type=AssetType.VIEW if (r["type"] or "").strip() == "V" else AssetType.TABLE,
                  container=container, schema_name=schema, format="sqlserver", description=r["description"])
            for r in rows
        ]

    def get_columns(self, asset_id: str) -> list[Column]:
        database, schema, table = _split(asset_id)
        sql = (f"SELECT c.name, t.name AS type_name, c.max_length, c.precision, c.scale, c.is_nullable, c.column_id, "
               f"{_DESC} AS description FROM sys.columns c "
               "JOIN sys.types t ON t.user_type_id = c.user_type_id "
               "LEFT JOIN sys.extended_properties ep ON ep.class = 1 AND ep.major_id = c.object_id "
               "AND ep.minor_id = c.column_id AND ep.name = 'MS_Description' "
               "WHERE c.object_id = OBJECT_ID(?) ORDER BY c.column_id")
        rows = self._query(database, sql, (f"{_bracket(schema)}.{_bracket(table)}",),
                           action=f"read columns of '{asset_id}'")
        if not rows:
            raise NotFoundError(f"Table '{asset_id}' not found (or no access)")
        return [
            Column(name=r["name"], data_type=format_type(r["type_name"], r["max_length"], r["precision"], r["scale"]),
                   nullable=bool(r["is_nullable"]), position=int(r["column_id"]) - 1, description=r["description"])
            for r in rows
        ]

    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """Views and the tables they read, plus foreign keys, touching this schema (either end)."""
        views = (
            "SELECT DISTINCT rs.name AS src_schema, ro.name AS src_name, ro.type AS src_type, "
            "vs.name AS tgt_schema, v.name AS tgt_name, v.type AS tgt_type "
            "FROM sys.sql_expression_dependencies d "
            "JOIN sys.objects v ON v.object_id = d.referencing_id AND v.type = 'V' "
            "JOIN sys.schemas vs ON vs.schema_id = v.schema_id "
            "JOIN sys.objects ro ON ro.object_id = d.referenced_id AND ro.type IN ('U', 'V') "
            "JOIN sys.schemas rs ON rs.schema_id = ro.schema_id "
            "WHERE vs.name = ? OR rs.name = ?")
        keys = (
            "SELECT DISTINCT rs.name AS src_schema, rt.name AS src_name, 'U' AS src_type, "
            "ps.name AS tgt_schema, pt.name AS tgt_name, 'U' AS tgt_type "
            "FROM sys.foreign_keys fk "
            "JOIN sys.tables pt ON pt.object_id = fk.parent_object_id JOIN sys.schemas ps ON ps.schema_id = pt.schema_id "
            "JOIN sys.tables rt ON rt.object_id = fk.referenced_object_id JOIN sys.schemas rs ON rs.schema_id = rt.schema_id "
            "WHERE (ps.name = ? OR rs.name = ?) AND fk.parent_object_id <> fk.referenced_object_id")
        kind = {"U": "TABLE", "V": "VIEW"}
        edges: dict[tuple[str, str], LineageEdge] = {}
        for sql, what in ((views, "views"), (keys, "foreign keys")):
            for r in self._query(container, sql, (schema, schema), action=f"read {what} in '{container}.{schema}'"):
                src, tgt = f"{container}.{r['src_schema']}.{r['src_name']}", f"{container}.{r['tgt_schema']}.{r['tgt_name']}"
                edges.setdefault((src, tgt), LineageEdge(source=src, target=tgt,
                                                         source_type=kind.get((r["src_type"] or "").strip()),
                                                         target_type=kind.get((r["tgt_type"] or "").strip())))
        return list(edges.values())

    # ---- helpers ----

    def _query(self, database: str, sql: str, params: tuple = (), *, action: str) -> list[dict]:
        """Run one query in one database; rows as dicts, read in batches."""
        with self._errors(action):
            conn = self._connect(database)
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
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
        except (NotFoundError, ConnectorError):
            raise
        except Exception as exc:     # pyodbc.Error and friends: keep the driver's own message
            text = str(exc)
            if "18456" in text or "Login failed" in text:
                raise ConnectorError(f"Could not {action}: login failed. The signed-in identity needs a user in this "
                                     "database (CREATE USER [...] FROM EXTERNAL PROVIDER).") from exc
            if "4060" in text or "Cannot open database" in text:
                raise NotFoundError(f"Could not {action}: database not found, or this identity has no user in it") from exc
            raise ConnectorError(f"Could not {action}: {text}") from exc


class _EntraToken:
    """A Microsoft Entra access token for SQL, packed the way the ODBC driver wants, reused until near expiry."""

    def __init__(self, credential=None):
        self._credential = credential
        self._cached: Optional[tuple[bytes, float]] = None

    def struct(self) -> bytes:
        if self._credential is None:
            from azure.identity import DefaultAzureCredential   # az login on a laptop, managed identity on Azure
            self._credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        if self._cached is None or time.time() > self._cached[1] - 300:
            access = self._credential.get_token("https://database.windows.net/.default")
            raw = access.token.encode("utf-16-le")
            self._cached = (struct.pack(f"<I{len(raw)}s", len(raw), raw), float(access.expires_on))
        return self._cached[0]
