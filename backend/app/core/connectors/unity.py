"""
Unity Catalog (Databricks) connector.

Mapping to our common shape:
    UC catalog  -> Container
    UC schema   -> Schema
    UC table    -> Asset      (id = "catalog.schema.table", UC's own full name)
    UC column   -> Column

Library: databricks-sdk  (pip install databricks-sdk)
Auth:    workspace URL + one of: personal access token, service principal (OAuth client id/secret),
         or an auth type like "azure-cli" (your `az login`, for when tokens are disabled)

Batching: every list call passes max_results=page_size. The SDK then fetches
results page by page (using next_page_token) as we iterate, instead of one
huge response. Databricks is making pagination mandatory for these APIs.
"""

from contextlib import contextmanager
from typing import Any
from urllib.parse import quote

from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, LineageEdge, Schema
from app.core.connectors.base import (
    DEFAULT_PAGE_SIZE, BaseConnector, ConnectorError, NotConfiguredError, NotFoundError,
    UnsupportedAssetError,
)

# Import the SDK's error types if installed. If not (e.g. in unit tests),
# use stand-ins with the same names so this module still loads.
try:
    from databricks.sdk.errors import DatabricksError, NotFound, PermissionDenied
except ImportError:  # pragma: no cover - only when the SDK isn't installed
    class DatabricksError(Exception):
        pass

    class NotFound(DatabricksError):
        pass

    class PermissionDenied(DatabricksError):
        pass


_VIEW_TYPES = {"VIEW", "MATERIALIZED_VIEW", "METRIC_VIEW"}


def signed_in_as(settings) -> str:
    """Who CatOS signs in to Databricks as, in words (never the secret itself)."""
    if getattr(settings, "databricks_token", None):
        return "a personal access token"
    client_id = getattr(settings, "databricks_client_id", None)
    if client_id and getattr(settings, "databricks_client_secret", None):
        return f"service principal {client_id}"
    return {"azure-cli": "your az login", "azure-msi": "the app's managed identity"}.get(
        getattr(settings, "databricks_auth_type", None) or "", "the configured identity")


def databricks_reason(exc: Exception, who: str = "CatOS's identity") -> str:
    """
    A short, useful reason from a Databricks SDK error. Some SDK errors carry a long "unable to parse
    response ... Request log" text; the server's own words are the last "< " line of that log.
    """
    text = str(exc).strip()
    if "Request log" in text:
        said = [line[2:].strip() for line in text.splitlines() if line.startswith("< ") and line[2:3] != "{"]
        said = [line for line in said if not line[:3].isdigit()]            # drop "403 Forbidden"
        text = said[-1].strip("`") if said else text.splitlines()[0]
    first = text.splitlines()[0] if text else type(exc).__name__
    if "user not authorized" in first.lower():
        return (f"Databricks doesn't recognise {who} (\"User not authorized\"). A workspace admin needs to add it: "
                "Settings > Identity and access > Service principals > Add.")
    if isinstance(exc, PermissionDenied):
        return (f"{who} isn't allowed to do this ({first}). It needs the matching grant, e.g. USE CATALOG, "
                "USE SCHEMA and SELECT, Can Use on the SQL warehouse, or Can Run on the DQX notebook.")
    return first[:400]


def _enum_value(value: Any) -> str | None:
    """SDK fields like table_type are Enums; turn them into plain strings."""
    if value is None:
        return None
    return getattr(value, "value", str(value))



def sql_params(**values: str) -> list:
    """Named parameter markers (:name) for the SQL Statement Execution API. A name with a quote or a backslash in
    it can't break the query this way, which escaping by hand can't promise (Databricks SQL treats \\ as an escape)."""
    try:
        from databricks.sdk.service.sql import StatementParameterListItem
    except ImportError:            # tests run without the SDK
        return [{"name": k, "value": str(v)} for k, v in values.items()]
    return [StatementParameterListItem(name=k, value=str(v)) for k, v in values.items()]

