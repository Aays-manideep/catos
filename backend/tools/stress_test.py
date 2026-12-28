"""
CatOS stress test: fills the catalog with thousands of fake tables, times every page's API calls, has several
people edit at the same time, and checks nothing was duplicated or lost. Then it removes what it added.

Run from the backend folder, with the venv on:

    python -m tools.stress_test                      # a throw-away SQLite file (safe, nothing else touched)
    python -m tools.stress_test --tables 50000       # bigger
    python -m tools.stress_test --azure              # your Azure SQL from .env (asks first; cleans up after)

What it adds (Azure): one source called "zz-stress-test" with fake tables named zz_stress.*, plus a few data
products, notes, scores and audit entries about them. All of it is deleted at the end, also when a check
fails. If the run is killed half-way, run it again with --cleanup to remove the leftovers.
Nothing touches real sources, Databricks or Power BI: the tables are rows in CatOS's own database only.
"""

import argparse
import json
import os
import random
import statistics
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone

SOURCE = "zz-stress-test"
CATALOG = "zz_stress"
SEED_ACTOR = "stress-seed@catos.test"
COLS = ["id", "customer_id", "order_date", "amount", "currency", "status", "region", "channel", "created_at",
        "updated_at", "quantity", "discount", "tax", "notes", "product_id", "store_id", "is_active", "score",
        "source_file", "batch_id"]
TYPES = ["BIGINT", "BIGINT", "DATE", "DECIMAL(18,2)", "STRING", "STRING", "STRING", "STRING", "TIMESTAMP",
         "TIMESTAMP", "INT", "DOUBLE", "DOUBLE", "STRING", "BIGINT", "INT", "BOOLEAN", "DOUBLE", "STRING", "BIGINT"]
OK_MS, SLOW_MS = 500, 2000      # under 0.5 s feels instant; over 2 s people notice


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


# ---------------------------------------------------------------------------- set-up
def build(args):
    from app.core.database import make_database
    from app.main import create_app
    try:
        from app.core.config import Settings
    except ImportError:                            # a bare Python without the settings library: SQLite only
        if args.azure:
            sys.exit("Run this inside backend\\.venv (it needs pydantic-settings to read .env).")
        from types import SimpleNamespace
        Settings = lambda _env_file=None, **kw: SimpleNamespace(**{"admin_emails": "", "max_schemas_per_product": 2,  # noqa: E731
                                                                   "app_name": "stress", **kw})

    env = Settings()                                # reads .env (only for --azure and the admin email)
    admin = (env.admin_emails.split(",")[0].strip() if env.admin_emails else "") or "stress-admin@catos.test"
    overrides = dict(auth_mode="dev", dev_default_user=None, scheduler_enabled=False, admin_emails=admin,
                     modules="onboarding,catalog,admin,dq", enable_fake_source=True)
    if args.azure:
        settings = Settings(**overrides)
        if settings.database_backend != "azure_sql":
            sys.exit("--azure needs DATABASE_BACKEND=azure_sql (and the server and database) in .env")
    else:
        path = os.path.join(tempfile.mkdtemp(prefix="catos-stress-"), "stress.db")
        settings = Settings(_env_file=None, database_backend="sqlite", database_path=path, **overrides)
    db = make_database(settings)
    app = create_app(settings, db, start_background=False)
    return app, db, admin


def client_for(app, admin):
    from fastapi.testclient import TestClient
    return TestClient(app, headers={"X-Dev-User": admin})


