"""
Data quality service: who may do what, and the run life cycle.

  suggest checks  start a DQX profile of the table -> its checks arrive as 'suggested'
  accept / edit   a steward turns suggestions on (active), changes the level or the limits, or drops them
  run checks      start a DQX run of the active checks -> the score (% of rows with no errors) and, per check,
                  how many rows broke it

Runs take minutes, so starting one only records it. Each time the page asks for a table or a run, any run
still going is checked with Databricks once and finished when it's done (no background worker needed).
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from app.dq import dimensions
from app.core.audit import no_audit
from app.core.database import atomic
from app.core.auth import User, can, require
from app.core.errors import BadRequest, Conflict, NotFound, Unavailable
from app.dq.repository import DqRepository

log = logging.getLogger("dq")

FUNCTIONS_NEEDING_A_COLUMN = {"is_not_null", "is_not_empty", "is_not_null_and_not_empty", "is_in_range",
                              "is_not_in_range", "is_in_list", "is_not_null_and_is_in_list", "is_not_in_future",
                              "is_not_in_near_future", "is_valid_date", "is_valid_timestamp", "regex_match",
                              "is_unique", "is_not_less_than", "is_not_greater_than", "is_older_than_n_days"}
LEVELS = ("error", "warn")

# Checks a person can add, in plain terms -> (dimension, DQX function). "rule" takes the dimension the person picks.
# Timeliness and consistency use DQX's sql_expression (a condition every row must meet), so they work on any
# DQX version; the condition is built here from checked column names, never pasted text.
KINDS = {
    "filled": ("completeness", "is_not_null_and_not_empty"),
    "unique": ("uniqueness", "is_unique"),
    "one_of": ("validity", "is_in_list"),
    "between": ("validity", "is_in_range"),
    "pattern": ("validity", "regex_match"),
    "recent": ("timeliness", "sql_expression"),
    "compare": ("consistency", "sql_expression"),
    "rule": (None, "sql_expression"),
    # custom rules: two or more conditions joined into one, and checks against another table (any schema)
    "combine": (None, "sql_expression"),
    "match": (None, None),                 # built below: keys exist / row counts match / totals match
}
# Conditions that can be joined into one combined rule: each is true or false for a single row.
ROW_KINDS = ("filled", "one_of", "between", "pattern", "recent", "compare")
# Checks against another table. The notebook runs them itself (DQX has no version-independent way):
# keys become a row-level DQX check after a join; counts and totals are table-wide, like DQX's dataset checks:
# when one fails at the error level, every row counts as failing.
MATCH = {
    "keys": ("consistency", "catos_keys_exist"),
    "rows": ("completeness", "catos_rows_match"),
    "totals": ("accuracy", "catos_totals_match"),
    # one row-level rule over both tables: join on the key, then conditions comparing a column here with a column
    # there (its value, or its sum / count / min / max per key when the other table has many rows per key)
    "condition": ("consistency", "catos_cross_condition"),
}
AGGREGATES = {"value": "", "sum": "sum of ", "count": "count of ", "min": "lowest ", "max": "highest "}
_NUMERIC = ("int", "long", "short", "byte", "decimal", "double", "float", "numeric", "number")
CATOS_FUNCTIONS = {f for _, f in MATCH.values()}
TABLE_WIDE = {"catos_rows_match", "catos_totals_match"}
OPERATORS = {"<": "is before / less than", "<=": "is at most", "=": "equals", ">=": "is at least",
             ">": "is after / greater than", "<>": "differs from"}
SCHEDULES = {"daily": timedelta(days=1), "weekly": timedelta(weeks=1)}
SAMPLE_ROWS = 100            # failing rows a check run brings back to show in CatOS
_PART = r"[A-Za-z0-9_]+"
STATUSES = ("suggested", "active", "off")



# Databricks' own words for common failures -> what it means for the person reading, and what to do
_REASONS = [
    (r"table or view not found|TABLE_OR_VIEW_NOT_FOUND",
     "Databricks couldn't find this table. It may have been renamed or dropped, or CatOS can't see it."),
    (r"PERMISSION_DENIED|Insufficient privileges|does not have .*privilege|not authori[sz]ed|\b403\b",
     "CatOS isn't allowed to do this in Databricks yet. A workspace admin needs to give its service principal access."),
    (r"auth is not configured|Key Vault|secret",
     "CatOS can't sign in to Databricks yet: its access to the key vault is still being set up."),
    (r"timed? ?out|TIMEOUT|deadline exceeded",
     "Databricks took too long to answer. Try again in a few minutes."),
    (r"(cluster|warehouse|compute).{0,40}(terminated|stopped|not running|unavailable)",
     "The Databricks compute was stopped or unavailable. Try again once it's running."),
]


def plain_reason(message: str) -> str:
    """A run's failure in plain words, or "" when it's not one we recognise (then the raw message is shown)."""
    import re
    for pattern, text in _REASONS:
        if re.search(pattern, message or "", re.IGNORECASE):
            return text
    return ""


def pipeline_code(table: str, quarantine: str, results: str, checks: list[dict]) -> str:
    """Python for the pipeline that writes `table`: apply the checks, split the rows, save the counts for CatOS."""
    text = json.dumps(checks, indent=2)
    literal = repr(text) if "'''" in text else f"r'''{text}'''"
    return f"""# DQ in motion: CatOS's checks for {table}, applied while the pipeline writes.
# Good rows go to the table, failing rows to the quarantine table, and the counts to CatOS.
# A row that only raises a warning goes to both: it is kept, and noted.
import json, uuid
from datetime import datetime, timezone
from databricks.sdk import WorkspaceClient
from databricks.labs.dqx.engine import DQEngine
from pyspark.sql import functions as F

TABLE = "{table}"
QUARANTINE = "{quarantine}"
RESULTS = "{results}"      # CatOS reads the result of each run from here; empty = don't save it
PIPELINE = "my pipeline"   # the name CatOS shows
CHECKS = json.loads({literal})   # from CatOS; copy again after changing checks
dq = DQEngine(WorkspaceClient())


def check_and_write(df, batch_id=None):
    checked = dq.apply_checks_by_metadata(df, CHECKS)
    dq.get_valid(checked).write.mode("append").saveAsTable(TABLE)
    dq.get_invalid(checked).write.mode("append").saveAsTable(QUARANTINE)
    try:
        report(checked)
    except Exception as exc:      # a problem with the report never stops the pipeline
        print(f"Couldn't save the result for CatOS: {{exc}}")


def report(checked):
    # counts only: no data values are saved
    if not RESULTS:
        return
    err = next((c for c in ("_errors", "_error") if c in checked.columns), None)
    warn = next((c for c in ("_warnings", "_warning") if c in checked.columns), None)
    bad = lambda c: F.coalesce(F.size(F.col(c)) > 0, F.lit(False)) if c else F.lit(False)
    hits = lambda c, name: F.exists(F.col(c), lambda e: e["name"] == name) if c else F.lit(False)
    count = lambda cond: F.sum(F.when(cond, 1).otherwise(0))
    n = checked.agg(F.count(F.lit(1)).alias("rows"), count(bad(err)).alias("failed"), count(bad(warn)).alias("warned"),
                    *[count(hits(warn if c["criticality"] == "warn" else err, c["name"])).alias(f"c{{i}}")
                      for i, c in enumerate(CHECKS)]).first()
    result = {{"pipeline": PIPELINE, "rows": n["rows"] or 0, "rows_failed": n["failed"] or 0, "rows_warned": n["warned"] or 0,
              "checks": [{{"name": c["name"], "criticality": c["criticality"], "rows": n[f"c{{i}}"] or 0}} for i, c in enumerate(CHECKS)]}}
    row = [(str(uuid.uuid4()), TABLE, datetime.now(timezone.utc), json.dumps(result))]
    spark.createDataFrame(row, "run_key string, table_name string, finished_at timestamp, result string") \\
         .write.mode("append").saveAsTable(RESULTS)


