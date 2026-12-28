"""
Panel 10 of Hardik's sketch: a table's transformation and usage.

  transformation  what writes this table: the notebooks, jobs, pipelines and queries, and the tables they read
  usage           what reads it: queries, dashboards, notebooks and jobs, by whom, how often, when last

Both come from Databricks' system.access.table_lineage (Unity Catalog tables only). Reading it runs a query on
the SQL warehouse, which costs money, so CatOS doesn't do it every time someone opens the page: a curator presses
"Read from Databricks", and what came back is kept in table_activity (one row per table, replaced each time).
"""

import json
from typing import Callable, Optional

from app.core import events
from app.core.audit import no_audit
from app.core.auth import User, can, require
from app.core.connectors.base import ConnectorError, NotConfiguredError
from app.core.database import Database
from app.core.errors import Forbidden, Unavailable, UpstreamError
from app.core.timeutil import utcnow
from app.catalog.curation import table_key

DAYS = 90


def _forget_source(c, source_id: int) -> None:
    c.execute("DELETE FROM table_activity WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


class ActivityService:
    audit = staticmethod(no_audit)

    def __init__(self, db: Database, catalog, curation, connector_for: Callable):
        self.db = db
        self.catalog = catalog
        self.curation = curation
        self.connector_for = connector_for       # source type -> connector (registry.get_connector)

    def _supported(self, source_type: str) -> bool:
        try:
            return hasattr(self.connector_for(source_type), "get_table_activity")
        except Exception:                        # noqa: BLE001 - not configured here: say so on reading
            return source_type == "unity"

    def _may_read(self, user: User, table: dict) -> bool:
        pids = [p["id"] for p in table.get("data_products") or []]
        return self.curation.can_curate(user, table) or can(user, "dq.manage", pids)

    def get(self, user: User, table_id: int) -> dict:
        table = self.catalog.get_table(user, table_id)
        with self.db.connect() as c:
            row = c.row("SELECT * FROM table_activity WHERE table_key = ?",
                        (table_key((table["source_system_id"], table["full_name"])),))
        data = json.loads(row["activity_json"]) if row and row.get("activity_json") else None
        return {"supported": self._supported(table["source_type"]), "can_read": self._may_read(user, table),
                "read_at": row["read_at"] if row else None, "read_by": row["read_by"] if row else None,
                "days": (data or {}).get("days", DAYS),
                "writes": (data or {}).get("writes", []), "reads": (data or {}).get("reads", [])}

    def summary(self, user: User) -> dict:
        """For the discovery cards: per current table id that has been read, how much it's used (reads in the last
        `days` days, how many people), from what was last read from Databricks. Tables never read are left out."""
        require(user, "catalog.view")
        with self.db.connect() as c:
            rows = c.rows("SELECT t.id, a.activity_json, a.read_at FROM table_activity a JOIN table_metadata t "
                          "ON t.source_system_id = a.source_system_id AND t.full_name = a.table_full_name "
                          "WHERE t.status = 'current'")
        out = {}
        for r in rows:
            data = json.loads(r["activity_json"] or "{}")
            reads = data.get("reads") or []
            out[str(r["id"])] = {"reads": sum(int(x.get("events") or 0) for x in reads),
                                 "people": len({x.get("created_by") for x in reads if x.get("created_by")}),
                                 "days": data.get("days", DAYS), "read_at": r["read_at"]}
        return out

    def read(self, user: User, table_id: int, days: Optional[int] = None) -> dict:
        table = self.catalog.get_table(user, table_id)
        if not self._may_read(user, table):
            raise Forbidden("Reading usage runs a query in Databricks, so it's for this table's owners, its data "
                            "products' owners and stewards, data engineers and admins.")
        try:
            connector = self.connector_for(table["source_type"])
        except NotConfiguredError as exc:
            raise Unavailable(str(exc)) from exc
        if not hasattr(connector, "get_table_activity"):
            raise Unavailable("Transformation and usage come from Databricks' lineage system table, so they're only "
                              "read for Databricks (Unity Catalog) tables.")
        try:
            data = connector.get_table_activity(table["full_name"], days or DAYS)
        except ConnectorError as exc:
            raise UpstreamError(str(exc)) from exc
        key, now = table_key((table["source_system_id"], table["full_name"])), utcnow()
        with self.db.connect() as c:
            c.execute("DELETE FROM table_activity WHERE table_key = ?", (key,))
            c.insert("table_activity", {"source_system_id": table["source_system_id"], "table_full_name": table["full_name"],
                                        "table_key": key, "activity_json": json.dumps(data), "read_at": now,
                                        "read_by": user.email})
        self.audit(user, "table.activity_read", "table", table_id, table["full_name"],
                   {"writes": len(data.get("writes", [])), "reads": len(data.get("reads", []))})
        return self.get(user, table_id)
