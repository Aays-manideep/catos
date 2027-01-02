"""
Who actually runs DQX. CatOS never reads the data itself: DQX needs Spark, so it runs in Databricks.

DatabricksRunner  starts the notebook backend/dqx/catos_dqx.py as a one-time job run (Jobs API runs/submit),
                  on serverless jobs compute or on DQX_CLUSTER_ID, then reads what the notebook returned
                  (dbutils.notebook.exit) with runs/get-output. No SQL warehouse needed.
FakeRunner        for the sample "fake" source: makes up believable results, so the screens work on a laptop.

Both answer the same two questions:
  start(kind, table, checks) -> (run id, link to the run)
  poll(run id)               -> Poll(state, result, message)    state = running | success | failed
"""

import base64
import gzip
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Optional

from app.core.errors import BadRequest, Unavailable, UpstreamError

# Databricks caps notebook parameters at about 10,000 bytes in total. Bigger check lists are gzipped.
PARAM_LIMIT = 9000

# Databricks run states (state.life_cycle_state) that mean the run is over
_OVER = {"TERMINATED", "SKIPPED", "INTERNAL_ERROR"}


@dataclass
class Poll:
    state: str                       # running | success | failed
    result: Optional[dict] = None    # what the notebook returned, when state = success
    message: Optional[str] = None
    run_url: Optional[str] = None


def pack_checks(checks: list[dict]) -> str:
    """The checks as one notebook parameter: plain JSON, or 'gz:' + base64(gzip(JSON)) when that's too long."""
    text = json.dumps(checks, default=str, separators=(",", ":"))
    if len(text.encode()) <= PARAM_LIMIT:
        return text
    packed = "gz:" + base64.b64encode(gzip.compress(text.encode())).decode()
    if len(packed) > PARAM_LIMIT:
        raise BadRequest(f"{len(checks)} checks are too many for one run. Turn some off and run again.")
    return packed


