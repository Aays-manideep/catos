"""Data quality storage: the checks per table and the DQX runs. SQL only, no rules about who may do what."""

import json
from typing import Any, Optional

from app.dq import dimensions
from app.core import events
from app.core.database import Database
from app.core.timeutil import utcnow


def _forget_source(c, source_id: int) -> None:
    c.execute("DELETE FROM dq_rules WHERE source_system_id = ?", (source_id,))
    c.execute("DELETE FROM dq_runs WHERE source_system_id = ?", (source_id,))
    c.execute("DELETE FROM dq_schedules WHERE source_system_id = ?", (source_id,))
    c.execute("DELETE FROM dq_table_stats WHERE source_system_id = ?", (source_id,))
    c.execute("DELETE FROM dq_table_options WHERE source_system_id = ?", (source_id,))


events.on("source.deleting", _forget_source)


def _rule(row: dict) -> dict:
    row["check"] = json.loads(row.pop("check_json") or "{}")
    return row


def _run(row: dict) -> dict:
    row["result"] = json.loads(row.pop("result_json") or "null")
    return row


def fingerprint(check: dict) -> str:
    """Two checks are the same check when their function, arguments and filter match (name and level aside)."""
    body = {k: v for k, v in check.items() if k not in ("name", "criticality", "user_metadata")}
    return json.dumps(body, sort_keys=True, default=str)


