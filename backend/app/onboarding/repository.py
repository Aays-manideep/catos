"""
Onboarding repository: all SQL for sources, schedules (cadences), scan runs and what scans found.

Inside `with self.db.connect() as c:`, `c` is a Session (app/core/database.py):
  c.rows(sql, params) -> list of dicts      c.row(...) -> one dict or None
  c.scalar(...)       -> one value          c.insert(table, {...}) -> new id
  c.insert_many(table, columns, rows)       c.limit -> "LIMIT ?" or the Azure SQL equivalent
Subqueries use MAX(id) instead of "ORDER BY id DESC LIMIT 1" so the same SQL runs on both databases.
"""

import json  # noqa: F401
from typing import Any, Iterable, Optional

import app.onboarding.tables  # noqa: F401  (registers this module's tables)
from app.core import events
from app.core.database import Database, DuplicateError  # noqa: F401
from app.core.timeutil import utcnow


def this_copy() -> str:
    """A stable name for this running copy of CatOS: the App Service name on Azure, the computer name elsewhere."""
    import os
    import socket
    return (os.environ.get("WEBSITE_SITE_NAME") or socket.gethostname() or "local")[:100]


class OnboardingRepository:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------------ sources
    def create_source(self, name: str, source_type: str, description: str | None = None,
                      connection_notes: str | None = None) -> dict:
        now = utcnow()
        with self.db.connect() as c:
            new_id = c.insert("source_systems", {
                "name": name, "source_type": source_type, "description": description,
                "connection_notes": connection_notes, "created_at": now, "updated_at": now})
            return c.row("SELECT * FROM source_systems WHERE id = ?", (new_id,))

    def list_sources(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(
                """SELECT s.*,
                          (SELECT COUNT(*) FROM cadence_sources cs WHERE cs.source_system_id = s.id) AS schema_count,
                          (SELECT COUNT(*) FROM table_metadata t
                             WHERE t.source_system_id = s.id AND t.status = 'current') AS table_count,
                          lr.status AS last_scan_status,
                          lr.started_at AS last_scan_at
                   FROM source_systems s
                   LEFT JOIN scan_runs lr ON lr.id = (
                        SELECT MAX(r.id) FROM scan_runs r JOIN cadence_sources cs ON cs.id = r.cadence_source_id
                        WHERE cs.source_system_id = s.id)
                   ORDER BY s.name"""
            )

    def get_source(self, source_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT * FROM source_systems WHERE id = ?", (source_id,))

    def update_source(self, source_id: int, **fields: Any) -> Optional[dict]:
        allowed = {k: v for k, v in fields.items()
                   if k in {"name", "description", "connection_notes", "is_active"} and v is not None}
        if allowed:
            sets = ", ".join(f"{k} = ?" for k in allowed)
            with self.db.connect() as c:
                c.execute(f"UPDATE source_systems SET {sets}, updated_at = ? WHERE id = ?",
                          (*allowed.values(), utcnow(), source_id))
        return self.get_source(source_id)

    def delete_source(self, source_id: int) -> bool:
        """Deletes the source and everything under it, children first (works on every backend)."""
        with self.db.connect() as c:
            for r in c.rows("SELECT id FROM cadence_sources WHERE source_system_id = ?", (source_id,)):
                self._delete_cadence_children(c, r["id"])
            c.execute("DELETE FROM cadence_sources WHERE source_system_id = ?", (source_id,))
            events.emit("source.deleting", c, source_id)   # e.g. data quality removes its checks and runs
            return c.execute("DELETE FROM source_systems WHERE id = ?", (source_id,)).rowcount > 0

    @staticmethod
    def _delete_cadence_children(c, cadence_id: int) -> None:
        c.execute("DELETE FROM column_metadata WHERE table_id IN "
                  "(SELECT id FROM table_metadata WHERE cadence_source_id = ?)", (cadence_id,))
        c.execute("DELETE FROM tag_metadata WHERE table_id IN "
                  "(SELECT id FROM table_metadata WHERE cadence_source_id = ?)", (cadence_id,))
        c.execute("DELETE FROM table_metadata WHERE cadence_source_id = ?", (cadence_id,))
        c.execute("DELETE FROM lineage_metadata WHERE cadence_source_id = ?", (cadence_id,))
        events.emit("cadence.deleting", c, cadence_id)   # other modules remove their links (same transaction)
        c.execute("DELETE FROM scan_runs WHERE cadence_source_id = ?", (cadence_id,))

    # ----------------------------------------------------------------- cadences
    def create_cadence(self, source_system_id: int, container: str, schema_name: str, cadence: str,
                       next_run_at: Optional[str]) -> dict:
        with self.db.connect() as c:
            new_id = c.insert("cadence_sources", {
                "source_system_id": source_system_id, "container": container, "schema_name": schema_name,
                "cadence": cadence, "next_run_at": next_run_at, "created_at": utcnow()})
        return self.get_cadence(new_id)

    _CADENCE_SELECT = """
        SELECT cs.*, s.name AS source_name, s.source_type, s.is_active AS source_is_active,
               lr.status AS last_status, lr.review_status AS last_review_status,
               (SELECT COUNT(*) FROM table_metadata t WHERE t.cadence_source_id = cs.id AND t.status = 'current') AS current_tables
        FROM cadence_sources cs
        JOIN source_systems s ON s.id = cs.source_system_id
        LEFT JOIN scan_runs lr ON lr.id = (SELECT MAX(r.id) FROM scan_runs r WHERE r.cadence_source_id = cs.id)
    """

    def list_cadences(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(self._CADENCE_SELECT + " ORDER BY s.name, cs.container, cs.schema_name")

    def get_cadence(self, cadence_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row(self._CADENCE_SELECT + " WHERE cs.id = ?", (cadence_id,))

    def update_cadence(self, cadence_id: int, cadence: str | None = None, is_active: bool | None = None,
                       next_run_at: str | None = None, clear_next_run: bool = False) -> Optional[dict]:
        sets, values = [], []
        if cadence is not None:
            sets.append("cadence = ?"); values.append(cadence)
        if is_active is not None:
            sets.append("is_active = ?"); values.append(1 if is_active else 0)
        if next_run_at is not None or clear_next_run:
            sets.append("next_run_at = ?"); values.append(next_run_at)
        if sets:
            with self.db.connect() as c:
                c.execute(f"UPDATE cadence_sources SET {', '.join(sets)} WHERE id = ?", (*values, cadence_id))
        return self.get_cadence(cadence_id)

    def delete_cadence(self, cadence_id: int) -> bool:
        with self.db.connect() as c:
            self._delete_cadence_children(c, cadence_id)
            return c.execute("DELETE FROM cadence_sources WHERE id = ?", (cadence_id,)).rowcount > 0

    _SCHEDULED = ("FROM cadence_sources cs JOIN source_systems s ON s.id = cs.source_system_id "
                  "WHERE cs.is_active = 1 AND s.is_active = 1 AND cs.cadence <> 'manual' AND cs.next_run_at IS NOT NULL")

    def due_cadences(self, now: str) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(f"SELECT cs.* {self._SCHEDULED} AND cs.next_run_at <= ? ORDER BY cs.next_run_at", (now,))

    def next_due_at(self) -> Optional[str]:
        """When the next automatic scan is due (None if nothing is scheduled). Lets the scheduler sleep."""
        with self.db.connect() as c:
            return c.scalar(f"SELECT MIN(cs.next_run_at) {self._SCHEDULED}")

    def mark_cadence_ran(self, cadence_id: int, last_run_at: str, next_run_at: Optional[str]) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE cadence_sources SET last_run_at = ?, next_run_at = ? WHERE id = ?",
                      (last_run_at, next_run_at, cadence_id))

    # --------------------------------------------------------------- scan runs
    def create_run(self, cadence_source_id: int, trigger_type: str) -> dict:
        with self.db.connect() as c:
            new_id = c.insert("scan_runs", {"cadence_source_id": cadence_source_id, "trigger_type": trigger_type,
                                            "status": "running", "started_at": utcnow(), "started_on": this_copy()})
            return c.row("SELECT * FROM scan_runs WHERE id = ?", (new_id,))

    def finish_run(self, run_id: int, status: str, *, review_status: str = "none", tables_found: int = 0,
                   columns_found: int = 0, lineage_found: int = 0, changes_found: int = 0,
                   notes: str | None = None, error: str | None = None) -> dict:
        with self.db.connect() as c:
            c.execute(
                "UPDATE scan_runs SET status = ?, review_status = ?, finished_at = ?, tables_found = ?, columns_found = ?, "
                "lineage_found = ?, changes_found = ?, notes = ?, error = ? WHERE id = ?",
                (status, review_status, utcnow(), tables_found, columns_found, lineage_found, changes_found,
                 notes, error, run_id),
            )
            return c.row("SELECT * FROM scan_runs WHERE id = ?", (run_id,))

    def list_runs(self, limit: int = 50) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(
                "SELECT r.*, cs.container, cs.schema_name, s.name AS source_name, s.source_type "
                "FROM scan_runs r JOIN cadence_sources cs ON cs.id = r.cadence_source_id "
                f"JOIN source_systems s ON s.id = cs.source_system_id ORDER BY r.id DESC {c.limit}",
                (limit,),
            )

    def get_run(self, run_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row(
                "SELECT r.*, cs.container, cs.schema_name, s.name AS source_name, s.source_type "
                "FROM scan_runs r JOIN cadence_sources cs ON cs.id = r.cadence_source_id "
                "JOIN source_systems s ON s.id = cs.source_system_id WHERE r.id = ?",
                (run_id,),
            )

    # ------------------------------------------------------- scanned metadata
    def supersede_pending(self, cadence_source_id: int) -> None:
        """A new scan replaces an older un-reviewed one: drop its pending rows."""
        with self.db.connect() as c:
            c.execute("DELETE FROM table_metadata WHERE cadence_source_id = ? AND status = 'pending'", (cadence_source_id,))
            c.execute("DELETE FROM lineage_metadata WHERE cadence_source_id = ? AND status = 'pending'", (cadence_source_id,))
            c.execute("UPDATE scan_runs SET review_status = 'superseded' "
                      "WHERE cadence_source_id = ? AND review_status = 'pending'", (cadence_source_id,))

    def save_scan_results(self, cadence: dict, run_id: int, tables: list[dict],
                          lineage: Iterable[dict]) -> None:
        """Write one scan's tables, columns, tags and lineage as PENDING, in one transaction."""
        now = utcnow()
        with self.db.connect() as c:
            columns, tags = [], []
            for t in tables:
                table_id = c.insert("table_metadata", {
                    "cadence_source_id": cadence["id"], "scan_run_id": run_id,
                    "source_system_id": cadence["source_system_id"], "container": cadence["container"],
                    "schema_name": cadence["schema_name"], "table_name": t["table_name"], "full_name": t["full_name"],
                    "asset_type": t.get("asset_type"), "format": t.get("format"), "description": t.get("description"),
                    "location": t.get("location"), "column_count": len(t["columns"]), "status": "pending",
                    "scanned_at": now})
                columns += [(table_id, col["name"], col["data_type"], 1 if col["nullable"] else 0, col["position"],
                             col.get("description")) for col in t["columns"]]
                tags += [(table_id, k, v) for k, v in (t.get("tags") or {}).items()]
            # batched: all columns of all tables in a few statements instead of one per column
            c.insert_many("column_metadata",
                          ("table_id", "column_name", "data_type", "nullable", "position", "description"), columns)
            c.insert_many("tag_metadata", ("table_id", "tag_key", "tag_value"), tags)
            c.insert_many("lineage_metadata",
                          ("cadence_source_id", "scan_run_id", "source_full_name", "target_full_name",
                           "source_type", "target_type", "last_seen", "status"),
                          [(cadence["id"], run_id, e["source"], e["target"], e.get("source_type"),
                            e.get("target_type"), e.get("last_seen"), "pending") for e in lineage])

    def find_current_tables(self, container: str, table_name: str) -> list[str]:
        """Full names of approved tables with this name in this database/catalog (any schema, any source)."""
        with self.db.connect() as c:
            return [r["full_name"] for r in c.rows(
                "SELECT DISTINCT full_name FROM table_metadata WHERE status = 'current' AND container = ? "
                "AND table_name = ?", (container, table_name))]

    def snapshot(self, *, cadence_source_id: int | None = None, run_id: int | None = None,
                 status: str | None = None) -> dict[str, dict]:
        """{full_name: {..table.., 'columns': {name: {...}}}} for comparing scans."""
        where, params = [], []
        if cadence_source_id is not None:
            where.append("t.cadence_source_id = ?"); params.append(cadence_source_id)
        if run_id is not None:
            where.append("t.scan_run_id = ?"); params.append(run_id)
        if status is not None:
            where.append("t.status = ?"); params.append(status)
        sql = ("SELECT t.id AS table_id, t.full_name, t.asset_type, t.format, c.column_name, c.data_type, c.nullable "
               "FROM table_metadata t LEFT JOIN column_metadata c ON c.table_id = t.id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        result: dict[str, dict] = {}
        with self.db.connect() as c:
            for r in c.rows(sql, params):
                entry = result.setdefault(r["full_name"], {"asset_type": r["asset_type"], "format": r["format"], "columns": {}})
                if r["column_name"] is not None:
                    entry["columns"][r["column_name"]] = {"data_type": r["data_type"], "nullable": bool(r["nullable"])}
        return result

    def promote_run(self, run_id: int, cadence_source_id: int) -> bool:
        """
        VERIFY: overwrite current metadata for this schema with this run's pending rows.

        The first statement CLAIMS the scan (pending -> verified) inside the transaction. If two
        Verify clicks arrive together, the second waits for the first, then finds nothing to claim
        and changes nothing. Returns False when the scan was no longer waiting for review.
        """
        with self.db.connect() as c:
            claimed = c.execute("UPDATE scan_runs SET review_status = 'verified', reviewed_at = ? "
                                "WHERE id = ? AND review_status = 'pending'", (utcnow(), run_id)).rowcount
            if not claimed:
                return False
            # remove the OLD verified rows of this schema (never this run's own rows)
            c.execute("DELETE FROM table_metadata WHERE cadence_source_id = ? AND status = 'current' "
                      "AND scan_run_id <> ?", (cadence_source_id, run_id))
            c.execute("DELETE FROM lineage_metadata WHERE cadence_source_id = ? AND status = 'current' "
                      "AND scan_run_id <> ?", (cadence_source_id, run_id))
            c.execute("UPDATE table_metadata SET status = 'current' WHERE scan_run_id = ? AND status = 'pending'", (run_id,))
            c.execute("UPDATE lineage_metadata SET status = 'current' WHERE scan_run_id = ? AND status = 'pending'", (run_id,))
        return True

    def reject_run(self, run_id: int) -> bool:
        """REJECT: drop this run's pending rows. Same claim-first rule as promote_run."""
        with self.db.connect() as c:
            claimed = c.execute("UPDATE scan_runs SET review_status = 'rejected', reviewed_at = ? "
                                "WHERE id = ? AND review_status = 'pending'", (utcnow(), run_id)).rowcount
            if not claimed:
                return False
            c.execute("DELETE FROM table_metadata WHERE scan_run_id = ? AND status = 'pending'", (run_id,))
            c.execute("DELETE FROM lineage_metadata WHERE scan_run_id = ? AND status = 'pending'", (run_id,))
        return True

    # ---------------------------------------------------------------- summary
    def summary(self) -> dict:
        with self.db.connect() as c:
            one = c.scalar
            return {
                "sources": one("SELECT COUNT(*) FROM source_systems"),
                "schemas": one("SELECT COUNT(*) FROM cadence_sources"),
                "tables": one("SELECT COUNT(*) FROM table_metadata WHERE status = 'current'"),
                "columns": one("SELECT COUNT(*) FROM column_metadata c JOIN table_metadata t ON t.id = c.table_id "
                               "WHERE t.status = 'current'"),
                "lineage_edges": one("SELECT COUNT(*) FROM lineage_metadata WHERE status = 'current'"),
                "pending_reviews": one("SELECT COUNT(*) FROM scan_runs WHERE review_status = 'pending'"),
                "running_scans": one("SELECT COUNT(*) FROM scan_runs WHERE status = 'running'"),
            }

    def fail_stale_runs(self, copy: Optional[str] = None) -> int:
        """
        On start-up: a scan still 'running' that THIS copy started was cut off by its restart, so mark it failed.
        Scans another copy started (your laptop while Azure restarts, or the other way round) are left alone.
        Old rows from before copies were recorded have no name and are treated as ours.
        """
        copy = copy or this_copy()
        with self.db.connect() as c:
            return c.execute("UPDATE scan_runs SET status = 'failed', finished_at = ?, error = ? "
                             "WHERE status = 'running' AND (started_on = ? OR started_on IS NULL)",
                             (utcnow(), "The server restarted while this scan was running. Start it again.", copy)).rowcount
