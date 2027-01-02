"""
A pretend connector with hard-coded data.

Why build a fake first?
  - You can run and test the whole API today, with zero cloud access.
  - When the real connectors are ready, they return the SAME shapes,
    so the API and frontend don't change at all.
  - Tests stay fast and don't need credentials.
"""

from app.core.connectors.models import (
    Asset, AssetType, Column, ConnectionStatus, Container, LineageEdge, Schema,
)
from app.core.connectors.base import BaseConnector, NotFoundError

# container -> schema -> table -> list of (column name, type, nullable)
_SAMPLE_DATA: dict[str, dict[str, dict[str, list[tuple[str, str, bool]]]]] = {
    "retail_catalog": {
        "sales": {
            "orders": [
                ("order_id", "BIGINT", False),
                ("customer_id", "BIGINT", False),
                ("order_date", "DATE", False),
                ("amount", "DECIMAL(10,2)", True),
                ("currency", "STRING", True),
            ],
            "order_items": [
                ("order_id", "BIGINT", False),
                ("product_id", "STRING", False),
                ("quantity", "INT", True),
            ],
        },
        "customers": {
            "customer_master": [
                ("customer_id", "BIGINT", False),
                ("email", "STRING", True),
                ("country", "STRING", True),
                ("created_at", "TIMESTAMP", True),
            ],
        },
    },
    "finance_catalog": {
        "ledger": {
            "transactions": [
                ("txn_id", "STRING", False),
                ("account_id", "STRING", False),
                ("value", "DOUBLE", True),
            ],
        },
    },
}


def _demo_on() -> bool:
    """The Loomstead demo catalog (demo_data.py) joins the sample data when DEMO_DATA=true, on a laptop only."""
    try:
        from app.core.config import settings
        return bool(getattr(settings, "demo_data", False))
    except ImportError:
        return False


def _data() -> dict:
    if not _demo_on():
        return _SAMPLE_DATA
    from app.core.connectors import demo_data as demo
    schemas = {s: {t: [(c, ty, n) for c, ty, n, _ in cols] for t, (_, cols) in tables.items()} for s, tables in demo.TABLES.items()}
    schemas.update({s: {r: [] for r in reports} for s, reports in demo.REPORTS.items()})
    return {**_SAMPLE_DATA, demo.CATALOG: schemas}


def _demo_text(container: str, schema: str, table: str, column: str | None = None) -> str | None:
    """The demo catalog's own descriptions (of a table, or of one of its columns)."""
    from app.core.connectors import demo_data as demo
    if container != demo.CATALOG:
        return None
    if schema in demo.REPORTS:
        return demo.REPORTS[schema].get(table) if column is None else None
    entry = demo.TABLES.get(schema, {}).get(table)
    if not entry:
        return None
    if column is None:
        return entry[0]
    return next((d for c, _, _, d in entry[1] if c == column), None)