class DqRepository:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------------ rules
    def rules(self, source_id: int, full_name: str) -> list[dict]:
        with self.db.connect() as c:
            return [_rule(r) for r in c.rows(
                "SELECT * FROM dq_rules WHERE source_system_id = ? AND table_full_name = ? ORDER BY id",
                (source_id, full_name))]

    def get_rule(self, rule_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            row = c.row("SELECT * FROM dq_rules WHERE id = ?", (rule_id,))
        return _rule(row) if row else None

    def add_suggestions(self, source_id: int, full_name: str, checks: list[dict], by: Optional[str]) -> int:
        """
        Replace the table's open suggestions with these. A check the table already has (on or off)
        is not suggested again. Returns how many suggestions were added.
        """
        now = utcnow()
        with self.db.connect() as c:
            c.execute("DELETE FROM dq_rules WHERE source_system_id = ? AND table_full_name = ? AND status = 'suggested'",
                      (source_id, full_name))
            known = {fingerprint(json.loads(r["check_json"])) for r in c.rows(
                "SELECT check_json FROM dq_rules WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))}
            added = 0
            for check in checks:
                fp = fingerprint(check)
                if fp in known:
                    continue
                known.add(fp)
                c.insert("dq_rules", {
                    "source_system_id": source_id, "table_full_name": full_name,
                    "name": str(check.get("name") or _name_for(check))[:255], "dimension": dimensions.infer(check),
                    "criticality": "warn" if check.get("criticality") == "warn" else "error",
                    "check_json": json.dumps(check, default=str), "status": "suggested", "origin": "profiler",
                    "updated_by": by, "updated_at": now})
                added += 1
            return added

    def add_rule(self, source_id: int, full_name: str, check: dict, dimension: str, by: Optional[str]) -> Optional[dict]:
        """A check a person wrote: on straight away. None when the table already has the same check."""
        fp = fingerprint(check)
        with self.db.connect() as c:
            rows = c.rows("SELECT name, check_json FROM dq_rules WHERE source_system_id = ? AND table_full_name = ?",
                          (source_id, full_name))
            if any(fingerprint(json.loads(r["check_json"])) == fp for r in rows):
                return None
            taken = {r["name"] for r in rows}
            name, n = check["name"], 2
            while name in taken:                  # names must be unique per table: results are matched by name
                name, n = f"{check['name']}_{n}", n + 1
            check = {**check, "name": name}
            new_id = c.insert("dq_rules", {
                "source_system_id": source_id, "table_full_name": full_name, "name": name[:255],
                "dimension": dimension, "criticality": check.get("criticality", "error"),
                "check_json": json.dumps(check, default=str), "status": "active", "origin": "person",
                "updated_by": by, "updated_at": utcnow()})
        return self.get_rule(new_id)

    def update_rule(self, rule_id: int, changes: dict, by: Optional[str]) -> Optional[dict]:
        values: dict[str, Any] = {}
        for key in ("name", "criticality", "status", "origin", "dimension"):
            if changes.get(key) is not None:
                values[key] = changes[key]
        if changes.get("check") is not None:
            values["check_json"] = json.dumps(changes["check"], default=str)
        if values:
            values.update(updated_by=by, updated_at=utcnow())
            sets = ", ".join(f"{k} = ?" for k in values)
            with self.db.connect() as c:
                c.execute(f"UPDATE dq_rules SET {sets} WHERE id = ?", (*values.values(), rule_id))
        return self.get_rule(rule_id)

    def fill_dimensions(self) -> int:
        """Give checks saved before dimensions existed the dimension their DQX function suggests. Runs at start-up;
        once done it finds nothing to do."""
        with self.db.connect() as c:
            rows = c.rows("SELECT id, check_json FROM dq_rules WHERE dimension IS NULL")
            for r in rows:
                c.execute("UPDATE dq_rules SET dimension = ? WHERE id = ?",
                          (dimensions.infer(json.loads(r["check_json"] or "{}")), r["id"]))
        return len(rows)

    def delete_rule(self, rule_id: int) -> bool:
        with self.db.connect() as c:
            return c.execute("DELETE FROM dq_rules WHERE id = ?", (rule_id,)).rowcount > 0

    def set_status_all(self, source_id: int, full_name: str, old: str, new: str, by: Optional[str]) -> int:
        with self.db.connect() as c:
            return c.execute(
                "UPDATE dq_rules SET status = ?, updated_by = ?, updated_at = ? "
                "WHERE source_system_id = ? AND table_full_name = ? AND status = ?",
                (new, by, utcnow(), source_id, full_name, old)).rowcount

    # ------------------------------------------------------------------- runs
    def create_run(self, source_id: int, full_name: str, kind: str, external_id: str, run_url: Optional[str],
                   by: Optional[str]) -> dict:
        with self.db.connect() as c:
            run_id = c.insert("dq_runs", {
                "source_system_id": source_id, "table_full_name": full_name, "kind": kind, "status": "running",
                "external_id": external_id, "run_url": run_url, "started_by": by, "started_at": utcnow()})
        return self.get_run(run_id)

    def get_run(self, run_id: int) -> Optional[dict]:
        with self.db.connect() as c:
            row = c.row("SELECT * FROM dq_runs WHERE id = ?", (run_id,))
        return _run(row) if row else None

    def runs(self, source_id: int, full_name: str, limit: int = 20) -> list[dict]:
        with self.db.connect() as c:
            return [_run(r) for r in c.rows(
                f"SELECT * FROM dq_runs WHERE source_system_id = ? AND table_full_name = ? AND kind <> 'pipeline' "
                f"ORDER BY id DESC {c.limit}", (source_id, full_name, limit))]

    def pipeline_runs(self, source_id: int, full_name: str, limit: int = 20) -> list[dict]:
        """Runs of the checks inside a pipeline, newest first."""
        with self.db.connect() as c:
            return [_run(r) for r in c.rows(
                f"SELECT * FROM dq_runs WHERE source_system_id = ? AND table_full_name = ? AND kind = 'pipeline' "
                f"ORDER BY finished_at DESC, id DESC {c.limit}", (source_id, full_name, limit))]

    def add_pipeline_run(self, source_id: int, full_name: str, run_key: str, finished_at: str, by: Optional[str],
                         values: dict) -> bool:
        """Keep one pipeline run. False when it's already here (the same run can be picked up twice)."""
        with self.db.connect() as c:
            if c.row("SELECT id FROM dq_runs WHERE source_system_id = ? AND table_full_name = ? AND kind = 'pipeline' "
                     "AND external_id = ?", (source_id, full_name, run_key)):
                return False
            c.insert("dq_runs", {
                "source_system_id": source_id, "table_full_name": full_name, "kind": "pipeline", "status": "success",
                "external_id": run_key, "started_by": by, "started_at": finished_at, "finished_at": finished_at,
                "rows_checked": values["rows_checked"], "rows_failed": values["rows_failed"],
                "rows_warned": values["rows_warned"], "score": values["score"],
                "result_json": json.dumps(values["result"], default=str)})
        return True

    def running(self, source_id: int, full_name: str, kind: str) -> Optional[dict]:
        with self.db.connect() as c:
            row = c.row("SELECT * FROM dq_runs WHERE source_system_id = ? AND table_full_name = ? AND kind = ? "
                        "AND status = 'running'", (source_id, full_name, kind))
        return _run(row) if row else None

    def all_running(self) -> list[dict]:
        with self.db.connect() as c:
            return [_run(r) for r in c.rows("SELECT * FROM dq_runs WHERE status = 'running' ORDER BY id")]

    def finish_run(self, run_id: int, status: str, message: Optional[str] = None, rows_checked: Optional[int] = None,
                   rows_failed: Optional[int] = None, rows_warned: Optional[int] = None, score: Optional[float] = None,
                   result: Any = None, run_url: Optional[str] = None) -> dict:
        dims = (result or {}).get("dimensions") if isinstance(result, dict) else None
        compact = {k: v["rows_failed"] for k, v in (dims or {}).items() if v.get("rows_failed") is not None}
        with self.db.connect() as c:
            c.execute(
                "UPDATE dq_runs SET status = ?, message = ?, rows_checked = ?, rows_failed = ?, rows_warned = ?, "
                "score = ?, result_json = ?, dimensions_json = ?, finished_at = ?, run_url = COALESCE(?, run_url) WHERE id = ?",
                (status, message, rows_checked, rows_failed, rows_warned, score,
                 None if result is None else json.dumps(result, default=str),
                 json.dumps(compact) if compact else None, utcnow(), run_url, run_id))
        return self.get_run(run_id)

    def score_history(self, per_table: int = 8) -> list[dict]:
        """The last `per_table` successful check runs of every table, newest first."""
        with self.db.connect() as c:
            return c.rows(
                "SELECT source_system_id, table_full_name, score, rows_checked, rows_failed, dimensions_json, finished_at FROM ("
                "  SELECT r.*, ROW_NUMBER() OVER (PARTITION BY source_system_id, table_full_name ORDER BY id DESC) AS n"
                "  FROM dq_runs r WHERE kind = 'check' AND status = 'success') x "
                "WHERE n <= ? ORDER BY source_system_id, table_full_name, n", (per_table,))

    def latest_profiles(self) -> list[dict]:
        """When each table was last profiled successfully: one row per table."""
        with self.db.connect() as c:
            return c.rows("SELECT source_system_id, table_full_name, MAX(finished_at) AS profiled_at FROM dq_runs "
                          "WHERE kind = 'profile' AND status = 'success' GROUP BY source_system_id, table_full_name")

    def running_kinds(self) -> list[dict]:
        """What's running now, per table: one row per table and kind (profile, check)."""
        with self.db.connect() as c:
            return c.rows("SELECT DISTINCT source_system_id, table_full_name, kind FROM dq_runs WHERE status = 'running'")

    def rule_counts(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(
                "SELECT source_system_id, table_full_name, "
                "SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active, "
                "SUM(CASE WHEN status = 'suggested' THEN 1 ELSE 0 END) AS suggested "
                "FROM dq_rules GROUP BY source_system_id, table_full_name")

    # -------------------------------------------------------------- schedules
    def schedule(self, source_id: int, full_name: str) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT cadence, next_run_at, updated_by, updated_at FROM dq_schedules "
                         "WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))

    def set_schedule(self, source_id: int, full_name: str, cadence: Optional[str], next_run_at: Optional[str],
                     by: Optional[str]) -> None:
        """cadence None = no schedule."""
        with self.db.connect() as c:
            c.execute("DELETE FROM dq_schedules WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))
            if cadence:
                c.insert("dq_schedules", {"source_system_id": source_id, "table_full_name": full_name, "cadence": cadence,
                                          "next_run_at": next_run_at, "updated_by": by, "updated_at": utcnow()})

    OPTION_DEFAULTS = {"keep_samples": True, "show_text": False, "quarantine_table": None, "results_table": None,
                       "updated_by": None, "updated_at": None}

    def options(self, source_id: int, full_name: str) -> dict:
        """What a check run keeps of the failing rows. Not set yet = keep a masked sample, write nothing."""
        with self.db.connect() as c:
            row = c.row("SELECT keep_samples, show_text, quarantine_table, results_table, updated_by, updated_at FROM dq_table_options "
                        "WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))
        if not row:
            return dict(self.OPTION_DEFAULTS)
        return {**row, "keep_samples": bool(row["keep_samples"]), "show_text": bool(row["show_text"])}

    def set_options(self, source_id: int, full_name: str, options: dict, by: Optional[str]) -> dict:
        with self.db.connect() as c:
            c.execute("DELETE FROM dq_table_options WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))
            c.insert("dq_table_options", {"source_system_id": source_id, "table_full_name": full_name,
                                          "keep_samples": int(bool(options["keep_samples"])), "show_text": int(bool(options["show_text"])),
                                          "quarantine_table": options.get("quarantine_table") or None,
                                          "results_table": options.get("results_table") or None,
                                          "updated_by": by, "updated_at": utcnow()})
        return self.options(source_id, full_name)

    def due_schedules(self, now: str) -> list[dict]:
        with self.db.connect() as c:
            return c.rows("SELECT * FROM dq_schedules WHERE next_run_at <= ? ORDER BY next_run_at", (now,))

    def next_schedule_at(self) -> Optional[str]:
        with self.db.connect() as c:
            row = c.row("SELECT MIN(next_run_at) AS t FROM dq_schedules")
        return row["t"] if row else None

    def move_schedule(self, schedule_id: int, next_run_at: str) -> None:
        with self.db.connect() as c:
            c.execute("UPDATE dq_schedules SET next_run_at = ? WHERE id = ?", (next_run_at, schedule_id))

    # ------------------------------------------------------------- table stats
    def save_stats(self, source_id: int, full_name: str, stats: dict) -> None:
        """Size, files, rows and last data change of one table (replaces what was there)."""
        with self.db.connect() as c:
            c.execute("DELETE FROM dq_table_stats WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))
            c.insert("dq_table_stats", {
                "source_system_id": source_id, "table_full_name": full_name,
                "size_bytes": stats.get("size_bytes"), "num_files": stats.get("num_files"),
                "row_count": stats.get("rows"), "last_modified": stats.get("last_modified"), "checked_at": utcnow()})

    def all_stats(self) -> list[dict]:
        with self.db.connect() as c:
            return c.rows("SELECT * FROM dq_table_stats")

    def stats(self, source_id: int, full_name: str) -> Optional[dict]:
        with self.db.connect() as c:
            return c.row("SELECT size_bytes, num_files, row_count, last_modified, checked_at FROM dq_table_stats "
                         "WHERE source_system_id = ? AND table_full_name = ?", (source_id, full_name))

    def tables_in_schema(self, source_id: int, container: str, schema: str) -> list[str]:
        with self.db.connect() as c:
            return [r["full_name"] for r in c.rows(
                "SELECT full_name FROM table_metadata WHERE status = 'current' AND source_system_id = ? "
                "AND container = ? AND schema_name = ? ORDER BY full_name", (source_id, container, schema))]

    def recent_runs(self, kind: str, limit: int = 20) -> list[dict]:
        with self.db.connect() as c:
            return [_run(r) for r in c.rows(
                f"SELECT * FROM dq_runs WHERE kind = ? ORDER BY id DESC {c.limit}", (kind, limit))]

    def failed_latest(self, since: str) -> list[dict]:
        """Runs that failed since `since` and are still the latest of their kind for their table."""
        with self.db.connect() as c:
            return [_run(r) for r in c.rows(
                "SELECT r.* FROM dq_runs r WHERE r.status = 'failed' AND r.finished_at >= ? AND r.kind <> 'details' "
                "AND NOT EXISTS (SELECT 1 FROM dq_runs n WHERE n.source_system_id = r.source_system_id "
                "AND n.table_full_name = r.table_full_name AND n.kind = r.kind AND n.id > r.id)", (since,))]

    def columns_of(self, full_name: str) -> list[dict]:
        with self.db.connect() as c:
            return c.rows(
                "SELECT col.column_name, col.data_type, col.nullable FROM column_metadata col "
                "JOIN table_metadata t ON t.id = col.table_id WHERE t.full_name = ? AND t.status = 'current' "
                "ORDER BY col.position", (full_name,))

    def current_table_ids(self) -> dict[tuple[int, str], int]:
        """(source id, full name) -> today's table_metadata id, to link scores to the tables people open."""
        with self.db.connect() as c:
            return {(r["source_system_id"], r["full_name"]): r["id"] for r in c.rows(
                "SELECT id, source_system_id, full_name FROM table_metadata WHERE status = 'current'")}


def _name_for(check: dict) -> str:
    inner = check.get("check") or {}
    args = inner.get("arguments") or {}
    col = args.get("column") or args.get("col_name") or "_".join(map(str, args.get("columns") or [])) or "table"
    return f"{col}_{inner.get('function') or 'check'}"
