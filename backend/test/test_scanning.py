"""
Scanning module tests: real SQLite database (temp file) + fake connectors.
"""

from datetime import datetime, timedelta, timezone

import pytest

from test.helpers import Repos, plain
from app.core.database import Database
from app.core.connectors.models import LineageEdge
from app.core.connectors.base import ConnectorError, UnsupportedAssetError
from app.onboarding.diff import diff_snapshots
from app.core.connectors.fake import FakeConnector
from app.onboarding.scanner import ScanError, Scanner
from app.onboarding.scheduler import CadenceScheduler, next_run


@pytest.fixture
def repo(tmp_path):
    db = Database(str(tmp_path / "catalog.db"))
    db.init()
    return Repos(db)


@pytest.fixture
def scanner(repo):
    return Scanner(repo, connector_factory=lambda source_type: FakeConnector())


@pytest.fixture
def sales_schedule(repo):
    source = repo.create_source("Demo lake", "fake", "sample data")
    return repo.create_cadence(source["id"], "retail_catalog", "sales", "daily", next_run_at=None)


# ---------------------------------------------------------------- scanning

def test_scan_saves_pending_until_verified(repo, scanner, sales_schedule):
    run = scanner.scan(sales_schedule["id"])
    assert run["status"] == "success"
    assert run["review_status"] == "pending"
    assert run["tables_found"] == 2 and run["columns_found"] == 8
    assert run["lineage_found"] == 2  # fake connector's sample lineage

    # keep first: nothing is 'current' yet
    assert repo.list_tables(status="current") == []
    assert len(repo.list_tables(status="pending")) == 2

    # verify: pending becomes current
    repo.promote_run(run["id"], sales_schedule["id"])
    current = repo.list_tables(status="current")
    assert [t["full_name"] for t in current] == ["retail_catalog.sales.order_items", "retail_catalog.sales.orders"]
    detail = repo.get_table(current[1]["id"])
    assert [c["column_name"] for c in detail["columns"]][:2] == ["order_id", "customer_id"]
    assert len(detail["lineage"]) == 2
    assert repo.get_run(run["id"])["review_status"] == "verified"


def test_verify_overwrites_previous_metadata(repo, scanner, sales_schedule):
    first = scanner.scan(sales_schedule["id"])
    repo.promote_run(first["id"], sales_schedule["id"])
    second = scanner.scan(sales_schedule["id"])
    assert second["changes_found"] == 0          # same data -> no changes

    repo.promote_run(second["id"], sales_schedule["id"])
    assert len(repo.list_tables(status="current")) == 2   # replaced, not duplicated


def test_reject_keeps_current_metadata(repo, scanner, sales_schedule):
    first = scanner.scan(sales_schedule["id"])
    repo.promote_run(first["id"], sales_schedule["id"])
    second = scanner.scan(sales_schedule["id"])
    repo.reject_run(second["id"])
    assert len(repo.list_tables(status="current")) == 2
    assert repo.list_tables(status="pending") == []
    assert repo.get_run(second["id"])["review_status"] == "rejected"


def test_new_scan_supersedes_unreviewed_one(repo, scanner, sales_schedule):
    first = scanner.scan(sales_schedule["id"])
    second = scanner.scan(sales_schedule["id"])
    assert repo.get_run(first["id"])["review_status"] == "superseded"
    assert len(repo.list_tables(status="pending")) == 2   # only the newest scan's rows


def test_failed_scan_is_recorded_with_reason(repo, sales_schedule):
    class Broken(FakeConnector):
        def list_assets(self, container, schema):
            raise ConnectorError("Could not list tables: permission denied")

    run = Scanner(repo, connector_factory=lambda t: Broken()).scan(sales_schedule["id"])
    assert run["status"] == "failed"
    assert "permission denied" in run["error"]


def test_unreadable_columns_and_lineage_errors_do_not_fail_scan(repo, sales_schedule):
    class Partial(FakeConnector):
        def get_columns(self, asset_id):
            if asset_id.endswith("order_items"):
                raise UnsupportedAssetError("no column metadata")
            return super().get_columns(asset_id)

        def get_lineage(self, container, schema):
            raise ConnectorError("no access to system.access")

    run = Scanner(repo, connector_factory=lambda t: Partial()).scan(sales_schedule["id"])
    assert run["status"] == "success"
    assert "Columns unavailable for 1 asset(s): order_items" in run["notes"]
    assert "Lineage skipped" in run["notes"]


def test_unknown_schedule_raises(scanner):
    with pytest.raises(ScanError):
        scanner.scan(999)