class UnityCatalogConnector(BaseConnector):
    source_name = "unity"

    def __init__(self, client: Any, page_size: int = DEFAULT_PAGE_SIZE, warehouse_id: str | None = None,
                 who: str = "CatOS's identity"):
        # `client` is a databricks.sdk.WorkspaceClient. We receive it instead of
        # creating it here, so tests can pass a fake one ("dependency injection").
        self.client = client
        self.page_size = page_size
        self.warehouse_id = warehouse_id  # only needed for lineage (a SQL query on system tables)
        self.who = who                    # who we sign in as, for error messages

    @classmethod
    def from_settings(cls, settings) -> "UnityCatalogConnector":
        kwargs = cls.client_kwargs(settings)
        from databricks.sdk import WorkspaceClient  # imported here so the app runs without it

        return cls(WorkspaceClient(**kwargs), page_size=settings.page_size,
                   warehouse_id=getattr(settings, "databricks_warehouse_id", None), who=signed_in_as(settings))

    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """
        Table lineage, two ways:
          1. With DATABRICKS_WAREHOUSE_ID: one SQL query on system.access.table_lineage
             (Databricks' recommended way; needs SELECT on system.access).
          2. Without a warehouse: the Data Lineage REST API, one call per table
             (needs only BROWSE/SELECT on the tables; slower, and Databricks treats
             it as the fallback for regions without lineage system tables).
        """
        if not self.warehouse_id:
            return self._lineage_via_rest(container, schema)
        sql = (                                    # names go in as parameters, never pasted into the SQL

            "SELECT source_table_full_name, target_table_full_name, source_type, target_type, "
            "CAST(MAX(event_time) AS STRING) AS last_seen "
            "FROM system.access.table_lineage "
            "WHERE source_table_full_name IS NOT NULL AND target_table_full_name IS NOT NULL "
            "AND ((source_table_catalog = :catalog AND source_table_schema = :schema) "
            "OR (target_table_catalog = :catalog AND target_table_schema = :schema)) "
            "GROUP BY source_table_full_name, target_table_full_name, source_type, target_type"
        )
        with self._errors("read lineage from system.access.table_lineage"):
            response = self.client.statement_execution.execute_statement(
                statement=sql, warehouse_id=self.warehouse_id, wait_timeout="50s",
                parameters=sql_params(catalog=container, schema=schema),
            )
        state = _enum_value(getattr(response.status, "state", None))
        if state != "SUCCEEDED":
            error = getattr(getattr(response.status, "error", None), "message", None)
            raise ConnectorError(f"Lineage query did not finish ({state}): {error or 'no details'}")
        rows = (response.result.data_array or []) if response.result else []
        return [LineageEdge(source=r[0], target=r[1], source_type=r[2], target_type=r[3], last_seen=r[4])
                for r in rows]

    def get_table_activity(self, full_name: str, days: int = 90) -> dict:
        """
        What writes this table (its transformation) and what reads it (its usage), from
        system.access.table_lineage over the last `days` days: one row per notebook / job / pipeline / query
        and person, with how many times and when last. Needs DATABRICKS_WAREHOUSE_ID and SELECT on system.access.
        """
        if not self.warehouse_id:
            raise ConnectorError("Reading transformation and usage needs a SQL warehouse (DATABRICKS_WAREHOUSE_ID).")
        days = max(1, min(int(days), 365))

        def query(this: str, other: str) -> list[dict]:
            sql = (
                f"SELECT entity_type, entity_id, created_by, {other} AS other_table, COUNT(*) AS events, "
                "CAST(MAX(event_time) AS STRING) AS last_seen "
                "FROM system.access.table_lineage "
                f"WHERE {this} = :table AND event_date >= date_sub(current_date(), {days}) "
                f"GROUP BY entity_type, entity_id, created_by, {other} ORDER BY last_seen DESC LIMIT 200"
            )
            with self._errors("read transformation and usage from system.access.table_lineage"):
                response = self.client.statement_execution.execute_statement(
                    statement=sql, warehouse_id=self.warehouse_id, wait_timeout="50s",
                    parameters=sql_params(table=full_name))
            state = _enum_value(getattr(response.status, "state", None))
            if state != "SUCCEEDED":
                error = getattr(getattr(response.status, "error", None), "message", None)
                raise ConnectorError(f"The query did not finish ({state}): {error or 'no details'}")
            rows = (response.result.data_array or []) if response.result else []
            return [{"entity_type": r[0], "entity_id": r[1], "created_by": r[2], "other_table": r[3],
                     "events": int(r[4] or 0), "last_seen": r[5]} for r in rows]

        return {"writes": query("target_table_full_name", "source_table_full_name"),
                "reads": query("source_table_full_name", "target_table_full_name"), "days": days}

    def get_column_lineage(self, full_name: str, columns: list[str], days: int = 90) -> dict:
        """
        Column to column links into and out of one table: {edges: [{source_table, source_column, target_table,
        target_column, last_seen}], days}. Two ways, like get_lineage:
          1. With DATABRICKS_WAREHOUSE_ID: one query on system.access.column_lineage (needs SELECT on system.access).
          2. Without a warehouse: the lineage REST API, one call per column (slower; needs only access to the tables).
        """
        if not self.warehouse_id:
            return self._column_lineage_via_rest(full_name, columns)
        days, limit = max(1, min(int(days), 365)), 2001
        sql = (
            "SELECT source_table_full_name, source_column_name, target_table_full_name, target_column_name, "
            "CAST(MAX(event_time) AS STRING) AS last_seen "
            "FROM system.access.column_lineage "
            f"WHERE event_date >= date_sub(current_date(), {days}) "
            "AND source_table_full_name IS NOT NULL AND source_column_name IS NOT NULL "
            "AND target_table_full_name IS NOT NULL AND target_column_name IS NOT NULL "
            "AND (source_table_full_name = :table OR target_table_full_name = :table) "
            "GROUP BY source_table_full_name, source_column_name, target_table_full_name, target_column_name "
            f"ORDER BY last_seen DESC LIMIT {limit}"
        )
        with self._errors("read column lineage from system.access.column_lineage"):
            response = self.client.statement_execution.execute_statement(
                statement=sql, warehouse_id=self.warehouse_id, wait_timeout="50s", parameters=sql_params(table=full_name))
        state = _enum_value(getattr(response.status, "state", None))
        if state != "SUCCEEDED":
            error = getattr(getattr(response.status, "error", None), "message", None)
            raise ConnectorError(f"The column lineage query did not finish ({state}): {error or 'no details'}")
        rows = (response.result.data_array or []) if response.result else []
        return {"edges": [{"source_table": r[0], "source_column": r[1], "target_table": r[2], "target_column": r[3],
                           "last_seen": r[4]} for r in rows], "days": days}

    def _column_lineage_via_rest(self, full_name: str, columns: list[str]) -> dict:
        """GET /api/2.0/lineage-tracking/column-lineage for each column (at most 200)."""
        edges: dict[tuple, dict] = {}
        for column in columns[:200]:
            with self._errors(f"read column lineage for '{full_name}.{column}' (REST API)"):
                data = self.client.api_client.do("GET", "/api/2.0/lineage-tracking/column-lineage",
                                                 body={"table_name": full_name, "column_name": column}) or {}
            for direction in ("upstream_cols", "downstream_cols"):
                for item in data.get(direction) or []:
                    other = ".".join(p for p in (item.get("catalog_name"), item.get("schema_name"), item.get("table_name")) if p)
                    if other.count(".") != 2 or not item.get("name"):
                        continue        # a file path, or a table we may not see
                    here, there = (full_name, column), (other, item["name"])
                    src, tgt = (there, here) if direction == "upstream_cols" else (here, there)
                    edges[(*src, *tgt)] = {"source_table": src[0], "source_column": src[1], "target_table": tgt[0],
                                           "target_column": tgt[1], "last_seen": item.get("lineage_timestamp")}
        return {"edges": list(edges.values()), "days": None, "truncated": len(columns) > 200}

    def get_tags(self, asset_id: str) -> dict[str, str]:
        """
        A table's Unity Catalog tags, from the Entity Tag Assignments API (no SQL warehouse needed).
        Needs only access to the table. Pages can be empty and still have a next_page_token, so we
        keep reading until the token is gone.
        """
        path = f"/api/2.1/unity-catalog/entity-tag-assignments/tables/{quote(asset_id, safe='.')}/tags"
        tags: dict[str, str] = {}
        token = None
        with self._errors(f"read tags for '{asset_id}'"):
            for _ in range(50):     # safety stop: no table has 50 pages of tags
                data = self.client.api_client.do("GET", path, query={"page_token": token} if token else None) or {}
                for a in data.get("tag_assignments") or []:
                    tags[a["tag_key"]] = a.get("tag_value") or ""
                token = data.get("next_page_token")
                if not token:
                    break
        return tags

    def _lineage_via_rest(self, container: str, schema: str) -> list[LineageEdge]:
        """
        GET /api/2.0/lineage-tracking/table-lineage for every table in the schema.
        Returns upstream and downstream tables; we turn both into edges and
        drop duplicates (A->B shows up from A's side and from B's side).
        """
        tables = self.list_assets(container, schema)
        edges: dict[tuple[str, str], LineageEdge] = {}
        for asset in tables:
            with self._errors(f"read lineage for '{asset.id}' (REST API)"):
                data = self.client.api_client.do(
                    "GET", "/api/2.0/lineage-tracking/table-lineage",
                    body={"table_name": asset.id, "include_entity_lineage": False},
                ) or {}
            for direction in ("upstreams", "downstreams"):
                for item in data.get(direction) or []:
                    info = item.get("tableInfo") or {}
                    other = ".".join(p for p in (info.get("catalog_name"), info.get("schema_name"),
                                                 info.get("name")) if p)
                    if other.count(".") != 2:
                        continue  # notebooks/jobs/files without a table name
                    src, tgt = (other, asset.id) if direction == "upstreams" else (asset.id, other)
                    edge = edges.get((src, tgt))
                    seen = info.get("lineage_timestamp")
                    if edge is None:
                        kind = info.get("table_type")
                        edges[(src, tgt)] = LineageEdge(
                            source=src, target=tgt,
                            source_type=kind if direction == "upstreams" else None,
                            target_type=kind if direction == "downstreams" else None,
                            last_seen=seen,
                        )
                    elif seen and (edge.last_seen or "") < seen:
                        edge.last_seen = seen
        return list(edges.values())

    @staticmethod
    def client_kwargs(settings) -> dict[str, Any]:
        """
        Pick ONE way to log in, in this order:
          1. Personal access token        (DATABRICKS_TOKEN)       - when tokens are allowed
          2. Service principal            (DATABRICKS_CLIENT_ID +  - production / apps
                                           DATABRICKS_CLIENT_SECRET, usually from Key Vault)
             - with DATABRICKS_TENANT_ID: the secret was made in Azure (App registration >
               Certificates & secrets), so Databricks gets it as an Azure (Entra) sign-in
             - without it: a secret made in Databricks (OAuth M2M)
          3. Named auth type              (DATABRICKS_AUTH_TYPE)   - e.g. "azure-cli" = your `az login`
                                                                     (local dev when tokens are disabled),
                                                                     "azure-msi" = App Service managed identity
        """
        if not settings.databricks_host:
            raise NotConfiguredError("Unity Catalog is not configured: set DATABRICKS_HOST")

        kwargs: dict[str, Any] = {"host": settings.databricks_host}
        if settings.databricks_token:
            kwargs["token"] = settings.databricks_token
        elif settings.databricks_client_id and settings.databricks_client_secret:
            # auth_type is set on purpose: an App Service setting such as DATABRICKS_AUTH_TYPE=azure-msi is
            # also read by the Databricks SDK and would otherwise win over the service principal.
            if getattr(settings, "databricks_tenant_id", None):
                kwargs.update(auth_type="azure-client-secret",
                              azure_client_id=settings.databricks_client_id,
                              azure_client_secret=settings.databricks_client_secret,
                              azure_tenant_id=settings.databricks_tenant_id)
            else:
                kwargs.update(auth_type="oauth-m2m",
                              client_id=settings.databricks_client_id,
                              client_secret=settings.databricks_client_secret)
        elif settings.databricks_auth_type:
            kwargs["auth_type"] = settings.databricks_auth_type
        elif getattr(settings, "key_vault_url", None):
            # On Azure the service principal comes from Key Vault; empty here = the app couldn't read it.
            raise NotConfiguredError(
                "CatOS can't sign in to Databricks on this server yet: it couldn't read the Databricks service "
                "principal from Key Vault. An Azure admin needs to give this app's managed identity the "
                "'Key Vault Secrets User' role on the vault, then restart the app."
            )
        else:
            raise NotConfiguredError(
                "Unity Catalog auth is not configured: set DATABRICKS_TOKEN, or "
                "DATABRICKS_CLIENT_ID + DATABRICKS_CLIENT_SECRET, or DATABRICKS_AUTH_TYPE (e.g. azure-cli)"
            )
        return kwargs

    # ---- the 5 contract methods ----

    def test_connection(self) -> ConnectionStatus:
        with self._errors("connect to Databricks"):
            me = self.client.current_user.me()
        return ConnectionStatus(source=self.source_name, ok=True, message=f"Connected as {me.user_name}")

    def list_containers(self) -> list[Container]:
        with self._errors("list catalogs"):
            catalogs = list(self.client.catalogs.list(max_results=self.page_size))
        return [Container(name=c.name, source=self.source_name, description=c.comment) for c in catalogs]

    def list_schemas(self, container: str) -> list[Schema]:
        with self._errors(f"list schemas in '{container}'"):
            schemas = list(self.client.schemas.list(catalog_name=container, max_results=self.page_size))
        return [
            Schema(name=s.name, container=container, description=s.comment)
            for s in schemas
            # Every catalog has an information_schema describing itself: noise for users,
            # so we hide it. EXCEPT in the 'system' catalog, where it describes ALL catalogs
            # (tables, columns, tags, constraints) and is exactly what we want to see.
            if s.name != "information_schema" or container == "system"
        ]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        with self._errors(f"list tables in '{container}.{schema}'"):
            tables = list(self.client.tables.list(
                catalog_name=container, schema_name=schema, max_results=self.page_size,
            ))
        assets = []
        for t in tables:
            table_type = _enum_value(t.table_type) or ""
            assets.append(Asset(
                id=t.full_name or f"{container}.{schema}.{t.name}",
                name=t.name,
                asset_type=AssetType.VIEW if table_type in _VIEW_TYPES else AssetType.TABLE,
                container=container,
                schema_name=schema,
                format=(_enum_value(t.data_source_format) or "").lower() or None,
                location=t.storage_location,
                description=t.comment,
            ))
        return assets

    def get_columns(self, asset_id: str) -> list[Column]:
        if asset_id.count(".") != 2:
            raise NotFoundError(f"Unity Catalog asset id must be 'catalog.schema.table', got '{asset_id}'")
        with self._errors(f"read table '{asset_id}'"):
            table = self.client.tables.get(full_name=asset_id)
        if not table.columns:
            # Found on a real workspace: tables in shared catalogs (Delta Sharing, e.g. 'samples')
            # can come back with NO column metadata. Say so clearly instead of returning [] with 200,
            # which would look like "this table has no columns".
            raise UnsupportedAssetError(
                f"Unity Catalog returned no column metadata for '{asset_id}'. This happens with some "
                "shared (Delta Sharing) tables; the columns are only known when the table is read with Spark."
            )
        return [
            Column(
                name=col.name,
                data_type=col.type_text or _enum_value(col.type_name) or "unknown",
                nullable=True if col.nullable is None else col.nullable,
                position=col.position if col.position is not None else i,
                description=col.comment,
            )
            for i, col in enumerate(table.columns or [])
        ]

    # ---- error translation ----

    @contextmanager
    def _errors(self, action: str):
        """Turn Databricks SDK errors into our own error types."""
        try:
            yield
        except NotFound as exc:
            raise NotFoundError(f"Could not {action}: not found") from exc
        except DatabricksError as exc:   # PermissionDenied included: say who and what's missing
            raise ConnectorError(f"Could not {action}: {databricks_reason(exc, getattr(self, 'who', 'CatOS'))}") from exc
