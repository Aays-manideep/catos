# Databricks notebook source
# MAGIC %md
# MAGIC # CatOS: data quality with DQX
# MAGIC
# MAGIC CatOS starts this notebook as a one-time job run. It **reads** one table (and, for checks against another
# MAGIC table, that table too). It writes nothing, unless `quarantine` names a table for the failing rows.
# MAGIC
# MAGIC | parameter | meaning |
# MAGIC |---|---|
# MAGIC | `mode` | `profile` = look at the data and suggest checks; `check` = run the checks CatOS sends; `details` = size and freshness of several tables; `collect` = bring back pipeline results |
# MAGIC | `table` | `catalog.schema.table` (`details`: `catalog.schema.*`) |
# MAGIC | `checks` | the checks to run, as JSON (or `gz:` + base64 gzip of the JSON when long); `details`: the tables |
# MAGIC | `sample_fraction` | share of rows the profiler reads, e.g. `0.3` |
# MAGIC | `samples` | check mode: how many failing rows to bring back to CatOS (0 = none) |
# MAGIC | `show_text` | `true` = those rows show text values; else text is masked as ••• (numbers and dates show) |
# MAGIC | `quarantine` | check mode: `catalog.schema.table` that every failing row is appended to; empty = write nothing |
# MAGIC | `results_table` | where the table's own pipeline saves the result of each run ("Check in motion" in CatOS) |
# MAGIC | `results_since` | only bring back pipeline results saved after this time |
# MAGIC
# MAGIC What comes back to CatOS (with `dbutils.notebook.exit`) is a small JSON summary: the suggested checks and a
# MAGIC profile per column (empty and distinct counts; lowest and highest value for numbers and dates only), or row
# MAGIC counts per check and one example message per check. Row-level results stay here.
# MAGIC
# MAGIC Import this file with **Workspace > Import**, then set `DQX_NOTEBOOK_PATH` in CatOS to its path.
# MAGIC Then add `databricks-labs-dqx` once under **Environment > Dependencies** so runs don't reinstall it.
# MAGIC You can also run it by hand: fill in the widgets at the top and press Run all.

# COMMAND ----------

# DQX comes from the notebook's environment: open the Environment panel (right side), add the dependency
# `databricks-labs-dqx`, Apply. Serverless then reuses it, so runs start faster and cost less.
# If it isn't there (e.g. right after a re-import), it is installed here instead: slower, but still works.
import importlib.util
import subprocess
import sys

try:
    _have_dqx = importlib.util.find_spec("databricks.labs.dqx") is not None
except ModuleNotFoundError:
    _have_dqx = False
if not _have_dqx:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "databricks-labs-dqx"])
    dbutils.library.restartPython()

# COMMAND ----------

import base64
import gzip
import json
from datetime import timezone

from pyspark.sql import functions as F
from functools import reduce

from pyspark.sql.types import (ArrayType, BinaryType, BooleanType, DateType, MapType, NumericType, StringType,
                               StructType, TimestampType)
from databricks.sdk import WorkspaceClient
from databricks.labs.dqx.engine import DQEngine
from databricks.labs.dqx.profiler.generator import DQGenerator
from databricks.labs.dqx.profiler.profiler import DQProfiler

dbutils.widgets.dropdown("mode", "profile", ["profile", "check", "details", "collect"])
dbutils.widgets.text("table", "")
dbutils.widgets.text("checks", "[]")
dbutils.widgets.text("sample_fraction", "0.3")
dbutils.widgets.text("dimensions", "{}")   # check mode: {dimension: [positions in checks]}, from CatOS
dbutils.widgets.text("samples", "0")       # check mode: failing rows to bring back to CatOS
dbutils.widgets.text("show_text", "false") # check mode: show text values in those rows (else •••)
dbutils.widgets.text("quarantine", "")     # check mode: catalog.schema.table for every failing row (empty = none)
dbutils.widgets.text("results_table", "")  # catalog.schema.table where the table's pipeline saves its results (empty = none)
dbutils.widgets.text("results_since", "")  # only results saved after this time

mode = dbutils.widgets.get("mode").strip()
if mode not in ("profile", "check", "details", "collect"):
    raise ValueError(f"'mode' must be profile, check, details or collect, got {mode!r}")
table = dbutils.widgets.get("table").strip()
if not table or table.count(".") != 2:
    raise ValueError(f"'table' must be catalog.schema.table, got {table!r}")

ws = WorkspaceClient()
df = spark.read.table(table) if mode in ("profile", "check") else None


def quoted(name: str) -> str:
    return ".".join(f"`{part}`" for part in name.split("."))