class FakeConnector(BaseConnector):
    source_name = "fake"

    def test_connection(self) -> ConnectionStatus:
        return ConnectionStatus(source=self.source_name, ok=True, message="Fake source is always reachable")

    def list_containers(self) -> list[Container]:
        return [Container(name=name, source=self.source_name) for name in _data()]

    def list_schemas(self, container: str) -> list[Schema]:
        schemas = self._get_container(container)
        return [Schema(name=s, container=container) for s in schemas]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        tables = self._get_schema(container, schema)
        from app.core.connectors import demo_data as demo
        report = container == demo.CATALOG and schema in demo.REPORTS
        return [
            Asset(
                id=f"{container}.{schema}.{table}",
                name=table,
                asset_type=AssetType.REPORT if report else AssetType.TABLE,
                container=container,
                schema_name=schema,
                format=None if report else "delta",
                description=_demo_text(container, schema, table),
            )
            for table in tables
        ]

    def get_columns(self, asset_id: str) -> list[Column]:
        parts = asset_id.split(".")
        if len(parts) != 3:
            raise NotFoundError(f"Asset id must look like 'container.schema.table', got '{asset_id}'")
        container, schema, table = parts
        tables = self._get_schema(container, schema)
        if table not in tables:
            raise NotFoundError(f"Table '{asset_id}' not found")
        return [
            Column(name=name, data_type=dtype, nullable=nullable, position=i,
                   description=_demo_text(container, schema, table, name))
            for i, (name, dtype, nullable) in enumerate(tables[table])
        ]

    def get_tags(self, asset_id: str) -> dict[str, str]:
        """Sample tags: tables in a 'sales' schema say which domain and layer they belong to."""
        container, schema, _ = (asset_id.split(".") + ["", ""])[:3]
        return {"domain": "Sales", "layer": "raw"} if schema == "sales" else {}

    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """Sample lineage so the admin page can show lineage without a real workspace."""
        edges = [
            LineageEdge(source="retail_catalog.sales.order_items", target="retail_catalog.sales.orders",
                        source_type="TABLE", target_type="TABLE"),
            LineageEdge(source="retail_catalog.customers.customer_master", target="retail_catalog.sales.orders",
                        source_type="TABLE", target_type="TABLE"),
        ]
        if _demo_on():
            from app.core.connectors import demo_data as demo
            edges += [LineageEdge(source=s, target=t, source_type="TABLE",
                                  target_type="REPORT" if ".reports." in t else "TABLE") for s, t in demo.LINEAGE]
        prefix = f"{container}.{schema}."
        return [e for e in edges if e.source.startswith(prefix) or e.target.startswith(prefix)]

    def get_column_lineage(self, full_name: str, columns: list[str], days: int = 90) -> dict:
        """Sample column lineage: along each table-to-table link, columns with the same name are linked, and the demo's
        calculated columns are linked to the columns they are worked out from."""
        container, schema, _ = full_name.split(".")
        edges = []

        def names(table: str) -> set[str]:
            try:
                return {c.name for c in self.get_columns(table)}
            except NotFoundError:
                return set()
        calculated = {}
        if _demo_on():
            from app.core.connectors import demo_data as demo
            calculated = demo.CALCULATED
        for link in self.get_lineage(container, schema):
            if full_name not in (link.source, link.target):
                continue
            src, tgt = names(link.source), names(link.target)
            pairs = {(c, c) for c in src & tgt}
            pairs |= {(s, t) for (st, s, tt, t) in calculated if st == link.source and tt == link.target and s in src and t in tgt}
            edges += [{"source_table": link.source, "source_column": s, "target_table": link.target, "target_column": t,
                       "last_seen": "2026-12-28 02:10:00"} for s, t in sorted(pairs)]
        return {"edges": edges, "days": days}

    def get_table_activity(self, full_name: str, days: int = 90) -> dict:
        """Sample transformation and usage, shaped like the Unity connector's."""
        writes = [{"entity_type": "JOB", "entity_id": "41827", "created_by": "etl@example.com",
                   "other_table": "retail_catalog.sales.order_items", "events": 30, "last_seen": "2026-12-20 02:10:00"},
                  {"entity_type": "NOTEBOOK", "entity_id": "9921", "created_by": "priya@example.com",
                   "other_table": "retail_catalog.customers.customer_master", "events": 4, "last_seen": "2026-12-18 11:42:00"}]
        reads = [{"entity_type": "DBSQL_QUERY", "entity_id": "q-118", "created_by": "sara@example.com",
                  "other_table": None, "events": 52, "last_seen": "2026-12-20 09:05:00"},
                 {"entity_type": "DASHBOARD_V3", "entity_id": "d-7", "created_by": "kiran@example.com",
                  "other_table": None, "events": 210, "last_seen": "2026-12-20 08:00:00"}]
        if not full_name.endswith(".orders"):
            writes, reads = writes[1:], reads[:1]
        return {"writes": writes, "reads": reads, "days": days}

    # ---- helpers ----
    def _get_container(self, container: str):
        data = _data()
        if container not in data:
            raise NotFoundError(f"Container '{container}' not found")
        return data[container]

    def _get_schema(self, container: str, schema: str):
        schemas = self._get_container(container)
        if schema not in schemas:
            raise NotFoundError(f"Schema '{container}.{schema}' not found")
        return schemas[schema]