# df = the rows your pipeline is about to write
check_and_write(df)
# streaming instead:  df.writeStream.foreachBatch(check_and_write).option("checkpointLocation", "...").start()
"""


class DqService:
    audit = staticmethod(no_audit)     # build_context points this at the shared audit log

    def __init__(self, repo: DqRepository, catalog, runner_for: Callable[[str], object],
                 source_type_of: Callable[[int], str], grace_seconds: int = 4200):
        self.repo = repo
        self.catalog = catalog            # the catalog service: tables, their products (for steward scope)
        self.runner_for = runner_for      # source type -> runner (raises Unavailable / BadRequest if none)
        self.source_type_of = source_type_of  # source id -> unity, fake, snowflake...
        self.on_schedule_change: Optional[Callable[[], None]] = None   # wakes the scheduler
        self.grace_seconds = grace_seconds  # a run still 'running' after this is marked failed

    # ------------------------------------------------------------- helpers
    def _table(self, user: User, table_id: int) -> dict:
        return self.catalog.get_table(user, table_id)     # checks catalog.view, raises NotFound

    @staticmethod
    def _products(table: dict) -> list[int]:
        return [p["id"] for p in table.get("data_products") or []]

    def _require_manage(self, user: User, table: dict) -> None:
        require(user, "dq.manage", self._products(table))

    def _runner(self, source_type: str):
        return self.runner_for(source_type)

    def _setup(self, source_type: str) -> dict:
        """Can DQX run on this table's source, and on what compute? Said plainly for the page."""
        try:
            runner = self._runner(source_type)
            return {"ready": True, "problem": None, "compute": getattr(runner, "compute", None)}
        except (Unavailable, BadRequest) as exc:
            return {"ready": False, "problem": exc.message if hasattr(exc, "message") else str(exc), "compute": None}

    # ---------------------------------------------------------------- reads
    def table_view(self, user: User, table_id: int) -> dict:
        table = self._table(user, table_id)
        key = (table["source_system_id"], table["full_name"])
        runs = [self._refresh(r, table["source_type"]) for r in self.repo.runs(*key)]
        last_check = next((r for r in runs if r["kind"] == "check" and r["status"] == "success"), None)
        manage = can(user, "dq.manage", self._products(table))
        for r in runs:            # failing rows: only the latest run's, and real text values only for people who manage quality
            res = r.get("result") or {}
            if "samples" in res and (r is not last_check or (not res["samples"].get("masked", True) and not manage)):
                r["result"] = {**res, "samples": None, "samples_hidden": r is last_check}
        last_profile = next((r for r in runs if r["kind"] == "profile" and r["status"] == "success"
                             and (r["result"] or {}).get("profile")), None)
        return {
            "table_id": table["id"], "full_name": table["full_name"],
            "can_manage": manage,
            "schedule": self.repo.schedule(*key),
            "error_records": self.repo.options(*key),
            "pipeline": self._pipeline_view(key),
            "stats": self.repo.stats(*key),
            "profile": {**last_profile["result"]["profile"], "profiled_at": last_profile["finished_at"]} if last_profile else None,
            "setup": self._setup(table["source_type"]),
            "rules": self.repo.rules(*key),
            "runs": runs,
            "score": last_check["score"] if last_check else None,
            "dimensions": self._dimension_view(last_check, self.repo.rules(*key)),
            "history": [r["score"] for r in runs if r["kind"] == "check" and r["status"] == "success"
                        and r["score"] is not None][:8][::-1],
        }

    def _pipeline_view(self, key: tuple[int, str]) -> dict:
        """What the checks found inside the pipeline that writes this table: the last runs, newest first."""
        runs = self.repo.pipeline_runs(*key)
        return {"results_table": self.repo.options(*key)["results_table"],
                "runs": [{k: r[k] for k in ("id", "finished_at", "started_by", "rows_checked", "rows_failed", "rows_warned",
                                            "score")} | {"checks": (r.get("result") or {}).get("checks") or []} for r in runs]}

    @staticmethod
    def _dimension_view(run: Optional[dict], rules: list[dict]) -> list[dict]:
        """The six dimensions for the table page: each one's score from the latest check run, and how many
        checks it has now. Runs from before dimensions existed are scored from their per-check counts."""
        result = (run or {}).get("result") or {}
        scored = result.get("dimensions")
        if run and not scored:
            dim_of = {r["name"]: r.get("dimension") for r in rules}
            checks = [{**c, "dimension": c.get("dimension") or dim_of.get(c.get("name")) or "validity"}
                      for c in result.get("checks") or []]
            scored = dimensions.scores(int(run.get("rows_checked") or 0), checks)
        out = []
        for key, info in dimensions.DIMENSIONS.items():
            s = (scored or {}).get(key) or {}
            out.append({"key": key, **info, "score": s.get("score"), "rows_failed": s.get("rows_failed"),
                        "exact": s.get("exact", True), "warn_rows": s.get("warn_rows", 0),
                        "checks_in_run": s.get("checks", 0),
                        "active_checks": sum(1 for r in rules if r["status"] == "active" and r.get("dimension") == key)})
        return out

    def get_run(self, user: User, run_id: int) -> dict:
        require(user, "catalog.view")
        run = self.repo.get_run(run_id)
        if not run:
            raise NotFound(f"Data quality run {run_id} not found")
        return self._refresh(run, None)

    def scores(self, user: User) -> dict:
        """{table id: {score, history (oldest first), checked_at}} for today's tables that have been checked."""
        require(user, "catalog.view")
        ids = self.repo.current_table_ids()
        out: dict[str, dict] = {}     # JSON object keys are text, so the ids are text here too
        for r in self.repo.score_history():
            table_id = ids.get((r["source_system_id"], r["table_full_name"]))
            if table_id is None:
                continue
            entry = out.setdefault(str(table_id), {"score": r["score"], "checked_at": r["finished_at"], "history": []})
            if r["score"] is not None:
                entry["history"].insert(0, r["score"])
        return out

    def overview(self, user: User) -> list[dict]:
        """Every table that has checks or runs: its latest score and how many checks are on or waiting."""
        require(user, "catalog.view")
        for run in self.repo.all_running():
            self._refresh(run, None)
        ids = self.repo.current_table_ids()
        rows: dict[tuple, dict] = {}
        for r in self.repo.rule_counts():
            key = (r["source_system_id"], r["table_full_name"])
            rows[key] = {"active": int(r["active"] or 0), "suggested": int(r["suggested"] or 0)}
        scores: dict[tuple, dict] = {}
        for r in self.repo.score_history():
            key = (r["source_system_id"], r["table_full_name"])
            s = scores.setdefault(key, {"score": r["score"], "checked_at": r["finished_at"], "rows_checked": r["rows_checked"],
                                        "rows_failed": r["rows_failed"], "history": []})
            if r["score"] is not None:
                s["history"].insert(0, r["score"])
        out = []
        for key in set(rows) | set(scores):
            counts = rows.get(key, {"active": 0, "suggested": 0})
            s = scores.get(key, {})
            out.append({"table_id": ids.get(key), "source_system_id": key[0], "full_name": key[1], **counts,
                        "score": s.get("score"), "checked_at": s.get("checked_at"), "rows_checked": s.get("rows_checked"),
                        "rows_failed": s.get("rows_failed"), "history": s.get("history", [])})
        # worst first, never-checked after, then by name
        out.sort(key=lambda r: (r["score"] is None, r["score"] if r["score"] is not None else 0, r["full_name"]))
        return out

    # --------------------------------------------------------------- writes
    def suggest(self, user: User, table_id: int) -> dict:
        table = self._table(user, table_id)
        self._require_manage(user, table)
        if self.repo.running(table["source_system_id"], table["full_name"], "profile"):
            raise Conflict("DQX is already suggesting checks for this table. Wait for it to finish.")
        runner = self._runner(table["source_type"])
        external_id, url = runner.start("profile", table["full_name"])
        run = self.repo.create_run(table["source_system_id"], table["full_name"], "profile", external_id, url, user.email)
        self.audit(user, "dq.suggest", "table", table_id, table["full_name"], {"run_id": run["id"]})
        return run

    def run_checks(self, user: User, table_id: int) -> dict:
        table = self._table(user, table_id)
        self._require_manage(user, table)
        run = self._start_checks(table["source_system_id"], table["full_name"], table["source_type"], user.email)
        self.audit(user, "dq.run", "table", table_id, table["full_name"], {"run_id": run["id"]})
        return run

    def _start_checks(self, source_id: int, full_name: str, source_type: str, by: Optional[str]) -> dict:
        if self.repo.running(source_id, full_name, "check"):
            raise Conflict("Checks are already running on this table. Wait for them to finish.")
        active = [r for r in self.repo.rules(source_id, full_name) if r["status"] == "active"]
        if not active:
            raise BadRequest("Turn on at least one check first. Ask DQX to suggest some if the table has none.")
        checks = [{**r["check"], "name": r["name"], "criticality": r["criticality"]} for r in active]
        by_dim: dict[str, list[int]] = {}
        for i, r in enumerate(active):
            by_dim.setdefault(r.get("dimension") or dimensions.infer(r["check"]), []).append(i)
        opts = self.repo.options(source_id, full_name)
        extra = {"samples": SAMPLE_ROWS if opts["keep_samples"] else 0, "show_text": opts["show_text"],
                 "quarantine": opts["quarantine_table"] or "", **self._pipeline_extra(source_id, full_name, opts)}
        external_id, url = self._runner(source_type).start("check", full_name, checks, by_dim, extra)
        return self.repo.create_run(source_id, full_name, "check", external_id, url, by)

    # ------------------------------------------------------------ error records
    @atomic
    def set_options(self, user: User, table_id: int, body: dict) -> dict:
        """What the next check runs keep of the failing rows: a sample shown in CatOS (text masked unless switched
        on) and, optionally, every failing row written to a table in Databricks."""
        table = self._table(user, table_id)
        self._require_manage(user, table)
        key = (table["source_system_id"], table["full_name"])
        before = self.repo.options(*key)
        target = self._table_name(body.get("quarantine_table"), "failing rows")
        if target and target.lower() == table["full_name"].lower():
            raise BadRequest("Failing rows can't go into the table being checked. Pick another table name.")
        new = {"keep_samples": bool(body.get("keep_samples", before["keep_samples"])),
               "show_text": bool(body.get("show_text", before["show_text"])), "quarantine_table": target,
               "results_table": before["results_table"]}
        if new["show_text"] and not new["keep_samples"]:
            new["show_text"] = False
        saved = self.repo.set_options(*key, new, user.email)
        changed = {k: {"from": before[k], "to": new[k]} for k in new if before[k] != new[k]}
        if changed:
            self.audit(user, "dq.error_records", "table", table_id, table["full_name"], changed)
        return saved

    # ------------------------------------------------------------ DQ in motion
    def _pipeline_extra(self, source_id: int, full_name: str, opts: dict) -> dict:
        """Which pipeline results a run should bring back: the results table, and the newest one CatOS has."""
        if not opts.get("results_table"):
            return {}
        last = self.repo.pipeline_runs(source_id, full_name, 1)
        return {"results_table": opts["results_table"], "results_since": last[0]["finished_at"] if last else ""}

    def pipeline(self, user: User, table_id: int) -> dict:
        """The table's active checks as DQX metadata, plus code that applies them inside a pipeline while data is
        written (valid rows on, failing rows to a quarantine table, the counts to the results table CatOS reads).
        Checks against another table are CatOS's own and run only from CatOS, so they're listed apart."""
        table = self._table(user, table_id)
        key = (table["source_system_id"], table["full_name"])
        active = [r for r in self.repo.rules(*key) if r["status"] == "active"]
        usable = [r for r in active if (r["check"].get("check") or {}).get("function") not in CATOS_FUNCTIONS]
        checks = [{**r["check"], "name": r["name"], "criticality": r["criticality"]} for r in usable]
        opts = self.repo.options(*key)
        quarantine = opts["quarantine_table"] or f"{table['full_name']}_quarantine"
        return {"table": table["full_name"], "checks": checks, "count": len(checks),
                "results_table": opts["results_table"], "can_manage": can(user, "dq.manage", self._products(table)),
                "snippet": pipeline_code(table["full_name"], quarantine, opts["results_table"] or "", checks),
                "skipped": [r["name"] for r in active if r not in usable]}

    @atomic
    def set_results_table(self, user: User, table_id: int, name: Optional[str]) -> dict:
        """Where this table's pipeline saves each run's result for CatOS to pick up (empty = nowhere)."""
        table = self._table(user, table_id)
        self._require_manage(user, table)
        key = (table["source_system_id"], table["full_name"])
        before = self.repo.options(*key)
        target = self._table_name(name, "pipeline results")
        if target and target.lower() in (table["full_name"].lower(), (before["quarantine_table"] or "").lower()):
            raise BadRequest("Pipeline results need a table of their own. Pick another name.")
        if target != before["results_table"]:
            self.repo.set_options(*key, {**before, "results_table": target}, user.email)
            self.audit(user, "dq.pipeline_results", "table", table_id, table["full_name"],
                       {"from": before["results_table"] or "nowhere", "to": target or "nowhere"})
        return self.pipeline(user, table_id)

    @staticmethod
    def _table_name(name: Optional[str], what: str) -> Optional[str]:
        import re
        target = (name or "").strip() or None
        if target and not re.fullmatch(rf"{_PART}\.{_PART}\.{_PART}", target):
            raise BadRequest(f"Write the table for {what} as catalog.schema.table, using letters, digits and _ only.")
        return target

    def collect(self, user: User, table_id: int) -> dict:
        """Pick up the results this table's pipeline has saved since last time (one short Databricks run)."""
        table = self._table(user, table_id)
        self._require_manage(user, table)
        key = (table["source_system_id"], table["full_name"])
        opts = self.repo.options(*key)
        if not opts["results_table"]:
            raise BadRequest("Say where the pipeline saves its results first, under Check in motion.")
        if self.repo.running(*key, "collect"):
            raise BadRequest("CatOS is already getting this table's pipeline results.")
        active = [{"name": r["name"], "criticality": r["criticality"]} for r in self.repo.rules(*key) if r["status"] == "active"
                  and (r["check"].get("check") or {}).get("function") not in CATOS_FUNCTIONS]
        external_id, url = self._runner(table["source_type"]).start(
            "collect", table["full_name"], active, None, self._pipeline_extra(*key, opts))
        return self.repo.create_run(*key, "collect", external_id, url, user.email)

    def _keep_pipeline_runs(self, run: dict, found) -> int:
        """Save the pipeline results a run brought back. Each one is checked first: it was written outside CatOS."""
        kept = 0
        for item in (found or [])[:50] if isinstance(found, list) else []:
            try:
                result, at = item["result"], datetime.fromisoformat(str(item["finished_at"]).replace("Z", "+00:00"))
                at = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
                result = json.loads(result) if isinstance(result, str) else result
                rows = max(0, int(result.get("rows") or 0))
                clean = {"rows": rows, "rows_failed": min(max(0, int(result.get("rows_failed") or 0)), rows),
                         "rows_warned": min(max(0, int(result.get("rows_warned") or 0)), rows),
                         "checks": [{"name": str(c["name"])[:255], "criticality": "warn" if c.get("criticality") == "warn" else "error",
                                     "rows": min(max(0, int(c.get("rows") or 0)), rows)} for c in (result.get("checks") or [])[:200]]}
                by = str(result.get("pipeline") or "pipeline")[:200]
                kept += self.repo.add_pipeline_run(run["source_system_id"], run["table_full_name"], str(item["run_key"])[:200],
                                                   at.isoformat(timespec="seconds"), by, self._scored(run, clean))
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                log.warning("Skipped a pipeline result for %s that CatOS can't read: %s", run["table_full_name"], exc)
        return kept

    # ------------------------------------------------------------ schedules
    @atomic
    def set_schedule(self, user: User, table_id: int, cadence: Optional[str]) -> Optional[dict]:
        """Run the table's checks by themselves: 'daily', 'weekly', or None to stop."""
        table = self._table(user, table_id)
        self._require_manage(user, table)
        if cadence is not None and cadence not in SCHEDULES:
            raise BadRequest("Choose daily, weekly, or no schedule.")
        key = (table["source_system_id"], table["full_name"])
        if cadence and not any(r["status"] == "active" for r in self.repo.rules(*key)):
            raise BadRequest("Turn on at least one check before scheduling runs.")
        first = (datetime.now(timezone.utc) + SCHEDULES[cadence]).isoformat(timespec="seconds") if cadence else None
        before = (self.repo.schedule(*key) or {}).get("cadence")
        self.repo.set_schedule(*key, cadence, first, user.email)
        if self.on_schedule_change:
            self.on_schedule_change()
        if before != cadence:
            self.audit(user, "dq.schedule", "table", table_id, table["full_name"],
                       {"from": before or "never", "to": cadence or "never"})
        return self.repo.schedule(*key)

    def run_due(self, now: Optional[datetime] = None) -> list[int]:
        """Start the scheduled check runs that are due. Called by the scheduler; returns the new run ids."""
        now = now or datetime.now(timezone.utc)
        started = []
        for sched in self.repo.due_schedules(now.isoformat(timespec="seconds")):
            # move it first, so a failing table can't be retried in a tight loop
            self.repo.move_schedule(sched["id"], (now + SCHEDULES.get(sched["cadence"], SCHEDULES["daily"])).isoformat(timespec="seconds"))
            try:
                run = self._start_checks(sched["source_system_id"], sched["table_full_name"],
                                         self.source_type_of(sched["source_system_id"]), "schedule")
                started.append(run["id"])
            except Exception as exc:     # no active checks, already running, Databricks down: try next time
                log.warning("Scheduled DQX run for %s skipped: %s", sched["table_full_name"], exc)
        return started

    def finish_running(self) -> int:
        """Ask Databricks about every run still going (so scheduled runs finish with nobody watching)."""
        still = 0
        for run in self.repo.all_running():
            still += self._refresh(run, None)["status"] == "running"
        return still

    @atomic
    def update_rule(self, user: User, rule_id: int, changes: dict) -> dict:
        rule = self._rule_for_manage(user, rule_id)
        if changes.get("criticality") is not None and changes["criticality"] not in LEVELS:
            raise BadRequest("Level must be 'error' or 'warn'.")
        if changes.get("status") is not None and changes["status"] not in STATUSES:
            raise BadRequest("Status must be suggested, active or off.")
        if changes.get("name") is not None and not changes["name"].strip():
            raise BadRequest("Give the check a name.")
        if changes.get("dimension") is not None and not dimensions.valid(changes["dimension"]):
            raise BadRequest("The dimension must be one of: " + ", ".join(dimensions.DIMENSIONS))
        if changes.get("arguments") is not None:
            if not isinstance(changes["arguments"], dict):
                raise BadRequest("Arguments must be a JSON object, like {\"column\": \"quantity\", \"min_limit\": 1}.")
            check = dict(rule["check"])
            inner = dict(check.get("check") or {})
            if inner.get("function") in FUNCTIONS_NEEDING_A_COLUMN and not (
                    changes["arguments"].get("column") or changes["arguments"].get("col_name")
                    or changes["arguments"].get("columns")):
                raise BadRequest(f"{inner['function']} needs a column.")
            inner["arguments"] = changes["arguments"]
            check["check"] = inner
            changes = {**changes, "check": check, "origin": "edited"}
        if changes.get("name"):
            changes["name"] = changes["name"].strip()[:255]
        updated = self.repo.update_rule(rule_id, changes, user.email)
        self.audit(user, "dq.rule.update", "dq_rule", rule_id, f"{rule['table_full_name']}: {updated['name']}",
                   {k: v for k, v in changes.items() if k in ("name", "criticality", "status", "arguments", "dimension")})
        return updated

    @atomic
    def add_check(self, user: User, table_id: int, body: dict) -> dict:
        """A check a person writes (uniqueness, freshness, comparisons, own rules): on straight away."""
        table = self._table(user, table_id)
        self._require_manage(user, table)
        def ref(other_id) -> tuple[str, list[str]]:
            try:
                other = self._table(user, int(other_id))
            except (TypeError, ValueError):
                raise BadRequest("Pick the other table to compare with.") from None
            if other["source_system_id"] != table["source_system_id"]:
                raise BadRequest("The other table must come from the same Databricks workspace, so one run can read both.")
            if other["full_name"] == table["full_name"]:
                raise BadRequest("Pick a different table to compare with.")
            return other["full_name"], [c["column_name"] for c in other.get("columns") or []], \
                {c["column_name"]: (c.get("data_type") or "") for c in other.get("columns") or []}
        types = {c["column_name"]: (c.get("data_type") or "") for c in table.get("columns") or []}
        check, dimension = self.build_check(body, [c["column_name"] for c in table.get("columns") or []], ref, types)
        rule = self.repo.add_rule(table["source_system_id"], table["full_name"], check, dimension, user.email)
        if rule is None:
            raise Conflict("This table already has that check.")
        self.audit(user, "dq.rule.add", "dq_rule", rule["id"], f"{table['full_name']}: {rule['name']}",
                   {"kind": body.get("kind"), "dimension": dimension, "check": check["check"]})
        return rule

    @staticmethod
    def build_check(body: dict, table_columns: list[str],
                    ref: Optional[Callable[[Any], tuple]] = None, types: Optional[dict] = None) -> tuple[dict, str]:
        """Plain request -> (DQX check, dimension). Raises BadRequest with what to fix.
        ref(table id) -> (full name, columns, {column: type}) of the other table, for checks against another table.
        types: this table's {column: type}, when known (numbers only where a difference in % makes sense)."""
        kind = body.get("kind")
        if kind not in KINDS:
            raise BadRequest("Pick what to check: " + ", ".join(KINDS))
        dimension, function = KINDS[kind]
        level = body.get("criticality") or "error"
        if level not in LEVELS:
            raise BadRequest("Level must be 'error' or 'warn'.")
        known = set(table_columns)

        def col(key: str = "column", label: str = "a column", of: Optional[dict] = None, among: Optional[set] = None) -> str:
            name = ((of or body).get(key) or "").strip()
            if not name:
                raise BadRequest(f"Pick {label}.")
            if name not in (among if among is not None else known) or "`" in name:
                raise BadRequest(f"'{name}' isn't a column of {'that' if among is not None else 'this'} table.")
            return name

        def q(name: str) -> str:            # Spark SQL quoting; names were checked against the table above
            return f"`{name}`"

        if kind == "combine":
            parts = body.get("parts") or []
            join = (body.get("join") or "and").lower()
            if join not in ("and", "or"):
                raise BadRequest("Join the conditions with 'and' or 'or'.")
            if not isinstance(parts, list) or not 2 <= len(parts) <= 6:
                raise BadRequest("Combine two to six conditions.")
            built = [DqService.condition(p if isinstance(p, dict) else {}, known) for p in parts]
            glue = " AND " if join == "and" else " OR "
            expression = glue.join(f"({sql})" for sql, _, _ in built)
            words = (body.get("description") or "").strip() or f" {join} ".join(w for _, w, _ in built)
            dimension = body.get("dimension") or (built[0][2] if len({d for _, _, d in built}) == 1 else None)
            if not dimensions.valid(dimension):
                raise BadRequest("The conditions measure different things: pick which quality dimension this rule counts towards.")
            cols = [str(p.get("column")) for p in parts if isinstance(p, dict) and p.get("column")]
            args, base = {"expression": expression, "msg": words[:300]}, f"{'_'.join(dict.fromkeys(cols))}_{join}_rule"
        elif kind == "match":
            what = body.get("match")
            if what not in MATCH:
                raise BadRequest("Pick what to compare with the other table: keys, rows or totals.")
            if ref is None or not body.get("ref_table_id"):
                raise BadRequest("Pick the other table to compare with.")
            ref_name, ref_cols, *rest = ref(body.get("ref_table_id"))
            ref_types = rest[0] if rest else {}
            other = set(ref_cols)
            short = ref_name.split(".", 1)[-1]
            dimension, function = (body.get("dimension") if dimensions.valid(body.get("dimension")) else MATCH[what][0]), MATCH[what][1]
            tol = body.get("tolerance_pct") or 0
            if what in ("rows", "totals") and (not isinstance(tol, (int, float)) or isinstance(tol, bool) or not 0 <= tol <= 100):
                raise BadRequest("The allowed difference is a percentage from 0 to 100.")
            if what in ("keys", "condition"):
                mine = [x.strip() for x in body.get("columns") or ([body["column"]] if body.get("column") else []) if x and x.strip()]
                theirs = [x.strip() for x in body.get("ref_columns") or ([body["ref_column"]] if body.get("ref_column") else []) if x and x.strip()]
                if not mine or len(mine) != len(theirs) or len(mine) > 4:
                    raise BadRequest("Pick the key column (up to four) here and the matching column in the other table.")
                for c in mine:
                    col(of={"c": c}, key="c")
                for c in theirs:
                    col(of={"c": c}, key="c", among=other)
            if what == "keys":
                words = f"every {' + '.join(mine)} exists in {short}"
                args, base = {"columns": mine, "ref_table": ref_name, "ref_columns": theirs, "msg": words}, f"{'_'.join(mine)}_in_{short.split('.')[-1]}"
            elif what == "condition":
                raw = body.get("parts") or []
                join = (body.get("join") or "and").lower()
                missing = body.get("missing") or "pass"
                if join not in ("and", "or"):
                    raise BadRequest("Join the conditions with 'and' or 'or'.")
                if missing not in ("pass", "fail"):
                    raise BadRequest("Say what happens to rows with no match in the other table: pass or fail.")
                if not isinstance(raw, list) or not 1 <= len(raw) <= 6:
                    raise BadRequest("Add one to six conditions comparing a column here with a column there.")
                numeric = lambda t: any(n in (t or "").lower() for n in _NUMERIC)     # noqa: E731
                parts, said = [], []
                for p in raw:
                    p = p if isinstance(p, dict) else {}
                    a = col(of=p, label="a column of this table for each condition")
                    b = col("ref_column", "a column of the other table for each condition", of=p, among=other)
                    op, agg = p.get("operator"), p.get("agg") or "value"
                    if op not in OPERATORS:
                        raise BadRequest("Pick how the columns compare: " + ", ".join(OPERATORS))
                    if agg not in AGGREGATES:
                        raise BadRequest("Use the other table's value, or its sum, count, min or max per key.")
                    if agg == "sum" and ref_types.get(b) and not numeric(ref_types[b]):
                        raise BadRequest(f"'{b}' isn't a number, so it can't be summed.")
                    ptol = p.get("tolerance_pct") or 0
                    if isinstance(ptol, bool) or not isinstance(ptol, (int, float)) or not 0 <= ptol <= 100:
                        raise BadRequest("The allowed difference is a percentage from 0 to 100.")
                    if ptol and (op != "=" or (types and types.get(a) and not numeric(types[a]))):
                        raise BadRequest("An allowed difference only works when two numbers must be equal.")
                    parts.append({"column": a, "operator": op, "ref_column": b, "agg": agg, "tolerance_pct": ptol})
                    said.append(f"{a} {OPERATORS[op].split(' / ')[0]} {AGGREGATES[agg]}{b}" + (f" (within {ptol:g}%)" if ptol else ""))
                per = f" per {' + '.join(mine)}" if any(p["agg"] != "value" for p in parts) else ""
                words = (body.get("description") or "").strip() or \
                    f"{(' and ' if join == 'and' else ' or ').join(said)} in {short}{per}"
                args = {"columns": mine, "ref_table": ref_name, "ref_columns": theirs, "parts": parts, "join": join,
                        "missing": missing, "msg": words[:300]}
                base = f"{parts[0]['column']}_vs_{short.split('.')[-1]}"
            elif what == "rows":
                words = f"row count matches {short}" + (f" within {tol}%" if tol else "")
                args, base = {"ref_table": ref_name, "tolerance_pct": tol, "msg": words}, f"rows_match_{short.split('.')[-1]}"
            else:
                a = col(label="the column to total here")
                b = col("ref_column", "the column to total in the other table", among=other)
                words = f"total of {a} matches total of {b} in {short}" + (f" within {tol}%" if tol else "")
                args, base = {"column": a, "ref_table": ref_name, "ref_column": b, "tolerance_pct": tol, "msg": words}, f"{a}_total_matches_{short.split('.')[-1]}"
        elif kind == "filled":
            c = col()
            args, words, base = {"column": c}, f"{c} is filled in and not empty", f"{c}_filled"
        elif kind == "unique":
            cols = [x.strip() for x in (body.get("columns") or ([body["column"]] if body.get("column") else [])) if x and x.strip()]
            if not cols:
                raise BadRequest("Pick the column (or columns) that must not repeat.")
            for c in cols:
                if c not in known or "`" in c:
                    raise BadRequest(f"'{c}' isn't a column of this table.")
            args, words, base = {"columns": cols}, f"{' + '.join(cols)} has no duplicates", f"{'_'.join(cols)}_unique"
        elif kind == "one_of":
            c = col()
            allowed = [str(v).strip() for v in body.get("allowed") or [] if str(v).strip()]
            if not allowed:
                raise BadRequest("List the allowed values.")
            args, words, base = {"column": c, "allowed": allowed[:200]}, f"{c} is one of the allowed values", f"{c}_allowed"
        elif kind == "between":
            c = col()
            lo, hi = body.get("min_limit"), body.get("max_limit")
            if lo is None or hi is None:
                raise BadRequest("Give both the lowest and the highest allowed value.")
            if lo > hi:
                raise BadRequest("The lowest value must not be above the highest.")
            num = lambda v: int(v) if float(v).is_integer() else v      # noqa: E731  (1.0 -> 1 reads better)
            args, words, base = {"column": c, "min_limit": num(lo), "max_limit": num(hi)}, f"{c} is between {num(lo)} and {num(hi)}", f"{c}_range"
        elif kind == "pattern":
            c = col()
            pattern = body.get("pattern") or ""
            try:
                import re
                re.compile(pattern)
            except re.error:
                raise BadRequest("That pattern isn't a valid regular expression.") from None
            if not pattern:
                raise BadRequest("Give the pattern values must match.")
            args, words, base = {"column": c, "regex": pattern}, f"{c} matches the pattern", f"{c}_pattern"
        elif kind == "recent":
            c = col(label="the date or time column that shows when a row was loaded or changed")
            days = body.get("days")
            if not isinstance(days, int) or not 1 <= days <= 3650:
                raise BadRequest("Give the age limit in whole days (1 to 3650).")
            words = f"{c} is within the last {days} {'day' if days == 1 else 'days'}"
            args, base = {"expression": f"{q(c)} >= current_timestamp() - INTERVAL {days} DAYS", "msg": words}, f"{c}_recent"
        elif kind == "compare":
            a, b = col(label="the first column"), col("other_column", "the column to compare with")
            op = body.get("operator")
            if op not in OPERATORS:
                raise BadRequest("Pick how they compare: " + ", ".join(OPERATORS))
            words = f"{a} {OPERATORS[op].split(' / ')[0]} {b}"
            args, base = {"expression": f"{q(a)} {op} {q(b)}", "msg": words}, f"{a}_vs_{b}"
        else:  # rule
            expression = (body.get("expression") or "").strip()
            words = (body.get("description") or "").strip()
            dimension = body.get("dimension")
            if not expression:
                raise BadRequest("Write the condition every row must meet, e.g. amount = quantity * unit_price.")
            if ";" in expression:
                raise BadRequest("One condition only, without ';'.")
            if not words:
                raise BadRequest("Say in words what the rule checks, so others understand a failure.")
            if not dimensions.valid(dimension):
                raise BadRequest("Pick which quality dimension this rule measures.")
            args, base = {"expression": expression, "msg": words}, "rule"

        name = (body.get("name") or "").strip() or base
        name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in name)[:120].strip("_") or "check"
        # Only keys every DQX version accepts: an unknown key would make DQX reject the whole run.
        check = {"name": name, "criticality": level, "check": {"function": function, "arguments": args}}
        return check, dimension

    @staticmethod
    def condition(part: dict, known: set) -> tuple[str, str, str]:
        """One row-level condition for a combined rule -> (Spark SQL, words, dimension). Built only from checked
        column names, numbers and escaped text, never from pasted SQL."""
        kind = part.get("kind")
        if kind not in ROW_KINDS:
            raise BadRequest("A combined rule joins these conditions: filled in, one of a list, between, pattern, recent, compare.")

        def col(key: str = "column") -> str:
            name = (part.get(key) or "").strip()
            if not name or name not in known or "`" in name:
                raise BadRequest(f"Pick a column of this table for each condition ('{name or '…'}' isn't one).")
            return f"`{name}`"

        def text(v) -> str:              # a Spark SQL string literal
            return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"

        def number(v) -> str:
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise BadRequest("Give numbers for the lowest and highest value.")
            return str(int(v)) if float(v).is_integer() else repr(float(v))

        dim = KINDS[kind][0]
        if kind == "filled":
            c = col()
            return f"{c} IS NOT NULL AND trim(CAST({c} AS STRING)) <> ''", f"{c.strip('`')} is filled in", dim
        if kind == "one_of":
            c = col()
            allowed = [str(v).strip() for v in part.get("allowed") or [] if str(v).strip()][:200]
            if not allowed:
                raise BadRequest("List the allowed values.")
            return f"{c} IN ({', '.join(text(v) for v in allowed)})", f"{c.strip('`')} is one of {', '.join(allowed[:5])}{'…' if len(allowed) > 5 else ''}", dim
        if kind == "between":
            c = col()
            lo, hi = part.get("min_limit"), part.get("max_limit")
            if lo is None or hi is None:
                raise BadRequest("Give both the lowest and the highest allowed value.")
            if number(lo) and number(hi) and lo > hi:
                raise BadRequest("The lowest value must not be above the highest.")
            return f"{c} BETWEEN {number(lo)} AND {number(hi)}", f"{c.strip('`')} is between {number(lo)} and {number(hi)}", dim
        if kind == "pattern":
            c = col()
            pattern = part.get("pattern") or ""
            try:
                import re
                re.compile(pattern)
            except re.error:
                raise BadRequest("That pattern isn't a valid regular expression.") from None
            if not pattern:
                raise BadRequest("Give the pattern values must match.")
            return f"CAST({c} AS STRING) RLIKE {text(pattern)}", f"{c.strip('`')} matches the pattern", dim
        if kind == "recent":
            c = col()
            days = part.get("days")
            if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
                raise BadRequest("Give the age limit in whole days (1 to 3650).")
            return f"{c} >= current_timestamp() - INTERVAL {days} DAYS", f"{c.strip('`')} is within {days} days", dim
        a, b = col(), col("other_column")
        op = part.get("operator")
        if op not in OPERATORS:
            raise BadRequest("Pick how the columns compare: " + ", ".join(OPERATORS))
        return f"{a} {op} {b}", f"{a.strip('`')} {OPERATORS[op].split(' / ')[0]} {b.strip('`')}", dim

    @atomic
    def delete_rule(self, user: User, rule_id: int) -> None:
        rule = self._rule_for_manage(user, rule_id)
        self.repo.delete_rule(rule_id)
        self.audit(user, "dq.rule.delete", "dq_rule", rule_id, f"{rule['table_full_name']}: {rule['name']}")

    @atomic
    def accept_all(self, user: User, table_id: int) -> int:
        table = self._table(user, table_id)
        self._require_manage(user, table)
        count = self.repo.set_status_all(table["source_system_id"], table["full_name"], "suggested", "active", user.email)
        if count:
            self.audit(user, "dq.rule.accept_all", "table", table_id, table["full_name"], {"turned_on": count})
        return count

    def _rule_for_manage(self, user: User, rule_id: int) -> dict:
        require(user, "catalog.view")
        rule = self.repo.get_rule(rule_id)
        if not rule:
            raise NotFound(f"Check {rule_id} not found")
        ids = self.repo.current_table_ids()
        table_id = ids.get((rule["source_system_id"], rule["table_full_name"]))
        products = self._products(self.catalog.get_table(user, table_id)) if table_id else []
        require(user, "dq.manage", products)
        return rule

    # ------------------------------------------------------- size and freshness
    def stats_by_table(self, user: User) -> dict:
        """{table id: {size_bytes, num_files, row_count, last_modified, checked_at}} for today's tables."""
        require(user, "catalog.view")
        ids = self.repo.current_table_ids()
        out = {}
        for r in self.repo.all_stats():
            table_id = ids.get((r["source_system_id"], r["table_full_name"]))
            if table_id is not None:
                out[str(table_id)] = {k: r[k] for k in ("size_bytes", "num_files", "row_count", "last_modified", "checked_at")}
        return out

    def start_details(self, user: User, source_id: int, container: str, schema: str) -> dict:
        """Read size, files, rows and last change of every table in one schema, in one Databricks run."""
        require(user, "dq.manage")            # a whole schema: admins and data engineers
        source_type = self.source_type_of(source_id)
        key = f"{container}.{schema}.*"
        if self.repo.running(source_id, key, "details"):
            raise Conflict("Already updating this schema. Wait for it to finish.")
        tables = self.repo.tables_in_schema(source_id, container, schema)
        if not tables:
            raise BadRequest("No verified tables in that schema. Scan and approve it first.")
        external_id, url = self._runner(source_type).start("details", key, [{"name": t} for t in tables])
        run = self.repo.create_run(source_id, key, "details", external_id, url, user.email)
        self.audit(user, "dq.details", "schema", source_id, f"{container}.{schema}",
                   {"run_id": run["id"], "tables": len(tables)})
        return run

    def details_runs(self, user: User) -> list[dict]:
        require(user, "catalog.view")
        return [self._refresh(r, None) for r in self.repo.recent_runs("details", 10)]

    # ------------------------------------------------------------- roll-ups
    def rollups(self, user: User) -> dict:
        """
        Score per data product and per domain: the share of all checked rows (in their tables' latest check
        runs) that break no error check. A domain includes its sub-domains. Tables never checked don't count
        towards the score, only towards how many tables there are.
        """
        require(user, "catalog.view")
        latest: dict[tuple, dict] = {}
        for r in self.repo.score_history(per_table=1):
            r["dims"] = json.loads(r.pop("dimensions_json") or "null") or {}
            latest[(r["source_system_id"], r["table_full_name"])] = r
        domains = self.catalog.list_domains(user)
        parents = {d["id"]: d.get("parent_id") for d in domains}

        def up(domain_id):           # the domain and every level above it
            seen = []
            while domain_id is not None and domain_id not in seen:
                seen.append(domain_id)
                domain_id = parents.get(domain_id)
            return seen

        acc: dict[str, dict] = {}

        def add(bucket: str, table: dict, run: Optional[dict]):
            a = acc.setdefault(bucket, {"tables": 0, "checked": 0, "rows": 0, "failed": 0, "worst": None, "dims": {}})
            a["tables"] += 1
            if run and run.get("rows_checked"):
                a["checked"] += 1
                a["rows"] += int(run["rows_checked"])
                a["failed"] += int(run["rows_failed"] or 0)
                # per dimension, only over the tables whose latest run measured it
                for dim, failed in (run.get("dims") or {}).items():
                    d = a["dims"].setdefault(dim, {"rows": 0, "failed": 0, "tables": 0})
                    d["rows"] += int(run["rows_checked"]); d["failed"] += int(failed or 0); d["tables"] += 1
                if run.get("score") is not None and (a["worst"] is None or run["score"] < a["worst"]["score"]):
                    a["worst"] = {"table_id": table["id"], "name": table["table_name"], "score": run["score"]}

        for table in self.catalog.table_groups(domains):     # light: products and domains only, two queries
            run = latest.get((table["source_system_id"], table["full_name"]))
            for pid in table["product_ids"]:
                add(f"p{pid}", table, run)
            domain_ids = set()
            for did in table["domain_ids"]:
                domain_ids.update(up(did))
            for d in domain_ids:
                add(f"d{d}", table, run)

        def shape(a: dict) -> dict:
            score = round(100.0 * (a["rows"] - a["failed"]) / a["rows"], 2) if a["rows"] else None
            dims = {k: {"score": round(100.0 * (d["rows"] - min(d["failed"], d["rows"])) / d["rows"], 2) if d["rows"] else None,
                        "tables": d["tables"]} for k, d in a["dims"].items()}
            return {"score": score, "tables": a["tables"], "tables_checked": a["checked"], "worst": a["worst"],
                    "dimensions": dims}

        return {"products": {k[1:]: shape(v) for k, v in acc.items() if k[0] == "p"},
                "domains": {k[1:]: shape(v) for k, v in acc.items() if k[0] == "d"}}

    def quality_summary(self, keys: list[tuple]) -> dict:
        """For the onboarding checklist, per table (source id, full name): when it was last profiled, how many
        checks are on or waiting, what's running, and its latest score per dimension. Four queries in all,
        however many tables (a product can hold a whole schema)."""
        want = set(keys)
        for run in self.repo.all_running():        # ask Databricks about this product's unfinished runs first
            if (run["source_system_id"], run["table_full_name"]) in want:
                try:
                    self._refresh(run, None)
                except Exception:                  # noqa: BLE001 - one unreachable run mustn't break the checklist
                    log.warning("Couldn't check DQ run %s", run["id"], exc_info=True)
        out: dict[tuple, dict] = {k: {"profiled_at": None, "active": 0, "suggested": 0, "running": [],
                                      "score": None, "checked_at": None, "rows_checked": None, "dimensions": {}}
                                  for k in want}
        for r in self.repo.latest_profiles():
            k = (r["source_system_id"], r["table_full_name"])
            if k in want:
                out[k]["profiled_at"] = r["profiled_at"]
        for r in self.repo.rule_counts():
            k = (r["source_system_id"], r["table_full_name"])
            if k in want:
                out[k]["active"], out[k]["suggested"] = int(r["active"] or 0), int(r["suggested"] or 0)
        for r in self.repo.running_kinds():
            k = (r["source_system_id"], r["table_full_name"])
            if k in want:
                out[k]["running"].append(r["kind"])
        for r in self.repo.score_history(per_table=1):
            k = (r["source_system_id"], r["table_full_name"])
            if k not in want:
                continue
            rows = int(r["rows_checked"] or 0)
            failed = json.loads(r.get("dimensions_json") or "null") or {}
            out[k].update(score=r["score"], checked_at=r["finished_at"], rows_checked=rows, dimensions={
                dim: {"score": round(100.0 * (rows - min(int(f or 0), rows)) / rows, 2) if rows else None}
                for dim, f in failed.items()})
        return out

    # ---------------------------------------------------------------- alerts
    def alerts(self, user: User, days: int = 14) -> list[dict]:
        """
        What needs a look, for tables this person can manage checks on:
          score_drop   the latest check scored lower than the one before (by a point or more)
          run_failed   the latest suggestion or check run of a table failed (last `days` days)
        An alert goes away by itself when a newer run succeeds or the score recovers.
        """
        require(user, "catalog.view")
        ids = self.repo.current_table_ids()
        history: dict[tuple, list[dict]] = {}
        for r in self.repo.score_history(per_table=2):
            history.setdefault((r["source_system_id"], r["table_full_name"]), []).append(r)
        found = []
        for key, runs in history.items():
            if len(runs) == 2 and runs[0]["score"] is not None and runs[1]["score"] is not None \
                    and runs[0]["score"] <= runs[1]["score"] - 1.0:
                found.append({"kind": "score_drop", "key": key, "at": runs[0]["finished_at"],
                              "message": f"DQ score fell from {runs[1]['score']:g}% to {runs[0]['score']:g}%.",
                              "score": runs[0]["score"], "previous": runs[1]["score"]})
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        for run in self.repo.failed_latest(since):
            what = "suggestion run" if run["kind"] == "profile" else "check run"
            who = "Scheduled " if run["started_by"] == "schedule" else ""
            raw = (run["message"] or "no reason given")[:200]
            found.append({"kind": "run_failed", "key": (run["source_system_id"], run["table_full_name"]),
                          "at": run["finished_at"], "run_id": run["id"],
                          "message": f"{(who + what).capitalize()} failed. {plain_reason(raw) or raw}",
                          "detail": raw})
        # who may see each alert: work it out for all tables at once (two queries), not one table page per alert
        if not found:
            return []
        schema_of = self.catalog.repo.current_schema_of()
        products = self.catalog.repo.memberships()
        out, allowed = [], {}
        for alert in found:
            key = alert.pop("key")
            table_id = ids.get(key)
            if table_id is None or table_id not in schema_of:
                continue
            if table_id not in allowed:
                pids = products.ids(schema_of[table_id], key[0], key[1])
                allowed[table_id] = can(user, "dq.manage", pids)
            if allowed[table_id]:
                out.append({**alert, "table_id": table_id, "table_name": key[1].split(".")[-1], "full_name": key[1]})
        out.sort(key=lambda a: a["at"] or "", reverse=True)
        return out

    # ------------------------------------------------------------ life cycle
    def _refresh(self, run: dict, source_type: Optional[str]) -> dict:
        """Ask Databricks once about a run that's still going; finish it if it's done."""
        if run["status"] != "running":
            return run
        if source_type is None:
            source_type = self.source_type_of(run["source_system_id"])
        try:
            poll = self._runner(source_type).poll(run["external_id"])
        except Exception as exc:     # Databricks unreachable: keep it running, unless it's far too old
            log.warning("Couldn't check DQX run %s: %s", run["id"], exc)
            if self._too_old(run):
                return self.repo.finish_run(run["id"], "failed", f"Lost track of this run: {exc}")
            return {**run, "message": f"Couldn't reach Databricks just now: {exc}"}
        if poll.state == "running":
            if self._too_old(run):
                return self.repo.finish_run(run["id"], "failed", "The run took longer than the time limit.", run_url=poll.run_url)
            return run
        if poll.state == "failed":
            return self.repo.finish_run(run["id"], "failed", poll.message, run_url=poll.run_url)
        return self._finish(run, poll.result or {}, poll.run_url)

    def _finish(self, run: dict, result: dict, url: Optional[str]) -> dict:
        if isinstance(result.get("details"), dict):          # every DQX run also reports size and freshness
            self.repo.save_stats(run["source_system_id"], run["table_full_name"], result["details"])
        found = self._keep_pipeline_runs(run, result.get("pipeline_runs"))      # check runs bring them along too
        if run["kind"] == "collect":
            msg = (f"{found} new pipeline run{'s' if found != 1 else ''}." if found else "No new pipeline runs since last time.")
            return self.repo.finish_run(run["id"], "success", msg, result={"found": found}, run_url=url)
        if run["kind"] == "details":
            saved = 0
            for t in result.get("tables") or []:
                if isinstance(t, dict) and t.get("name") and not t.get("error"):
                    self.repo.save_stats(run["source_system_id"], t["name"], t)
                    saved += 1
            skipped = [t["name"] for t in result.get("tables") or [] if isinstance(t, dict) and t.get("error")]
            msg = f"Updated size and freshness of {saved} table{'s' if saved != 1 else ''}."
            if skipped:
                msg += f" Skipped {len(skipped)} (views, or no access): {', '.join(n.split('.')[-1] for n in skipped[:5])}"
            return self.repo.finish_run(run["id"], "success", msg, result={"updated": saved, "skipped": skipped}, run_url=url)
        if run["kind"] == "profile":
            checks = [c for c in result.get("checks") or [] if isinstance(c, dict) and c.get("check")]
            added = self.repo.add_suggestions(run["source_system_id"], run["table_full_name"], checks, run["started_by"])
            msg = (f"DQX suggested {added} new check{'s' if added != 1 else ''}." if added
                   else "DQX had no new checks to suggest.")
            profile = result.get("profile") if isinstance(result.get("profile"), dict) else None
            return self.repo.finish_run(run["id"], "success", msg, result={"suggested": added,
                                        "columns_profiled": result.get("columns_profiled"), "profile": profile}, run_url=url)
        values = self._scored(run, result)
        kept = values.pop("result")
        samples = self._samples(result.get("samples"))
        if samples:
            kept["samples"] = samples
        if isinstance(result.get("quarantine"), dict):
            qr = result["quarantine"]
            kept["quarantine"] = {"table": str(qr.get("table") or "")[:300], "rows": int(qr.get("rows") or 0) if qr.get("rows") is not None else None,
                                  "error": str(qr["error"])[:300] if qr.get("error") else None}
        msg = "The table is empty." if not values["rows_checked"] else None
        return self.repo.finish_run(run["id"], "success", msg, run_url=url, result=kept, **values)

    def _scored(self, run: dict, result: dict) -> dict:
        """Row counts per check -> the run's score, and each check and dimension with its counts."""
        rows = int(result.get("rows") or 0)
        failed = int(result.get("rows_failed") or 0)
        checks = [{"name": c.get("name"), "criticality": c.get("criticality"), "rows": int(c.get("rows") or 0),
                   "columns": c.get("columns") or [], "example": c.get("example"),
                   **({"scope": "table"} if c.get("scope") == "table" else {})} for c in result.get("checks") or []]
        checks.sort(key=lambda c: (-c["rows"], c["name"] or ""))
        # each check's dimension as it was when the run finished (a later change to a rule doesn't rewrite history)
        dim_of = {r["name"]: r.get("dimension") for r in self.repo.rules(run["source_system_id"], run["table_full_name"])}
        for c in checks:
            c["dimension"] = dim_of.get(c["name"]) or "validity"
        exact = result.get("dimensions") if isinstance(result.get("dimensions"), dict) else None
        return {"rows_checked": rows, "rows_failed": failed, "rows_warned": int(result.get("rows_warned") or 0),
                "score": round(100.0 * (rows - failed) / rows, 2) if rows else None,
                "result": {"checks": checks, "dimensions": dimensions.scores(rows, checks, exact)}}

    @staticmethod
    def _samples(raw) -> Optional[dict]:
        """The failing rows a run brought back, trimmed to what CatOS keeps: 100 rows, 40 columns, short values."""
        if not isinstance(raw, dict) or not isinstance(raw.get("rows"), list) or not isinstance(raw.get("columns"), list):
            return None
        cols = [str(c)[:120] for c in raw["columns"][:40]]
        rows = []
        for r in raw["rows"][:SAMPLE_ROWS]:
            if not isinstance(r, dict):
                continue
            values = [None if v is None else str(v)[:120] for v in (r.get("values") or [])[:len(cols)]]
            rows.append({"values": values, "errors": [str(x)[:120] for x in (r.get("errors") or [])][:20],
                         "warnings": [str(x)[:120] for x in (r.get("warnings") or [])][:20]})
        return {"columns": cols, "rows": rows, "masked": bool(raw.get("masked", True))}

    def _too_old(self, run: dict) -> bool:
        try:
            started = datetime.fromisoformat(run["started_at"].replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return False
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - started > timedelta(seconds=self.grace_seconds)