def table_details(name: str) -> dict:
    """Size, files, rows and when the data last changed. DESCRIBE DETAIL reads only table metadata;
    COUNT(*) on a Delta table is answered from its file statistics where it can."""
    d = spark.sql(f"DESCRIBE DETAIL {quoted(name)}").first().asDict()
    rows = spark.sql(f"SELECT COUNT(*) AS n FROM {quoted(name)}").first()["n"]
    changed = d.get("lastModified")
    if changed is not None and changed.tzinfo is None:
        changed = changed.replace(tzinfo=timezone.utc)      # Databricks sessions run in UTC
    return {"size_bytes": int(d.get("sizeInBytes") or 0), "num_files": int(d.get("numFiles") or 0),
            "rows": int(rows or 0), "last_modified": changed.isoformat() if changed else None}


def unpack(text: str) -> list:
    """The checks parameter: plain JSON, or 'gz:' + base64(gzip(JSON)) when CatOS had to shrink it."""
    if text.startswith("gz:"):
        text = gzip.decompress(base64.b64decode(text[3:])).decode()
    return json.loads(text or "[]")

# COMMAND ----------

# MAGIC %md ## Suggest checks (mode = profile)

# COMMAND ----------

if mode == "profile":
    fraction = float(dbutils.widgets.get("sample_fraction") or 0.3)
    summary_stats, profiles = DQProfiler(ws).profile(df, options={"sample_fraction": fraction})
    checks = DQGenerator(ws).generate_dq_rules(profiles)     # level "error"; CatOS lets people change it

    # Column profile for CatOS's Columns tab, in one pass. Lowest/highest only for numbers and dates:
    # for text they would be real values (names, emails), which shouldn't leave Databricks.
    rows_df = df if fraction >= 1 else df.sample(fraction=fraction, seed=42)
    simple = [f for f in df.schema.fields if not isinstance(f.dataType, (ArrayType, MapType, StructType, BinaryType))]
    # exact distinct counts up to 5 million rows (cheap there); estimates above that
    exact = rows_df.count() <= 5_000_000
    aggs = [F.count(F.lit(1)).alias("rows")]
    for i, f in enumerate(simple):
        c = F.col(f"`{f.name}`")
        distinct = F.countDistinct(c) if exact else F.approx_count_distinct(c, 0.02)
        aggs += [F.sum(F.when(c.isNull(), 1).otherwise(0)).alias(f"n{i}"), distinct.alias(f"d{i}")]
        if isinstance(f.dataType, StringType):
            aggs.append(F.sum(F.when(F.trim(c) == "", 1).otherwise(0)).alias(f"e{i}"))
        if isinstance(f.dataType, (NumericType, DateType, TimestampType)):
            aggs += [F.min(c).cast("string").alias(f"lo{i}"), F.max(c).cast("string").alias(f"hi{i}")]
    stats = rows_df.agg(*aggs).first().asDict()
    columns = [{"name": f.name, "nulls": int(stats[f"n{i}"] or 0), "distinct": int(stats[f"d{i}"] or 0),
                "empty": int(stats.get(f"e{i}") or 0), "min": stats.get(f"lo{i}"), "max": stats.get(f"hi{i}")}
               for i, f in enumerate(simple)]

    result = {"mode": "profile", "checks": checks, "columns_profiled": len(summary_stats or {}),
              "profile": {"rows": int(stats["rows"] or 0), "sampled": fraction < 1, "exact": exact, "columns": columns}}
    print(f"{len(checks)} checks suggested for {table}; {len(columns)} columns profiled")

# COMMAND ----------

# MAGIC %md ## Run checks (mode = check)

# COMMAND ----------

