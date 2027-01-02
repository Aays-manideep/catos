"""
Column-level lineage: which columns each column of a table comes from, and which columns it feeds.

It is read from Databricks (system.access.column_lineage, or the lineage REST API without a SQL warehouse) when
someone asks, because that costs a query or one call per column. What came back is kept per table, replaced each time.
Names only: no data values are read.
"""

import json
from typing import Callable

from app.core import events
from app.core.audit import no_audit
from app.core.auth import User, can
from app.core.connectors.base import ConnectorError, NotConfiguredError
from app.core.database import Database
from app.core.errors import Forbidden, Unavailable, UpstreamError
from app.core.timeutil import utcnow
from app.catalog.curation import table_key

DAYS = 90
MAX_EDGES = 2000


def _forget_source(c, source_id: int) -> None:
    c.execute("DELETE FROM table_column_lineage WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


class ColumnLineageService:
    audit = staticmethod(no_audit)

    def __init__(self, db: Database, catalog, curation, connector_for: Callable):
        self.db = db
        self.catalog = catalog
        self.curation = curation
        self.connector_for = connector_for       # source type -> connector (registry.get_connector)

    def _supported(self, source_type: str) -> bool:
        try:
            return hasattr(self.connector_for(source_type), "get_column_lineage")
        except Exception:                        # noqa: BLE001 - not configured here: say so on reading
            return source_type == "unity"

    def _may_read(self, user: User, table: dict) -> bool:
        pids = [p["id"] for p in table.get("data_products") or []]
        return self.curation.can_curate(user, table) or can(user, "dq.manage", pids)

    def get(self, user: User, table_id: int) -> dict:
        table = self.catalog.get_table(user, table_id)
        with self.db.connect() as c:
            row = c.row("SELECT * FROM table_column_lineage WHERE table_key = ?",
                        (table_key((table["source_system_id"], table["full_name"])),))
            ids = {r["full_name"]: r["id"] for r in c.rows(
                "SELECT id, full_name FROM table_metadata WHERE status = 'current' AND source_system_id = ?",
                (table["source_system_id"],))}
        data = json.loads(row["lineage_json"]) if row and row.get("lineage_json") else {}
        upstream, downstream = [], []
        for e in data.get("edges") or []:
            if e["target_table"] == table["full_name"]:
                upstream.append({"column": e["target_column"], "table": e["source_table"], "other_column": e["source_column"],
                                 "table_id": ids.get(e["source_table"]), "last_seen": e.get("last_seen")})
            if e["source_table"] == table["full_name"]:
                downstream.append({"column": e["source_column"], "table": e["target_table"], "other_column": e["target_column"],
                                   "table_id": ids.get(e["target_table"]), "last_seen": e.get("last_seen")})
        return {"supported": self._supported(table["source_type"]), "can_read": self._may_read(user, table),
                "read_at": row["read_at"] if row else None, "read_by": row["read_by"] if row else None,
                "days": data.get("days"), "truncated": bool(data.get("truncated")),
                "upstream": upstream, "downstream": downstream}

    def read(self, user: User, table_id: int) -> dict:
        table = self.catalog.get_table(user, table_id)
        if not self._may_read(user, table):
            raise Forbidden("Reading column lineage runs a query in Databricks, so it's for this table's owners, its data "
                            "products' owners and stewards, data engineers and admins.")
        try:
            connector = self.connector_for(table["source_type"])
        except NotConfiguredError as exc:
            raise Unavailable(str(exc)) from exc
        if not hasattr(connector, "get_column_lineage"):
            raise Unavailable("Column lineage comes from Databricks, so it's only read for Databricks (Unity Catalog) tables.")
        try:
            data = connector.get_column_lineage(table["full_name"], [c["column_name"] for c in table.get("columns") or []], DAYS)
        except ConnectorError as exc:
            raise UpstreamError(str(exc)) from exc
        edges = data.get("edges") or []
        kept = {"edges": edges[:MAX_EDGES], "days": data.get("days"), "truncated": len(edges) > MAX_EDGES or bool(data.get("truncated"))}
        key = table_key((table["source_system_id"], table["full_name"]))
        with self.db.connect() as c:
            c.execute("DELETE FROM table_column_lineage WHERE table_key = ?", (key,))
            c.insert("table_column_lineage", {
                "source_system_id": table["source_system_id"], "table_full_name": table["full_name"], "table_key": key,
                "lineage_json": json.dumps(kept), "read_at": utcnow(), "read_by": user.email})
        self.audit(user, "table.column_lineage_read", "table", table_id, table["full_name"], {"links": len(kept["edges"])})
        return self.get(user, table_id)