# ------------------------------------------------------------------- diff

def test_diff_detects_added_removed_and_changed():
    current = {
        "a.b.orders": {"columns": {"id": {"data_type": "BIGINT"}, "amount": {"data_type": "INT"}}},
        "a.b.old": {"columns": {}},
    }
    pending = {
        "a.b.orders": {"columns": {"id": {"data_type": "BIGINT"}, "amount": {"data_type": "DECIMAL"},
                                   "currency": {"data_type": "STRING"}}},
        "a.b.new": {"columns": {}},
    }
    d = diff_snapshots(current, pending)
    assert d["added_tables"] == ["a.b.new"]
    assert d["removed_tables"] == ["a.b.old"]
    assert d["changed_tables"][0]["added_columns"] == ["currency"]
    assert d["changed_tables"][0]["type_changes"] == [{"column": "amount", "from": "INT", "to": "DECIMAL"}]
    assert d["change_count"] == 3
    assert diff_snapshots({}, pending)["is_first_scan"] is True


# --------------------------------------------------------------- cadence

def test_next_run_per_cadence():
    t = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    assert next_run("manual", t) is None
    assert next_run("hourly", t) == "2026-12-03T11:00:00+00:00"
    assert next_run("daily", t) == "2026-12-04T10:00:00+00:00"
    assert next_run("weekly", t) == "2026-12-10T10:00:00+00:00"


def test_scheduler_runs_only_due_active_schedules(repo, scanner):
    src = repo.create_source("Demo", "fake")
    now = datetime.now(timezone.utc)
    past = (now - timedelta(minutes=1)).isoformat(timespec="seconds")
    future = (now + timedelta(hours=1)).isoformat(timespec="seconds")
    due = repo.create_cadence(src["id"], "retail_catalog", "sales", "hourly", next_run_at=past)
    repo.create_cadence(src["id"], "retail_catalog", "customers", "hourly", next_run_at=future)
    paused = repo.create_cadence(src["id"], "finance_catalog", "ledger", "hourly", next_run_at=past)
    repo.update_cadence(paused["id"], is_active=False)

    ran = CadenceScheduler(repo, scanner).tick(now)
    assert ran == [due["id"]]
    assert repo.get_cadence(due["id"])["next_run_at"] > now.isoformat()   # rescheduled ~1h later


# ---------------------------------------------------------- data products

def test_data_product_mixes_schemas_from_different_sources(repo):
    a = repo.create_source("Lake A", "fake")
    b = repo.create_source("Warehouse B", "snowflake")
    s1 = repo.create_cadence(a["id"], "retail_catalog", "sales", "manual", None)
    s2 = repo.create_cadence(b["id"], "SALES_DB", "PUBLIC", "manual", None)
    product = repo.create_product("Sales 360", "orders + warehouse", "Manideep", [s1["id"], s2["id"]])
    assert [s["source_name"] for s in product["schemas"]] == ["Lake A", "Warehouse B"]
    assert repo.summary()["data_products"] == 1


# ------------------------------------------------------- unity lineage

def test_unity_lineage_reads_system_table():
    from types import SimpleNamespace as NS

    from app.core.connectors.unity import UnityCatalogConnector

    captured = {}

    def execute_statement(statement, warehouse_id, wait_timeout, parameters=None):
        captured["sql"], captured["wh"], captured["params"] = statement, warehouse_id, parameters
        return NS(status=NS(state="SUCCEEDED", error=None),
                  result=NS(data_array=[["main.raw.orders", "main.sales.orders", "TABLE", "TABLE", "2026-12-01"]]))

    client = NS(statement_execution=NS(execute_statement=execute_statement))
    edges = UnityCatalogConnector(client, warehouse_id="wh-1").get_lineage("main", "sales")
    assert edges == [LineageEdge(source="main.raw.orders", target="main.sales.orders", source_type="TABLE",
                                 target_type="TABLE", last_seen="2026-12-01")]
    assert "system.access.table_lineage" in captured["sql"] and captured["wh"] == "wh-1"
    assert "'main'" not in captured["sql"] and plain(captured["params"]) == [{"name": "catalog", "value": "main"}, {"name": "schema", "value": "sales"}]