if mode == "check":
    checks = unpack(dbutils.widgets.get("checks"))
    original = df.columns
    fn = lambda c: (c.get("check") or {}).get("function")          # noqa: E731
    args = lambda c: (c.get("check") or {}).get("arguments") or {}  # noqa: E731

    # Checks against another table (CatOS's own, not DQX functions):
    #  keys exist   -> join a flag from the other table's distinct keys, then DQX checks the flag like any row rule
    #  rows / totals -> one number here and one there, compared after the DQX run (table-wide, see below)
    dqx_checks, wide = [], []
    for i, c in enumerate(checks):
        if fn(c) == "catos_keys_exist":
            a, flag = args(c), f"_catos_k{i}"
            keys = (spark.read.table(a["ref_table"])
                         .select(*[F.col(f"`{rc}`").alias(f"_catos_r{i}_{j}") for j, rc in enumerate(a["ref_columns"])])
                         .distinct().withColumn(flag, F.lit(True)))
            on = reduce(lambda x, y: x & y, [F.col(f"`{mc}`") == F.col(f"_catos_r{i}_{j}") for j, mc in enumerate(a["columns"])])
            df = df.join(keys, on=on, how="left").drop(*[f"_catos_r{i}_{j}" for j in range(len(a["ref_columns"]))])
            unchecked = " OR ".join(f"`{mc}` IS NULL" for mc in a["columns"])
            dqx_checks.append({"name": c["name"], "criticality": c.get("criticality", "error"),
                               "check": {"function": "sql_expression",
                                         "arguments": {"expression": f"{unchecked} OR `{flag}` IS NOT NULL", "msg": a.get("msg") or c["name"]}}})
        elif fn(c) == "catos_cross_condition":
            # one value per key from the other table (or its sum / count / min / max per key), joined on the key,
            # so rows never multiply; then DQX checks the condition like any row rule
            a, seen = args(c), f"_catos_n{i}"
            there = spark.read.table(a["ref_table"])
            keys = [F.col(f"`{rc}`").alias(f"_catos_r{i}_{j}") for j, rc in enumerate(a["ref_columns"])]
            pick = {"value": lambda x: F.first(x, ignorenulls=True), "sum": F.sum, "count": F.count, "min": F.min, "max": F.max}
            values = [pick[p.get("agg") or "value"](F.col(f"`{p['ref_column']}`")).alias(f"_catos_v{i}_{k}") for k, p in enumerate(a["parts"])]
            per_key = there.groupBy(*keys).agg(F.count(F.lit(1)).alias(seen), *values)
            on = reduce(lambda x, y: x & y, [F.col(f"`{mc}`") == F.col(f"_catos_r{i}_{j}") for j, mc in enumerate(a["columns"])])
            df = df.join(per_key, on=on, how="left").drop(*[f"_catos_r{i}_{j}" for j in range(len(a["ref_columns"]))])
            conds = []
            for k, p in enumerate(a["parts"]):
                here, v, tol = f"`{p['column']}`", f"`_catos_v{i}_{k}`", float(p.get("tolerance_pct") or 0)
                conds.append(f"(abs({here} - {v}) <= {tol / 100!r} * abs({v}))" if tol and p["operator"] == "=" else f"({here} {p['operator']} {v})")
            cond = (" AND " if a.get("join", "and") == "and" else " OR ").join(conds)
            expr = f"`{seen}` IS NULL OR ({cond})" if a.get("missing", "pass") == "pass" else f"`{seen}` IS NOT NULL AND ({cond})"
            dqx_checks.append({"name": c["name"], "criticality": c.get("criticality", "error"),
                               "check": {"function": "sql_expression", "arguments": {"expression": expr, "msg": a.get("msg") or c["name"]}}})
        elif fn(c) in ("catos_rows_match", "catos_totals_match"):
            wide.append(c)
        else:
            dqx_checks.append(c)

    status = DQEngine.validate_checks(dqx_checks)
    if status.has_errors:
        raise ValueError(f"Some checks aren't valid DQX checks: {status.errors}")

    out = DQEngine(ws).apply_checks_by_metadata(df, dqx_checks) if dqx_checks else df.withColumn("_errors", F.lit(None).cast("array<struct<name:string,message:string,columns:array<string>>>"))
    # DQX adds the issue columns: _errors / _warnings (older versions: _error / _warning)
    err = next((c for c in ("_errors", "_error") if c in out.columns), None)
    warn = next((c for c in ("_warnings", "_warning") if c in out.columns), None)

    def broken(col):
        return (F.col(col).isNotNull() & (F.size(F.col(col)) > 0)) if col else F.lit(False)

    # Rows failing each quality dimension (completeness, uniqueness...): a row breaking two checks of the same
    # dimension counts once, like the overall score. Counted in the same pass over the data.
    try:
        positions = json.loads(dbutils.widgets.get("dimensions") or "{}")
    except ValueError:
        positions = {}
    by_dimension = {}
    for dim, idx in (positions or {}).items():
        names = [checks[i].get("name") for i in idx
                 if isinstance(i, int) and 0 <= i < len(checks) and checks[i].get("criticality", "error") != "warn"]
        if names and str(dim).isidentifier():
            by_dimension[str(dim)] = names

    def fails_any(names):
        return F.when(F.exists(F.col(err), lambda e: e["name"].isin(names)), 1).otherwise(0) if err else F.lit(0)

    basics = [F.count(F.lit(1)).alias("rows"),
              F.sum(F.when(broken(err), 1).otherwise(0)).alias("rows_failed"),
              F.sum(F.when(broken(warn), 1).otherwise(0)).alias("rows_warned"),
              F.sum(F.when(broken(err) | broken(warn), 1).otherwise(0)).alias("rows_bad")]
    try:
        totals = out.agg(*basics, *[F.sum(fails_any(names)).alias(f"dim_{dim}") for dim, names in by_dimension.items()]).first()
    except Exception as exc:      # never lose the run over the extra counts: CatOS then estimates per dimension
        print(f"Couldn't count rows per dimension ({exc}); CatOS will estimate them.")
        by_dimension = {}
        totals = out.agg(*basics).first()

    def per_check(col):
        """check name -> rows that broke it, the columns, one example message."""
        if not col:
            return {}
        rows = (out.select(F.explode(F.col(col)).alias("e"))
                   .groupBy(F.col("e.name").alias("name"))
                   .agg(F.count(F.lit(1)).alias("rows"),
                        F.first("e.message", ignorenulls=True).alias("example"),
                        F.first("e.columns", ignorenulls=True).alias("columns"))
                   .collect())
        return {r["name"]: r for r in rows}

    found = {**per_check(warn), **per_check(err)}

    # Table-wide checks: compare one number here with one in the other table. Like DQX's dataset-level checks, a
    # failing one counts against every row (error) or only reports (warning). Only the two totals leave Databricks.
    rows_here = int(totals["rows"] or 0)
    table_wide = {}
    num = lambda v: f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"     # noqa: E731
    for c in wide:
        a, tol = args(c), float(args(c).get("tolerance_pct") or 0)
        other = spark.read.table(a["ref_table"])
        if fn(c) == "catos_rows_match":
            here, there, what = rows_here, other.count(), "rows"
        else:
            here = df.agg(F.sum(F.col(f"`{a['column']}`"))).first()[0] or 0
            there = other.agg(F.sum(F.col(f"`{a['ref_column']}`"))).first()[0] or 0
            here, there, what = float(here), float(there), f"total of {a['column']}"
        gap = abs(here - there) / abs(there) * 100 if there else (0.0 if here == 0 else 100.0)
        passed = gap <= tol
        table_wide[c["name"]] = {"passed": passed, "columns": [a["column"]] if a.get("column") else [],
                                 "example": None if passed else f"{what}: {num(here)} here, {num(there)} in {a['ref_table'].split('.', 1)[-1]} "
                                                                f"({gap:.2f}% apart; {tol:g}% allowed)"}
        print(f"{c['name']}: {'matches' if passed else 'does not match'} ({gap:.2f}% apart)")
    wide_fail = any(not v["passed"] and c.get("criticality", "error") != "warn" for c in wide for v in [table_wide[c["name"]]])
    wide_warn = any(not v["passed"] and c.get("criticality", "error") == "warn" for c in wide for v in [table_wide[c["name"]]])

    # Example messages quote the offending value. Numbers and dates are kept ("Value '36' ... not in range");
    # text values (names, emails) are masked so they never leave Databricks.
    import re
    _SAFE = re.compile(r"^-?[0-9][0-9.,:\- T+Z]*$")

    def masked(message):
        if not message:
            return message
        return re.sub(r"Value '([^']*)'",
                      lambda m: m.group(0) if _SAFE.match(m.group(1) or "") else "Value '•••'", message)
    summary = []
    for check in checks:
        name = check.get("name")
        if name in table_wide:
            t = table_wide[name]
            summary.append({"name": name, "criticality": check.get("criticality", "error"), "scope": "table",
                            "rows": 0 if t["passed"] else rows_here, "columns": t["columns"], "example": t["example"]})
            continue
        hit = found.get(name)
        summary.append({
            "name": name,
            "criticality": check.get("criticality", "error"),
            "rows": int(hit["rows"]) if hit else 0,
            "columns": list(hit["columns"] or []) if hit else [],
            "example": masked((hit["example"] or "")[:300]) if hit else None,
        })
    dims_out = {dim: int(totals[f"dim_{dim}"] or 0) for dim in by_dimension}
    for dim, idx in (positions or {}).items():      # a failing table-wide error check fails its whole dimension
        if any(isinstance(i, int) and 0 <= i < len(checks) and checks[i].get("name") in table_wide
               and not table_wide[checks[i]["name"]]["passed"] and checks[i].get("criticality", "error") != "warn" for i in idx):
            dims_out[str(dim)] = rows_here
    result = {"mode": "check", "rows": rows_here,
              "rows_failed": rows_here if wide_fail else int(totals["rows_failed"] or 0),
              "rows_warned": rows_here if wide_warn else int(totals["rows_warned"] or 0), "checks": summary,
              "dimensions": dims_out}

    # Failing rows. A sample comes back to CatOS (text masked unless show_text); every one goes to the
    # quarantine table if one is named. Rows failing a table-wide check aren't copied: the whole table failed.
    bad = out.filter(broken(err) | broken(warn))
    try:
        limit = max(0, min(int(dbutils.widgets.get("samples") or 0), 100))
    except ValueError:
        limit = 0
    show_text = (dbutils.widgets.get("show_text") or "").strip().lower() == "true"
    if limit:
        fields = [f for f in df.schema.fields if f.name in original
                  and not isinstance(f.dataType, (ArrayType, MapType, StructType, BinaryType))][:40]
        plain = (NumericType, DateType, TimestampType, BooleanType)

        def shown(f, v):
            if v is None:
                return None
            if isinstance(f.dataType, plain) or show_text:
                return str(v)[:120]
            return "•••" if str(v).strip() else ""
        picked = bad.select(*[F.col(f"`{f.name}`") for f in fields],
                            *([F.col(err).alias("_e")] if err else []), *([F.col(warn).alias("_w")] if warn else [])).limit(limit).collect()
        result["samples"] = {"columns": [f.name for f in fields], "masked": not show_text, "rows": [
            {"values": [shown(f, r[f.name]) for f in fields],
             "errors": sorted({e["name"] for e in (r["_e"] if err else None) or []}),
             "warnings": sorted({e["name"] for e in (r["_w"] if warn else None) or []})} for r in picked]}
    target = (dbutils.widgets.get("quarantine") or "").strip()
    if target:
        try:
            keep = [c for c in bad.columns if not c.startswith("_catos_")]
            (bad.select(*[F.col(f"`{c}`") for c in keep]).withColumn("_catos_checked_at", F.current_timestamp())
                .write.mode("append").option("mergeSchema", "true").saveAsTable(target))
            result["quarantine"] = {"table": target, "rows": int(totals["rows_bad"] or 0)}
        except Exception as exc:       # no write access, bad name: say so, keep the run
            result["quarantine"] = {"table": target, "error": str(exc)[:300]}
    print(f"{result['rows']} rows, {result['rows_failed']} with errors, {result['rows_warned']} with warnings")