class DatabricksRunner:
    def __init__(self, client: Any, notebook_path: str, cluster_id: Optional[str] = None,
                 sample_fraction: float = 0.3, timeout_seconds: int = 3600):
        self.client = client              # a databricks.sdk.WorkspaceClient (tests pass a fake one)
        self.notebook_path = notebook_path
        self.cluster_id = cluster_id
        self.sample_fraction = sample_fraction
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_settings(cls, settings) -> "DatabricksRunner":
        if not getattr(settings, "dqx_notebook_path", None):
            raise Unavailable("Data quality isn't set up yet: import backend/dqx/catos_dqx.py into the Databricks "
                              "workspace and set DQX_NOTEBOOK_PATH to its path.")
        from app.core.connectors.base import NotConfiguredError
        from app.core.connectors.unity import UnityCatalogConnector
        try:
            kwargs = UnityCatalogConnector.client_kwargs(settings)
        except NotConfiguredError as exc:
            raise Unavailable(str(exc)) from exc
        from databricks.sdk import WorkspaceClient   # imported here so the app runs without it
        runner = cls(WorkspaceClient(**kwargs), settings.dqx_notebook_path, getattr(settings, "dqx_cluster_id", None) or None,
                     getattr(settings, "dqx_sample_fraction", 0.3), getattr(settings, "dqx_timeout_seconds", 3600))
        from app.core.connectors.unity import signed_in_as
        runner.who = signed_in_as(settings)
        return runner

    @property
    def compute(self) -> str:
        return f"cluster {self.cluster_id}" if self.cluster_id else "serverless"

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            return self.client.api_client.do(method, path, **kw) or {}
        except Exception as exc:   # the SDK raises its own error types; keep the server's own words
            from app.core.connectors.unity import databricks_reason
            raise UpstreamError(f"Databricks said: {databricks_reason(exc, getattr(self, 'who', 'CatOS'))}") from exc

    def start(self, kind: str, table: str, checks: Optional[list[dict]] = None,
              dimensions: Optional[dict[str, list[int]]] = None, extra: Optional[dict] = None) -> tuple[str, Optional[str]]:
        params = {"mode": kind, "table": table, "sample_fraction": str(self.sample_fraction)}
        if kind == "check" and extra:
            # failing rows: how many to bring back, whether text shows, and where all of them go (empty = nowhere).
            # An older notebook ignores these, so a run never fails over them.
            params["samples"] = str(int(extra.get("samples") or 0))
            params["show_text"] = "true" if extra.get("show_text") else "false"
            params["quarantine"] = extra.get("quarantine") or ""
        if extra and extra.get("results_table"):        # results the table's pipeline saved since last time
            params["results_table"] = extra["results_table"]
            params["results_since"] = extra.get("results_since") or ""
        if kind in ("check", "details"):
            params["checks"] = pack_checks(checks or [])     # details: the tables, as [{"name": ...}]
        if dimensions:
            # {dimension: [positions in checks]}: small, and kept out of the checks themselves so a notebook that
            # doesn't know about dimensions yet still runs (it ignores this parameter)
            params["dimensions"] = json.dumps(dimensions, separators=(",", ":"))
        task: dict[str, Any] = {
            "task_key": "dqx",
            "notebook_task": {"notebook_path": self.notebook_path, "base_parameters": params, "source": "WORKSPACE"},
        }
        if self.cluster_id:
            task["existing_cluster_id"] = self.cluster_id    # else Databricks uses serverless jobs compute
        what = {"profile": "suggest checks", "details": "size and freshness", "collect": "pipeline results"}.get(kind, "check")
        data = self._call("POST", "/api/2.1/jobs/runs/submit", body={
            "run_name": f"CatOS DQX {what}: {table}", "tasks": [task], "timeout_seconds": self.timeout_seconds})
        run_id = data.get("run_id")
        if not run_id:
            raise UpstreamError("Databricks didn't return a run id.")
        url = self._call("GET", "/api/2.1/jobs/runs/get", query={"run_id": run_id}).get("run_page_url")
        return str(run_id), url

    def poll(self, run_id: str) -> Poll:
        run = self._call("GET", "/api/2.1/jobs/runs/get", query={"run_id": run_id})
        state = run.get("state") or {}
        url = run.get("run_page_url")
        if state.get("life_cycle_state") not in _OVER:
            return Poll("running", run_url=url)
        tasks = run.get("tasks") or []
        task_run = tasks[0].get("run_id") if tasks else run_id
        out = self._call("GET", "/api/2.1/jobs/runs/get-output", query={"run_id": task_run})
        if state.get("result_state") != "SUCCESS":
            why = out.get("error") or state.get("state_message") or state.get("result_state") or "the run failed"
            return Poll("failed", message=str(why)[:2000], run_url=url)
        text = (out.get("notebook_output") or {}).get("result")
        try:
            result = json.loads(text) if text else None
        except ValueError:
            result = None
        if not isinstance(result, dict):
            return Poll("failed", message="The notebook finished without returning results. Is it the CatOS DQX notebook?",
                        run_url=url)
        if (out.get("notebook_output") or {}).get("truncated"):
            return Poll("failed", message="The results were too big to return. Run fewer checks at a time.", run_url=url)
        return Poll("success", result=result, run_url=url)