def seed(db, n_tables: int, per_schema: int) -> dict:
    """Write the fake catalog straight into the tables (fast: thousands of rows per statement)."""
    from app.catalog.curation import table_key
    rnd = random.Random(7)
    now = datetime.now(timezone.utc)
    schemas = max(1, (n_tables + per_schema - 1) // per_schema)
    out = {"tables": [], "source_id": None}
    with db.connect() as c:
        sid = c.insert("source_systems", {"name": SOURCE, "source_type": "fake", "description": "stress test, safe to delete",
                                          "is_active": 0, "created_at": iso(now), "updated_at": iso(now)})
        out["source_id"] = sid
        made = 0
        for s in range(schemas):
            schema = f"schema_{s:04d}"
            cid = c.insert("cadence_sources", {"source_system_id": sid, "container": CATALOG, "schema_name": schema,
                                               "cadence": "manual", "is_active": 0, "created_at": iso(now)})
            run = c.insert("scan_runs", {"cadence_source_id": cid, "trigger_type": "manual", "status": "success",
                                         "review_status": "verified", "started_at": iso(now), "finished_at": iso(now)})
            count = min(per_schema, n_tables - made)
            rows = []
            for i in range(count):
                name = f"{rnd.choice(['fact', 'dim', 'stg', 'raw', 'agg'])}_{rnd.choice(['sales', 'orders', 'customers', 'stock', 'ledger', 'returns'])}_{made + i:06d}"
                desc = None if rnd.random() < 0.6 else f"Source description for {name}, refreshed nightly."
                rows.append((cid, run, sid, CATALOG, schema, name, f"{CATALOG}.{schema}.{name}", "table", "delta",
                             desc, None, 12, "current", iso(now)))
            c.insert_many("table_metadata", ("cadence_source_id", "scan_run_id", "source_system_id", "container",
                                             "schema_name", "table_name", "full_name", "asset_type", "format",
                                             "description", "location", "column_count", "status", "scanned_at"), rows)
            ids = c.rows("SELECT id, full_name FROM table_metadata WHERE cadence_source_id = ?", (cid,))
            c.insert_many("column_metadata", ("table_id", "column_name", "data_type", "nullable", "position", "description"),
                          [(t["id"], COLS[k], TYPES[k], 1, k + 1, None) for t in ids for k in range(12)])
            c.insert_many("tag_metadata", ("table_id", "tag_key", "tag_value"),
                          [(t["id"], "layer", rnd.choice(["bronze", "silver", "gold"])) for t in ids])
            names = [t["full_name"] for t in ids]
            c.insert_many("lineage_metadata", ("cadence_source_id", "scan_run_id", "source_full_name", "target_full_name",
                                               "source_type", "target_type", "last_seen", "status"),
                          [(cid, run, names[k - 1], names[k], "table", "table", iso(now), "current") for k in range(1, len(names), 3)])
            out["tables"] += ids
            made += count
            if s == 0 or s == 1:
                pid = c.insert("data_products", {"name": f"zz-stress product {s}", "description": "stress test",
                                                 "owner": "stress", "created_at": iso(now)})
                c.insert("data_product_schemas", {"data_product_id": pid, "cadence_source_id": cid})

        # 50 more products built from single tables, with regions and markets
        region = c.insert("markets", {"kind": "region", "name": "zz-stress region", "created_at": iso(now)})
        mkts = [c.insert("markets", {"kind": "market", "name": f"zz-stress market {k}", "region_id": region,
                                     "created_at": iso(now)}) for k in range(5)]
        for k in range(50):
            pid = c.insert("data_products", {"name": f"zz-stress product t{k:02d}", "purpose": "stress test",
                                             "refresh": "daily", "created_at": iso(now)})
            members = rnd.sample(out["tables"], k=min(20, len(out["tables"])))
            c.insert_many("data_product_assets", ("data_product_id", "source_system_id", "table_full_name", "table_key",
                                                  "added_by", "added_at"),
                          [(pid, sid, t["full_name"], table_key((sid, t["full_name"])), SEED_ACTOR, iso(now)) for t in members])
            c.insert_many("data_product_markets", ("data_product_id", "market_id"),
                          [(pid, region), (pid, rnd.choice(mkts))])

        # curation on 20% of tables, tags on 30%; DQ scores on 30%; one audit entry per table
        picked = rnd.sample(out["tables"], k=max(1, len(out["tables"]) // 5))
        c.insert_many("table_notes", ("source_system_id", "table_full_name", "table_key", "description", "description_by",
                                      "description_at", "badge", "version", "updated_by", "updated_at"),
                      [(sid, t["full_name"], table_key((sid, t["full_name"])), f"CatOS description of {t['full_name']}",
                        SEED_ACTOR, iso(now), rnd.choice([None, None, "certified", "deprecated"]), 1, SEED_ACTOR, iso(now))
                       for t in picked])
        tagged = rnd.sample(out["tables"], k=max(1, len(out["tables"]) * 3 // 10))
        c.insert_many("table_labels", ("source_system_id", "table_full_name", "table_key", "kind", "value", "value_key",
                                       "added_by", "added_at"),
                      [(sid, t["full_name"], table_key((sid, t["full_name"])), "tag", tag, tag, SEED_ACTOR, iso(now))
                       for t in tagged for tag in rnd.sample(["finance", "gold", "pii", "sales", "legacy"], k=2)])
        scored = rnd.sample(out["tables"], k=max(1, len(out["tables"]) * 3 // 10))
        runs = []
        for t in scored:
            for back in (2, 1):
                rows_checked = rnd.randint(1000, 500000)
                failed = int(rows_checked * rnd.uniform(0, 0.2))
                runs.append((sid, t["full_name"], "check", "success", "stress", iso(now - timedelta(days=back)),
                             iso(now - timedelta(days=back)), rows_checked, failed, 0,
                             round(100 * (rows_checked - failed) / rows_checked, 2)))
        c.insert_many("dq_runs", ("source_system_id", "table_full_name", "kind", "status", "started_by", "started_at",
                                  "finished_at", "rows_checked", "rows_failed", "rows_warned", "score"), runs)
        c.insert_many("dq_table_stats", ("source_system_id", "table_full_name", "size_bytes", "num_files", "row_count",
                                         "last_modified", "checked_at"),
                      [(sid, t["full_name"], rnd.randint(10**5, 10**10), rnd.randint(1, 400), rnd.randint(10, 10**7),
                        iso(now - timedelta(days=rnd.randint(0, 30))), iso(now)) for t in scored])
        c.insert_many("audit_log", ("at", "actor", "action", "target_type", "target_id", "target_name", "details"),
                      [(iso(now - timedelta(minutes=k)), SEED_ACTOR, rnd.choice(["table.describe", "table.badge", "table.tags"]),
                        "table", str(t["id"]), t["full_name"], json.dumps({"description": "seeded"}))
                       for k, t in enumerate(out["tables"])])
    return out


def cleanup(db) -> None:
    from app.onboarding.repository import OnboardingRepository
    with db.connect() as c:
        row = c.row("SELECT id FROM source_systems WHERE name = ?", (SOURCE,))
        for child in ("data_product_schemas", "data_product_assets", "data_product_markets", "domain_products"):
            c.execute(f"DELETE FROM {child} WHERE data_product_id IN "
                      "(SELECT id FROM data_products WHERE name LIKE 'zz-stress product %')")
        c.execute("DELETE FROM data_products WHERE name LIKE 'zz-stress product %'")
        c.execute("DELETE FROM markets WHERE name LIKE 'zz-stress %'")
        # the stress test's own audit entries (the app itself never deletes audit entries)
        c.execute("DELETE FROM audit_log WHERE actor = ? OR target_name LIKE ? OR target_name = ?",
                  (SEED_ACTOR, CATALOG + ".%", SOURCE))
    if row:
        OnboardingRepository(db).delete_source(row["id"])
        with db.connect() as c:
            c.execute("DELETE FROM audit_log WHERE target_name LIKE ? OR target_name = ?", (CATALOG + ".%", SOURCE))


# --------------------------------------------------------------------------- timing
results: list[tuple[str, float, str, str]] = []
QUERIES = {"n": 0}          # SQL statements sent, counted for the call being timed
ROUND_TRIP = {"ms": 0.0}    # one "SELECT 1" to the database and back


def count_queries() -> None:
    """Count every statement the app sends, so each call shows how many trips to the database it makes."""
    from app.core.database import Session
    original = Session.execute

    def counting(self, sql, params=()):
        QUERIES["n"] += 1
        return original(self, sql, params)
    Session.execute = counting


def measure_round_trip(db) -> float:
    with db.connect() as c:
        c.scalar("SELECT 1")                       # wake the connection first
        times = []
        for _ in range(10):
            t0 = time.perf_counter()
            c.scalar("SELECT 1")
            times.append((time.perf_counter() - t0) * 1000)
    ROUND_TRIP["ms"] = statistics.median(times)
    return ROUND_TRIP["ms"]


def timed(label: str, fn, repeat: int = 3, note: str = ""):
    times, last, queries = [], None, 0
    for _ in range(repeat):
        QUERIES["n"] = 0
        t0 = time.perf_counter()
        last = fn()
        times.append((time.perf_counter() - t0) * 1000)
        queries = QUERIES["n"]
    ms = statistics.median(times)
    verdict = "OK" if ms < OK_MS else "SLOW" if ms < SLOW_MS else "TOO SLOW"
    results.append((label, ms, verdict, note))
    travel = queries * ROUND_TRIP["ms"]
    print(f"  {verdict:<8} {ms:8.0f} ms  {queries:4d} queries (~{travel:6.0f} ms of that is travel)  "
          f"{label}{'  (' + note + ')' if note else ''}", flush=True)
    return last


def get_ok(client, url):
    r = client.get(url)
    if r.status_code != 200:
        raise AssertionError(f"GET {url} -> {r.status_code}: {str(r.json())[:200]}")
    return r.json()


def all_pages(client, url, page=1000):
    rows, offset = [], 0
    sep = "&" if "?" in url else "?"
    while True:
        batch = get_ok(client, f"{url}{sep}limit={page}&offset={offset}")
        rows += batch
        if len(batch) < page:
            return rows
        offset += page


def run(args):
    app, db, admin = build(args)
    print(f"\nCatOS stress test on {db.describe()}, acting as {admin}")
    if args.cleanup:
        cleanup(db); print("Removed what earlier stress runs added."); return 0
    with db.connect() as c:
        if c.row("SELECT id FROM source_systems WHERE name = ?", (SOURCE,)):
            sys.exit(f"A source named {SOURCE} is still there from an earlier run. Run with --cleanup first.")
    client = client_for(app, admin)
    failures: list[str] = []
    count_queries()
    rt = measure_round_trip(db)
    print(f"One trip to the database and back: {rt:.1f} ms"
          + ("  (from this computer; an app running in the same Azure region is usually 1-3 ms)" if args.azure else ""))
    try:
        t0 = time.perf_counter()
        seeded = seed(db, args.tables, args.per_schema)
        print(f"Seeded {len(seeded['tables']):,} tables ({len(seeded['tables']) * 12:,} columns) "
              f"in {time.perf_counter() - t0:.1f} s\n\nPage calls (median of 3):")
        some = random.Random(1).sample(seeded["tables"], k=min(20, len(seeded["tables"])))
        tid = some[0]["id"]

        everything = timed("Discover / Home: every table, page by page", lambda: all_pages(client, "/api/catalog/tables"),
                           note=f"{len(seeded['tables']):,} rows")
        if len(everything) < len(seeded["tables"]):
            failures.append(f"Discover returned {len(everything)} of {len(seeded['tables'])} tables")
        timed("Search by name", lambda: get_ok(client, "/api/catalog/tables?search=ledger_00&limit=200"))
        timed("Search by tag", lambda: get_ok(client, "/api/catalog/tables?search=finance&limit=200"))
        timed("Search with no match", lambda: get_ok(client, "/api/catalog/tables?search=nothing_like_this&limit=200"))
        timed("Table page", lambda: get_ok(client, f"/api/catalog/tables/{tid}"))
        timed("Lineage, every edge", lambda: all_pages(client, "/api/lineage"))
        timed("Header numbers (summary)", lambda: get_ok(client, "/api/summary"))
        timed("Data products page (52 products)", lambda: get_ok(client, "/api/data-products"))
        timed("Regions and markets", lambda: get_ok(client, "/api/markets"))
        timed("Domains", lambda: get_ok(client, "/api/domains"))
        timed("Access requests", lambda: get_ok(client, "/api/access-requests"))
        timed("DQ scores for the cards", lambda: get_ok(client, "/api/dq/scores"))
        timed("DQ size and freshness for the cards", lambda: get_ok(client, "/api/dq/stats"))
        timed("Data quality page (overview)", lambda: get_ok(client, "/api/dq/overview"))
        timed("DQ per product and domain", lambda: get_ok(client, "/api/dq/rollups"))
        timed("MyCat alerts", lambda: get_ok(client, "/api/dq/alerts"))
        timed("Audit log, first page", lambda: get_ok(client, "/api/admin/audit"))
        timed("Audit log, filtered by action", lambda: get_ok(client, "/api/admin/audit?action=table.badge"))
        timed("Audit log, searched", lambda: get_ok(client, f"/api/admin/audit?search={some[1]['full_name']}"))

        def edit_one():
            t = get_ok(client, f"/api/catalog/tables/{tid}")
            r = client.patch(f"/api/catalog/tables/{tid}/notes",
                             json={"description": f"Edited at {time.time()}", "version": t["curation"]["version"]})
            assert r.status_code == 200, r.json()
        timed("Edit a description (load + save)", edit_one)

        # ------------------------------------------------------------ people editing at once
        print(f"\n{args.users} people editing the same {len(some[:5])} tables at once, {args.rounds} rounds each:")
        counts = {"saved": 0, "conflict": 0, "error": 0}
        lock, errors = threading.Lock(), []
        barrier = threading.Barrier(args.users)

        def person(i):
            c = client_for(app, admin)
            rnd = random.Random(i)
            barrier.wait()
            for k in range(args.rounds):
                t = rnd.choice(some[:5])
                try:
                    page = get_ok(c, f"/api/catalog/tables/{t['id']}")
                    r = c.patch(f"/api/catalog/tables/{t['id']}/notes",
                                json={"description": f"person {i} round {k}", "tags": [f"p{i}"],
                                      "version": page["curation"]["version"]})
                    kind = "saved" if r.status_code == 200 else "conflict" if r.status_code == 409 else "error"
                    if kind == "error":
                        errors.append(f"{r.status_code}: {str(r.json())[:200]}")
                except Exception as exc:            # noqa: BLE001  (counted and shown below)
                    kind = "error"; errors.append(repr(exc)[:200])
                with lock:
                    counts[kind] += 1

        t0 = time.perf_counter()
        threads = [threading.Thread(target=person, args=(i,)) for i in range(args.users)]
        [t.start() for t in threads]; [t.join() for t in threads]
        took = time.perf_counter() - t0
        print(f"  {counts['saved']} saved, {counts['conflict']} told 'someone else changed this', "
              f"{counts['error']} errors, in {took:.1f} s")
        if counts["error"]:
            failures.append(f"{counts['error']} edits failed with errors, e.g. {errors[:2]}")

        # ------------------------------------------------------------ nothing duplicated or lost
        with db.connect() as c:
            dup_notes = c.scalar("SELECT COUNT(*) FROM (SELECT table_key FROM table_notes GROUP BY table_key "
                                 "HAVING COUNT(*) > 1) d")
            dup_labels = c.scalar("SELECT COUNT(*) FROM (SELECT table_key, kind, value_key FROM table_labels "
                                  "GROUP BY table_key, kind, value_key HAVING COUNT(*) > 1) d")
            logged = c.scalar("SELECT COUNT(*) FROM audit_log WHERE action = 'table.describe' AND actor = ? "
                              "AND target_name LIKE ?", (admin, CATALOG + ".%"))
        print(f"\nChecks:\n  duplicate note rows: {dup_notes}   duplicate tags: {dup_labels}   "
              f"description changes in the audit log: {logged} (saves: {counts['saved'] + 3})")
        if dup_notes or dup_labels:
            failures.append("duplicate rows found")
        if logged != counts["saved"] + 3:        # +3 = the timed single edits above
            failures.append(f"audit log has {logged} description changes for {counts['saved'] + 3} saves")
    finally:
        if args.keep:
            print("\n--keep: the fake tables are still there. Remove them with --cleanup.")
        else:
            cleanup(db)
            print("\nRemoved the fake tables and everything about them.")

    slow = [r for r in results if r[2] != "OK"]
    print("\nResult:", "PASSED" if not failures else "FAILED")
    for f in failures:
        print("  -", f)
    if slow:
        print(f"  {len(slow)} call(s) slower than {OK_MS} ms: " + "; ".join(f"{r[0]} {r[1]:.0f} ms" for r in slow))
    return 1 if failures else 0


def main():
    p = argparse.ArgumentParser(description="Stress test CatOS with fake tables.")
    p.add_argument("--tables", type=int, default=10000, help="how many fake tables (default 10,000)")
    p.add_argument("--per-schema", type=int, default=500, help="tables per schema (default 500)")
    p.add_argument("--users", type=int, default=8, help="people editing at once (default 8)")
    p.add_argument("--rounds", type=int, default=10, help="edits per person (default 10)")
    p.add_argument("--azure", action="store_true", help="use the Azure SQL database in .env (asks first)")
    p.add_argument("--keep", action="store_true", help="leave the fake tables in place afterwards")
    p.add_argument("--cleanup", action="store_true", help="only remove what an earlier run left behind")
    p.add_argument("--yes", action="store_true", help="don't ask before using Azure SQL")
    args = p.parse_args()
    if args.azure and not args.cleanup and not args.yes:
        answer = input(f"This adds {args.tables:,} fake tables to your Azure SQL database (source '{SOURCE}') and "
                       "removes them at the end. Type yes to go on: ")
        if answer.strip().lower() != "yes":
            print("Stopped. Nothing was changed."); return 0
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