# COMMAND ----------

# MAGIC %md ## Pipeline results (mode = collect, and alongside every check run)

# COMMAND ----------

def pipeline_runs() -> list:
    """Row counts the table's pipeline saved after each run (see "Check in motion" in CatOS), newest 50."""
    where = dbutils.widgets.get("results_table").strip()
    since = dbutils.widgets.get("results_since").strip()
    saved = spark.read.table(where).filter(F.col("table_name") == table)
    if since:
        saved = saved.filter(F.col("finished_at") > F.lit(since).cast("timestamp"))
    return [{"run_key": r["run_key"], "finished_at": r["at"], "result": r["result"]} for r in
            saved.orderBy(F.col("finished_at").desc()).limit(50)
                 .select("run_key", "result", F.date_format(F.to_utc_timestamp("finished_at", F.current_timezone()),
                                                            "yyyy-MM-dd'T'HH:mm:ss.SSS'Z'").alias("at")).collect()]


if mode == "collect":
    result = {"mode": "collect", "pipeline_runs": pipeline_runs()}       # a missing table fails the run, with Databricks' reason
    print(f"{len(result['pipeline_runs'])} pipeline results")
elif mode == "check" and dbutils.widgets.get("results_table").strip():
    try:
        result["pipeline_runs"] = pipeline_runs()
    except Exception as exc:       # the pipeline may not have run yet: the check run itself is fine
        print(f"Pipeline results skipped: {exc}")

# COMMAND ----------

# MAGIC %md ## Size and freshness (mode = details, and alongside every other run)

# COMMAND ----------

if mode == "details":
    out = []
    for item in unpack(dbutils.widgets.get("checks")):
        name = item.get("name") if isinstance(item, dict) else str(item)
        try:
            out.append({"name": name, **table_details(name)})
        except Exception as exc:        # views and tables we can't read: say so, carry on
            out.append({"name": name, "error": str(exc)[:200]})
    result = {"mode": "details", "tables": out}
    print(f"{len(out)} tables read")
else:
    try:
        result["details"] = table_details(table)
    except Exception as exc:
        print(f"Size and freshness skipped: {exc}")

# COMMAND ----------

dbutils.notebook.exit(json.dumps(result, default=str))