class FakeRunner:
    """Results for the sample source, ready about two seconds after starting, the same every time."""
    compute = "sample data"

    def __init__(self, columns_of, delay: float = 2.0):
        self.columns_of = columns_of      # full name -> [{column_name, data_type, nullable}]
        self.delay = delay
        self._started: dict[str, tuple[float, str, str, list]] = {}
        self._extra: dict[str, dict] = {}
        self._runs = 0      # each check run of a table comes out a little different, like real data

    def start(self, kind: str, table: str, checks: Optional[list[dict]] = None,
              dimensions: Optional[dict[str, list[int]]] = None, extra: Optional[dict] = None) -> tuple[str, Optional[str]]:
        run_id = hashlib.sha1(f"{kind}{table}{time.time()}".encode()).hexdigest()[:12]
        self._started[run_id] = (time.monotonic(), kind, table, checks or [], dimensions or {})
        self._extra[run_id] = extra or {}
        return run_id, None

    def poll(self, run_id: str) -> Poll:
        if run_id not in self._started:
            return Poll("failed", message="The app restarted while this sample run was going. Run it again.")
        started, kind, table, checks, dims = self._started[run_id]
        if time.monotonic() - started < self.delay:
            return Poll("running")
        if kind == "profile":
            return Poll("success", result={**self._profile(table), "details": self._details(table)})
        if kind == "details":
            del self._started[run_id]
            return Poll("success", result={"mode": "details", "tables": [{"name": c["name"], **self._details(c["name"])}
                                                                         for c in checks]})
        del self._started[run_id]
        self._runs += 1
        extra = self._extra.pop(run_id, {})
        if kind == "collect":
            return Poll("success", result={"mode": "collect", "pipeline_runs": self._pipeline_runs(table, checks, extra)})
        result = self._check(table, checks, self._runs, dims)
        if extra.get("samples"):
            result["samples"] = self._samples(table, checks, result, int(extra["samples"]), bool(extra.get("show_text")))
        if extra.get("quarantine"):
            result["quarantine"] = {"table": extra["quarantine"], "rows": result["rows_failed"] + result["rows_warned"]}
        if extra.get("results_table"):
            result["pipeline_runs"] = self._pipeline_runs(table, [c for c in checks if not str((c.get("check") or {}).get("function")).startswith("catos_")], extra)
        return Poll("success", result={**result, "details": self._details(table)})

    def _pipeline_runs(self, table: str, checks: list[dict], extra: dict) -> list[dict]:
        """Made-up pipeline results: eight daily runs the first time, then one more each time."""
        out = []
        for back in range(7, -1, -1) if not extra.get("results_since") else [0]:
            h = int(hashlib.sha1(f"{table}{self._runs}{back}".encode()).hexdigest(), 16)
            rows = 300 + h % 900
            found = [{"name": c["name"], "criticality": c.get("criticality", "error"),
                      "rows": 0 if (h >> i) % 3 else (h >> i) % max(rows // 25, 1)} for i, c in enumerate(checks)]
            worst = lambda level: max((c["rows"] for c in found if (c["criticality"] == "warn") == (level == "warn")), default=0)  # noqa: E731
            out.append({"run_key": f"sample-{h % 10**12}",
                        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - back * 86400)),
                        "result": {"pipeline": "nightly load (sample)", "rows": rows, "rows_failed": worst("error"),
                                   "rows_warned": worst("warn"), "checks": found}})
        return out

    def _samples(self, table: str, checks: list[dict], result: dict, limit: int, show_text: bool) -> dict:
        """Made-up failing rows, like the notebook's: numbers and dates as they are, text masked unless allowed."""
        cols = [c for c in self.columns_of(table)][:40]
        broken = [c for c in result["checks"] if c["rows"]]
        rows = []
        for i in range(min(limit, max(result["rows_failed"], result["rows_warned"]), 25)):
            h = int(hashlib.sha1(f"{table}{i}".encode()).hexdigest(), 16)
            values = []
            for j, col in enumerate(cols):
                kind, name = (col.get("data_type") or "").lower(), col["column_name"]
                if any(t in kind for t in ("int", "decimal", "double", "float", "numeric")):
                    values.append(None if (h >> j) % 11 == 0 else str((h >> j) % 9000 - (40 if (h >> j) % 7 == 0 else 0)))
                elif "date" in kind or "timestamp" in kind:
                    values.append(f"2026-{1 + (h >> j) % 12:02d}-{1 + (h >> j) % 28:02d}")
                elif "bool" in kind:
                    values.append("true" if (h >> j) % 2 else "false")
                else:
                    real = f"{name.split('_')[0][:3].upper()}-{(h >> j) % 100000:05d}" if (h >> j) % 9 else ""
                    values.append(real if show_text else ("•••" if real else ""))
            hit = [c for k, c in enumerate(broken) if (h >> k) % 2 == 0] or broken[:1]
            rows.append({"values": values, "errors": [c["name"] for c in hit if c["criticality"] != "warn"],
                         "warnings": [c["name"] for c in hit if c["criticality"] == "warn"]})
        return {"columns": [c["column_name"] for c in cols], "rows": rows, "masked": not show_text}

    def _profile(self, table: str) -> dict:
        checks = []
        for col in self.columns_of(table):
            name, kind = col["column_name"], (col.get("data_type") or "").lower()
            if not col.get("nullable", True) or name.endswith("_id") or name == "id":
                checks.append({"name": f"{name}_is_null", "criticality": "error",
                               "check": {"function": "is_not_null", "arguments": {"column": name}}})
            if any(t in kind for t in ("int", "decimal", "double", "float", "numeric")):
                checks.append({"name": f"{name}_isnt_in_range", "criticality": "error",
                               "check": {"function": "is_in_range", "arguments": {"column": name, "min_limit": 0, "max_limit": 10000}}})
            elif "date" in kind or "timestamp" in kind:
                checks.append({"name": f"{name}_in_future", "criticality": "warn",
                               "check": {"function": "is_not_in_future", "arguments": {"column": name}}})
        cols = self.columns_of(table)
        seed = int(hashlib.sha1(table.encode()).hexdigest(), 16)
        rows = 2000 + seed % 48000
        profile = []
        for i, col in enumerate(cols):
            kind = (col.get("data_type") or "").lower()
            numeric = any(t in kind for t in ("int", "decimal", "double", "float", "numeric"))
            h = int(hashlib.sha1(f"{table}{col['column_name']}".encode()).hexdigest(), 16)
            profile.append({"name": col["column_name"], "nulls": 0 if h % 3 else h % (rows // 20), "empty": 0,
                            "distinct": rows if col["column_name"].endswith("id") else 1 + h % 400,
                            "min": "0" if numeric else ("2025-01-01" if "date" in kind else None),
                            "max": str(h % 9000) if numeric else ("2026-11-30" if "date" in kind else None)})
        return {"mode": "profile", "checks": checks[:12], "columns_profiled": len(cols),
                "profile": {"rows": rows, "sampled": False, "exact": True, "columns": profile}}

    @staticmethod
    def _details(table: str) -> dict:
        seed = int(hashlib.sha1(table.encode()).hexdigest(), 16)
        rows = 2000 + seed % 48000
        hours = seed % 400          # some tables go quiet for weeks, so the "no new data" note shows up
        if table.startswith("loomstead_demo."):      # the demo's tables mostly refresh on time; about one in six is late
            hours = 50 + seed % 30 if seed % 6 == 0 else seed % 3
        changed = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - hours * 3600))
        return {"size_bytes": rows * (180 + seed % 300), "num_files": 1 + seed % 12, "rows": rows, "last_modified": changed}

    def _check(self, table: str, checks: list[dict], n: int = 0, dims: Optional[dict] = None) -> dict:
        seed = int(hashlib.sha1(table.encode()).hexdigest(), 16)
        rows = 2000 + seed % 48000
        out, failed, warned = [], 0, 0
        for check in checks:
            h = int(hashlib.sha1(f"{table}{check.get('name')}{n % 4}".encode()).hexdigest(), 16)
            fn = (check.get("check") or {}).get("function")
            if fn in ("catos_rows_match", "catos_totals_match"):     # table-wide: all rows or none, like the notebook
                args = (check.get("check") or {}).get("arguments") or {}
                here, there = rows, rows + (0 if h % 3 else (h % 50) - 25)
                gap = abs(here - there) / max(abs(there), 1) * 100
                ok = gap <= float(args.get("tolerance_pct") or 0)
                what = "rows" if fn == "catos_rows_match" else f"total of {args.get('column')}"
                bad = 0 if ok else rows
                out.append({"name": check.get("name"), "criticality": check.get("criticality", "error"), "rows": bad, "scope": "table",
                            "columns": [args["column"]] if args.get("column") else [],
                            "example": None if ok else f"{what}: {here:,} here, {there:,} in {str(args.get('ref_table', '')).split('.', 1)[-1]} "
                                                       f"({gap:.2f}% apart; {float(args.get('tolerance_pct') or 0):g}% allowed)"})
                if check.get("criticality") == "warn":
                    warned = max(warned, bad)
                else:
                    failed = max(failed, bad)
                continue
            bad = 0 if h % 3 == 0 else (h % max(rows // 40, 1))
            col = ((check.get("check") or {}).get("arguments", {}).get("column")
                   or ((check.get("check") or {}).get("arguments", {}).get("columns") or ["value"])[0])
            msg = ((check.get("check") or {}).get("arguments") or {}).get("msg")     # sql_expression and CatOS's own checks
            out.append({"name": check.get("name"), "criticality": check.get("criticality", "error"), "rows": bad,
                        "columns": [col], "example": (msg if msg else f"Value in column '{col}' broke {(check.get('check') or {}).get('function')}") if bad else None})
            if check.get("criticality") == "warn":
                warned = max(warned, bad)
            else:
                failed = max(failed, bad)
        by_dim = {}
        for dim, positions in (dims or {}).items():      # like the notebook: a row breaking two checks counts once
            bad = [out[i]["rows"] for i in positions if 0 <= i < len(out) and out[i]["criticality"] != "warn"]
            by_dim[dim] = min(max(bad, default=0) + sum(bad) // 10 if len(bad) > 1 else max(bad, default=0), rows)
        result = {"mode": "check", "rows": rows, "rows_failed": min(failed + failed // 3, rows),
                  "rows_warned": warned, "checks": out}
        if dims:
            result["dimensions"] = by_dim
        return result