def test_unity_lineage_without_warehouse_uses_rest_api():
    """No SQL warehouse: one Data Lineage REST call per table; A->B seen from both sides is one edge."""
    from types import SimpleNamespace as NS

    from app.core.connectors.unity import UnityCatalogConnector

    def table(name):
        return NS(name=name, full_name=f"main.sales.{name}", table_type=None, data_source_format=None,
                  storage_location=None, comment=None)

    info = lambda name, ts: {"tableInfo": {"catalog_name": "main", "schema_name": "sales", "name": name,
                                           "table_type": "TABLE", "lineage_timestamp": ts}}
    replies = {"main.sales.orders": {"downstreams": [info("daily", "2026-12-01")]},
               "main.sales.daily": {"upstreams": [info("orders", "2026-12-02"), {"notebookInfos": [{"notebook_id": 7}]}]}}
    calls = []

    def do(method, path, body):
        calls.append((method, path, body["table_name"]))
        return replies.get(body["table_name"], {})

    client = NS(tables=NS(list=lambda **kw: [table("orders"), table("daily")]), api_client=NS(do=do))
    edges = UnityCatalogConnector(client).get_lineage("main", "sales")
    assert [(e.source, e.target, e.last_seen) for e in edges] == [("main.sales.orders", "main.sales.daily", "2026-12-02")]
    assert {c[1] for c in calls} == {"/api/2.0/lineage-tracking/table-lineage"} and len(calls) == 2


# ------------------------------------------------- clicking Verify more than once
def test_verifying_twice_keeps_the_catalog(repo, scanner, sales_schedule):
    """Bug seen on Azure SQL: a second Verify click deleted the rows the first click promoted."""
    run = scanner.scan(sales_schedule["id"])
    assert repo.promote_run(run["id"], sales_schedule["id"]) is True
    assert repo.promote_run(run["id"], sales_schedule["id"]) is False     # second click: no-op
    assert len(repo.list_tables(status="current")) == 2
    assert repo.reject_run(run["id"]) is False                            # can't reject after verify
    assert len(repo.list_tables(status="current")) == 2


def test_verify_clicks_at_the_same_moment_keep_the_catalog(repo, scanner, sales_schedule):
    import threading
    run = scanner.scan(sales_schedule["id"])
    results, start = [], threading.Barrier(5)

    def click():
        start.wait()
        results.append(repo.promote_run(run["id"], sales_schedule["id"]))

    threads = [threading.Thread(target=click) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, False, False, True]          # exactly one did the work
    assert len(repo.list_tables(status="current")) == 2


def test_verifying_a_rescan_still_replaces_the_old_rows(repo, scanner, sales_schedule):
    first = scanner.scan(sales_schedule["id"])
    repo.promote_run(first["id"], sales_schedule["id"])
    second = scanner.scan(sales_schedule["id"])
    repo.promote_run(second["id"], sales_schedule["id"])
    current = repo.list_tables(status="current")
    assert len(current) == 2 and {t["scan_run_id"] for t in current} == {second["id"]}


def test_unity_tags_read_every_page():
    """Entity Tag Assignments API: an empty page can still have a next_page_token."""
    from types import SimpleNamespace as NS

    from app.core.connectors.unity import UnityCatalogConnector

    pages = [{"tag_assignments": [{"tag_key": "domain", "tag_value": "Inventory"}], "next_page_token": "p2"},
             {"tag_assignments": [], "next_page_token": "p3"},
             {"tag_assignments": [{"tag_key": "pii"}]}]
    calls = []

    def do(method, path, query=None):
        calls.append((path, query))
        return pages[len(calls) - 1]

    tags = UnityCatalogConnector(NS(api_client=NS(do=do))).get_tags("main.sales.orders")
    assert tags == {"domain": "Inventory", "pii": ""}
    assert calls[0] == ("/api/2.1/unity-catalog/entity-tag-assignments/tables/main.sales.orders/tags", None)
    assert calls[2][1] == {"page_token": "p3"}


def test_restart_only_fails_this_copys_running_scans(repo, sales_schedule):
    # Laptop and Azure share one database: Azure restarting must not fail the scan the laptop is running.
    mine = repo.create_run(sales_schedule["id"], "manual")                       # started by this copy
    with repo.db.connect() as c:
        laptop = c.insert("scan_runs", {"cadence_source_id": sales_schedule["id"], "trigger_type": "manual",
                                        "status": "running", "started_at": "2026-12-16T10:00:00", "started_on": "LAPTOP-1"})
        old = c.insert("scan_runs", {"cadence_source_id": sales_schedule["id"], "trigger_type": "manual",
                                     "status": "running", "started_at": "2026-12-01T10:00:00"})  # from before this change
    assert repo.fail_stale_runs() == 2
    with repo.db.connect() as c:
        status = {r["id"]: r["status"] for r in c.rows("SELECT id, status FROM scan_runs")}
    assert status[mine["id"]] == "failed" and status[old] == "failed" and status[laptop] == "running"
