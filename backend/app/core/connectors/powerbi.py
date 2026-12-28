"""
Power BI connector: workspaces, semantic models, their tables and columns, reports, and lineage.

Mapping to our common shape:
    workspace                         -> Container
    semantic model (dataset)          -> Schema
    table in the model                -> Asset (table)     id = "workspace.model.table"
    report built on the model         -> Asset (report)    id = "workspace.model.report"
    column / measure                  -> Column            (measures have data_type "measure")
    source table -> model table -> report                  -> LineageEdge
        Which source table feeds a model table comes from the table's Power Query (INFO.PARTITIONS). Power BI
        only allows that query for admins, so in user mode CatOS matches by name instead: the model's SQL
        database + the table's name, linked only when exactly one scanned table fits.

Two ways in, chosen with POWERBI_MODE:
    user   (default)  The normal Power BI REST API, as whoever CatOS signs in as: your `az login` on a
                      laptop, the App Service's managed identity on Azure. It sees the workspaces that
                      identity is a member of. No Power BI admin needed. Tables and columns come from DAX
                      INFO.VIEW functions through executeQueries, so the identity needs Build (or
                      Contributor) on each model.
    admin             Later: the tenant-wide scanner APIs (admin/workspaces/getInfo). Needs a Fabric admin
                      to allow service principals on read-only admin APIs. Not built yet.

Settings: POWERBI_WORKSPACES (optional comma list of workspace names to offer; empty = all you can see).
Auth: Microsoft Entra token for https://analysis.windows.net/powerbi/api, no passwords (project rule).
Metadata only: DAX INFO.VIEW functions return the model's structure, never its rows.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from app.core.connectors.base import BaseConnector, ConnectorError, NotConfiguredError, NotFoundError
from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, LineageEdge, Schema

API = "https://api.powerbi.com/v1.0/myorg"
WILDCARD = "*"     # "any schema" in a lineage source the scanner resolves against already-scanned tables
SCOPE = "https://analysis.windows.net/powerbi/api/.default"

# Power Query (M) steps that name the source table, e.g.
#   Source{[Schema="dbo",Item="table_metadata"]}[Data]                    (SQL Server / Azure SQL)
#   {[Name="main",Kind="Database"]}[Data]{[Name="sales",Kind="Schema"]}... (Databricks, Snowflake)
_SQL_ITEM = re.compile(r'Schema\s*=\s*"([^"]+)"\s*,\s*Item\s*=\s*"([^"]+)"')
_SQL_DB = re.compile(r'Sql\.Databases?\(\s*"([^"]+)"\s*(?:,\s*"([^"]+)")?')
_NAV = re.compile(r'\[\s*Name\s*=\s*"([^"]+)"\s*,\s*Kind\s*=\s*"(Database|Catalog|Schema|Table|View)"\s*\]', re.I)


def _cell(row: dict, name: str) -> Any:
    """executeQueries returns keys like "[Name]" (sometimes "Table[Name]")."""
    for key, value in row.items():
        if key == f"[{name}]" or key.endswith(f"[{name}]"):
            return value
    return None


def source_tables(m_expression: str, default_database: Optional[str] = None) -> list[str]:
    """Full names of the source tables an M (Power Query) expression reads, as our other connectors name them."""
    found = []
    db = _SQL_DB.search(m_expression or "")
    database = (db.group(2) if db and db.group(2) else None) or default_database
    for schema, item in _SQL_ITEM.findall(m_expression or ""):
        if database:
            found.append(f"{database}.{schema}.{item}")
    path: list[str] = []
    for name, kind in _NAV.findall(m_expression or ""):
        path.append(name)
        if kind.lower() in ("table", "view") and len(path) >= 3:
            found.append(".".join(path[-3:]))
            path = []
    return list(dict.fromkeys(found))


class PowerBIConnector(BaseConnector):
    source_name = "powerbi"

    def __init__(self, token: Callable[[], str], workspaces: Optional[list[str]] = None,
                 http: Optional[Callable[[str, str, Optional[dict]], Any]] = None):
        self._token = token                      # returns a fresh access token
        self.only = {w.strip().lower() for w in workspaces or [] if w.strip()}
        self._http = http or self._urllib
        self._groups: Optional[dict[str, dict]] = None          # workspace name -> group
        self._models: dict[str, dict[str, dict]] = {}           # workspace name -> model name -> dataset
        self._assets: dict[str, tuple[str, str, str, str]] = {}  # asset id -> (group id, dataset id, kind, name)
        self._columns: dict[str, dict[str, list[Column]]] = {}  # dataset id -> table -> columns

    @classmethod
    def from_settings(cls, settings) -> "PowerBIConnector":
        if (getattr(settings, "powerbi_mode", None) or "user") != "user":
            raise NotConfiguredError("POWERBI_MODE=admin (tenant-wide scanner APIs) isn't built yet. Use POWERBI_MODE=user.")
        try:
            from azure.identity import DefaultAzureCredential
        except ImportError as exc:
            raise NotConfiguredError("Power BI needs azure-identity (pip install -r requirements.txt)") from exc
        cred = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        workspaces = (getattr(settings, "powerbi_workspaces", None) or "").split(",")
        return cls(lambda: cred.get_token(SCOPE).token, workspaces)

    # ------------------------------------------------------------- HTTP
    def _urllib(self, method: str, url: str, body: Optional[dict]) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self._token()}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode()
                return json.loads(text) if text else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            if exc.code == 404:
                raise NotFoundError(f"Power BI: not found ({url.split('/myorg')[-1]})") from exc
            raise ConnectorError(f"Power BI said {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise ConnectorError(f"Couldn't reach Power BI: {exc.reason}") from exc

    def _get(self, path: str) -> Any:
        try:
            return self._http("GET", API + path, None)
        except ConnectorError:
            raise
        except Exception as exc:        # token errors from azure-identity, etc.
            raise ConnectorError(f"Power BI sign-in failed: {exc}") from exc

    def _dax(self, group_id: str, dataset_id: str, query: str) -> list[dict]:
        """Run one DAX query that returns metadata (INFO.VIEW.*). Returns its rows."""
        out = self._http("POST", f"{API}/groups/{group_id}/datasets/{dataset_id}/executeQueries",
                         {"queries": [{"query": query}], "serializerSettings": {"includeNulls": True}})
        try:
            return out["results"][0]["tables"][0].get("rows", [])
        except (KeyError, IndexError, TypeError):
            return []

    # ------------------------------------------------------------- lookups
    def _workspaces(self) -> dict[str, dict]:
        if self._groups is None:
            groups, skip = [], 0
            while True:
                page = self._get(f"/groups?$top=1000&$skip={skip}").get("value", [])
                groups += page
                if len(page) < 1000:
                    break
                skip += 1000
            self._groups = {g["name"]: g for g in groups if not self.only or g["name"].lower() in self.only}
        return self._groups

    def _group(self, container: str) -> dict:
        group = self._workspaces().get(container)
        if not group:
            raise NotFoundError(f"Power BI workspace '{container}' not found, or CatOS isn't a member of it")
        return group

    def _datasets(self, container: str) -> dict[str, dict]:
        if container not in self._models:
            group = self._group(container)
            rows = self._get(f"/groups/{group['id']}/datasets").get("value", [])
            self._models[container] = {d["name"]: d for d in rows}
        return self._models[container]

    def _dataset(self, container: str, schema: str) -> tuple[dict, dict]:
        model = self._datasets(container).get(schema)
        if not model:
            raise NotFoundError(f"Semantic model '{schema}' not found in workspace '{container}'")
        return self._group(container), model

    def _reports(self, group_id: str, dataset_id: str) -> list[dict]:
        rows = self._get(f"/groups/{group_id}/reports").get("value", [])
        return [r for r in rows if r.get("datasetId") == dataset_id]

    # ------------------------------------------------------------- contract
    def test_connection(self) -> ConnectionStatus:
        try:
            n = len(self._workspaces())
        except ConnectorError as exc:
            return ConnectionStatus(source=self.source_name, ok=False, message=str(exc))
        if not n:
            return ConnectionStatus(source=self.source_name, ok=False,
                                    message="Signed in to Power BI, but no workspaces are shared with CatOS's identity.")
        return ConnectionStatus(source=self.source_name, ok=True, message=f"Signed in to Power BI; {n} workspace(s) visible.")

    def list_containers(self) -> list[Container]:
        self._groups = None             # fresh list each time someone browses
        return [Container(name=name, source=self.source_name) for name in sorted(self._workspaces())]

    def list_schemas(self, container: str) -> list[Schema]:
        self._models.pop(container, None)
        return [Schema(name=name, container=container, description=d.get("description"))
                for name, d in sorted(self._datasets(container).items())]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        group, model = self._dataset(container, schema)
        self._columns.pop(model["id"], None)       # a new scan reads the model afresh
        try:
            tables = self._dax(group["id"], model["id"], "EVALUATE INFO.VIEW.TABLES()")
        except ConnectorError as exc:
            raise ConnectorError(f"Couldn't read the tables of '{schema}'. CatOS needs Build permission on it. {exc}") from exc
        assets = []
        for row in tables:
            name = _cell(row, "Name")
            if not name or _cell(row, "IsHidden") or _cell(row, "IsPrivate"):
                continue           # hidden tables (e.g. auto date tables) aren't something people browse
            asset_id = f"{container}.{schema}.{name}"
            self._assets[asset_id] = (group["id"], model["id"], "table", name)
            assets.append(Asset(id=asset_id, name=name, asset_type=AssetType.TABLE, container=container,
                                schema_name=schema, format=(_cell(row, "StorageMode") or "").lower() or None,
                                description=_cell(row, "Description")))
        for report in self._reports(group["id"], model["id"]):
            asset_id = f"{container}.{schema}.{report['name']}"
            self._assets[asset_id] = (group["id"], model["id"], "report", report["name"])
            assets.append(Asset(id=asset_id, name=report["name"], asset_type=AssetType.REPORT, container=container,
                                schema_name=schema, format="report", location=report.get("webUrl"),
                                description=report.get("description")))
        return assets

    def _model_columns(self, group_id: str, dataset_id: str) -> dict[str, list[Column]]:
        """Every table's columns and measures, in two queries for the whole model (not two per table)."""
        if dataset_id not in self._columns:
            by_table: dict[str, list[Column]] = {}
            for row in self._dax(group_id, dataset_id, "EVALUATE INFO.VIEW.COLUMNS()"):
                name, table = _cell(row, "Name"), _cell(row, "Table")
                if not name or not table or str(name).startswith("RowNumber-"):
                    continue
                cols = by_table.setdefault(table, [])
                cols.append(Column(name=name, data_type=str(_cell(row, "DataType") or "unknown").lower(),
                                   nullable=True, position=len(cols) + 1, description=_cell(row, "Description")))
            try:
                measures = self._dax(group_id, dataset_id, "EVALUATE INFO.VIEW.MEASURES()")
            except ConnectorError:
                measures = []        # measures are a bonus
            for row in measures:
                name, table = _cell(row, "Name"), _cell(row, "Table")
                if name and table:
                    cols = by_table.setdefault(table, [])
                    cols.append(Column(name=name, data_type="measure", nullable=True, position=len(cols) + 1,
                                       description=_cell(row, "Description") or _cell(row, "Expression")))
            self._columns[dataset_id] = by_table
        return self._columns[dataset_id]

    def get_columns(self, asset_id: str) -> list[Column]:
        if asset_id not in self._assets:
            container, schema, _ = asset_id.split(".", 2)
            self.list_assets(container, schema)
        if asset_id not in self._assets:
            raise NotFoundError(f"'{asset_id}' not found in Power BI")
        group_id, dataset_id, kind, table = self._assets[asset_id]
        if kind == "report":
            return []
        return self._model_columns(group_id, dataset_id).get(table, [])

    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """source table -> model table (from each table's Power Query), and model table -> report."""
        group, model = self._dataset(container, schema)
        edges: list[LineageEdge] = []
        sources = self._get(f"/groups/{group['id']}/datasets/{model['id']}/datasources").get("value", [])
        databases = {(s.get("connectionDetails") or {}).get("database") for s in sources} - {None}
        default_db = next(iter(databases)) if len(databases) == 1 else None
        try:
            parts = self._dax(group["id"], model["id"], "EVALUATE INFO.PARTITIONS()")
            names = {_cell(r, "ID"): _cell(r, "Name")
                     for r in self._dax(group["id"], model["id"], "EVALUATE INFO.VIEW.TABLES()")}
        except ConnectorError:
            parts, names = [], {}     # no permission for INFO.PARTITIONS: report lineage only
        tables = set()
        for row in parts:
            table = names.get(_cell(row, "TableID"))
            if not table:
                continue
            tables.add(table)
            for src in source_tables(str(_cell(row, "QueryDefinition") or ""), default_db):
                edges.append(LineageEdge(source=src, target=f"{container}.{schema}.{table}",
                                         source_type="table", target_type="table"))
        if not tables:
            tables = {name for (_, ds, kind, name) in self._assets.values() if ds == model["id"] and kind == "table"}
            # Without INFO.PARTITIONS (only the admin scanner APIs give each table's Power Query to everyone),
            # we know the model's database but not each table's schema: "metadata-catalog.*.table_metadata".
            # The scanner keeps such an edge only if exactly one scanned table matches it.
            sql_dbs = {(s.get("connectionDetails") or {}).get("database") for s in sources
                       if (s.get("datasourceType") or "").lower() == "sql"} - {None}
            if len(sql_dbs) == 1:
                db = next(iter(sql_dbs))
                for table in sorted(tables):
                    edges.append(LineageEdge(source=f"{db}.{WILDCARD}.{table}", target=f"{container}.{schema}.{table}",
                                             source_type="table", target_type="table"))
        for report in self._reports(group["id"], model["id"]):
            for table in sorted(tables):
                edges.append(LineageEdge(source=f"{container}.{schema}.{table}",
                                         target=f"{container}.{schema}.{report['name']}",
                                         source_type="table", target_type="report"))
        return edges
