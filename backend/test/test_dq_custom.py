"""Custom rules (combined conditions, checks against another table), error records and DQ in motion."""

import json
import time

import pytest

pytest.importorskip("fastapi")

from test.helpers import make_client  # noqa: E402

MODULES = "onboarding,catalog,admin,dq"


@pytest.fixture(autouse=True)
def fake_source(monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)


@pytest.fixture
def client(tmp_path):
    c = make_client(tmp_path, modules=MODULES)
    c.app.state.ctx.service("dq").runner_for("fake").delay = 0
    return c


def _tables(client) -> dict:
    """orders and order_items (schema sales) and customer_master (schema customers), all from one source."""
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    for schema in ("sales", "customers"):
        sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                    "schema_name": schema, "cadence": "manual"}).json()
        client.post(f"/api/schedules/{sched['id']}/scan")
    for run in client.get("/api/scans").json():
        client.post(f"/api/scans/{run['id']}/verify")
    return {t["table_name"]: t for t in client.get("/api/catalog/tables").json()}


def _finish(client, run_id):
    for _ in range(50):
        run = client.get(f"/api/dq/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.01)
    raise AssertionError("run never finished")


def test_combined_rule_joins_conditions_into_one_check(client):
    t = _tables(client)["orders"]
    body = {"kind": "combine", "join": "or", "dimension": "accuracy", "parts": [
        {"kind": "filled", "column": "currency"},
        {"kind": "one_of", "column": "currency", "allowed": ["INR", "it's"]},
        {"kind": "between", "column": "amount", "min_limit": 0, "max_limit": 100000}]}
    rule = client.post(f"/api/dq/tables/{t['id']}/checks", json=body).json()
    expr = rule["check"]["check"]["arguments"]["expression"]
    assert rule["check"]["check"]["function"] == "sql_expression" and rule["dimension"] == "accuracy"
    assert expr.startswith("(`currency` IS NOT NULL") and " OR (`currency` IN ('INR', 'it\\'s'))" in expr
    assert "`amount` BETWEEN 0 AND 100000" in expr
    # one dimension is picked for the user when every condition measures the same thing
    same = client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "combine", "parts": [
        {"kind": "between", "column": "amount", "min_limit": 1, "max_limit": 9}, {"kind": "one_of", "column": "currency", "allowed": ["INR"]}]}).json()
    assert same["dimension"] == "validity" and " AND " in same["check"]["check"]["arguments"]["expression"]
    # what's refused
    bad = [{"kind": "combine", "parts": [{"kind": "filled", "column": "currency"}]},                                  # one part
           {"kind": "combine", "parts": [{"kind": "filled", "column": "nope"}, {"kind": "filled", "column": "amount"}]},
           {"kind": "combine", "parts": [{"kind": "unique", "column": "amount"}, {"kind": "filled", "column": "amount"}]},
           {"kind": "combine", "parts": [{"kind": "filled", "column": "amount"}, {"kind": "recent", "column": "order_date", "days": 2}]},
           {"kind": "combine", "join": "xor", "parts": [{"kind": "filled", "column": "a"}, {"kind": "filled", "column": "b"}]}]
    for b in bad:
        assert client.post(f"/api/dq/tables/{t['id']}/checks", json=b).status_code == 400, b


def test_checks_against_a_table_in_another_schema(client):
    tables = _tables(client)
    orders, items, customers = tables["orders"], tables["order_items"], tables["customer_master"]
    keys = client.post(f"/api/dq/tables/{orders['id']}/checks", json={
        "kind": "match", "match": "keys", "columns": ["customer_id"], "ref_table_id": customers["id"], "ref_columns": ["customer_id"]}).json()
    assert keys["check"]["check"] == {"function": "catos_keys_exist", "arguments": {
        "columns": ["customer_id"], "ref_table": "retail_catalog.customers.customer_master", "ref_columns": ["customer_id"],
        "msg": "every customer_id exists in customers.customer_master"}}
    assert keys["dimension"] == "consistency"
    rows = client.post(f"/api/dq/tables/{orders['id']}/checks", json={
        "kind": "match", "match": "rows", "ref_table_id": items["id"], "tolerance_pct": 0, "criticality": "warn"}).json()
    totals = client.post(f"/api/dq/tables/{orders['id']}/checks", json={
        "kind": "match", "match": "totals", "column": "amount", "ref_table_id": items["id"], "ref_column": "quantity", "tolerance_pct": 1.5}).json()
    assert rows["dimension"] == "completeness" and totals["dimension"] == "accuracy"
    assert totals["check"]["check"]["arguments"]["tolerance_pct"] == 1.5
    for b in [{"kind": "match", "match": "keys", "columns": ["customer_id"], "ref_table_id": customers["id"], "ref_columns": ["nope"]},
              {"kind": "match", "match": "keys", "columns": ["customer_id"], "ref_table_id": orders["id"], "ref_columns": ["customer_id"]},
              {"kind": "match", "match": "rows", "ref_table_id": 99999},
              {"kind": "match", "match": "totals", "column": "amount", "ref_table_id": items["id"], "ref_column": "quantity", "tolerance_pct": 200},
              {"kind": "match", "match": "sizes", "ref_table_id": items["id"]}]:
        assert client.post(f"/api/dq/tables/{orders['id']}/checks", json=b).status_code in (400, 404), b

    # they run with the others; the table-wide ones say so
    done = _finish(client, client.post(f"/api/dq/tables/{orders['id']}/run").json()["id"])
    assert done["status"] == "success"
    by_name = {c["name"]: c for c in done["result"]["checks"]}
    assert by_name[rows["name"]]["scope"] == "table" and by_name[totals["name"]]["scope"] == "table"
    assert "scope" not in by_name[keys["name"]]

    # they're CatOS's own: the pipeline export leaves them out and says which
    p = client.get(f"/api/dq/tables/{orders['id']}/pipeline").json()
    assert p["count"] == 0 and set(p["skipped"]) == {keys["name"], rows["name"], totals["name"]}


def test_a_failing_table_wide_error_check_fails_every_row():
    from app.dq.runner import FakeRunner
    runner = FakeRunner(lambda t: [{"column_name": "amount", "data_type": "DOUBLE"}], delay=0)
    for n in range(12):         # the sample runner mismatches about one run in three
        out = runner._check("main.s.t", [{"name": "rows_ok", "criticality": "error",
                                          "check": {"function": "catos_rows_match", "arguments": {"ref_table": "main.o.t", "tolerance_pct": 0}}}], n)
        c = out["checks"][0]
        assert c["scope"] == "table"
        if c["rows"]:
            assert c["rows"] == out["rows"] == out["rows_failed"] and "% apart" in c["example"]
            return
    raise AssertionError("never mismatched")


def test_error_records_sample_masking_and_quarantine(client, tmp_path):
    t = _tables(client)["customer_master"]
    client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "filled", "column": "email"})
    client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "one_of", "column": "country", "allowed": ["IN"]})
    view = client.get(f"/api/dq/tables/{t['id']}").json()
    assert view["error_records"]["keep_samples"] is True and view["error_records"]["show_text"] is False

    run = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    s = run["result"]["samples"]
    assert s["masked"] is True and s["columns"][:2] == ["customer_id", "email"] and s["rows"]
    emails = {r["values"][1] for r in s["rows"]}
    assert emails <= {"•••", "", None}                             # text masked
    assert all(r["values"][0] is None or r["values"][0].lstrip("-").isdigit() for r in s["rows"])   # numbers kept
    assert all(r["errors"] or r["warnings"] for r in s["rows"])

    # quarantine table: name checked, run reports where the rows went
    for bad in ("sales", "a.b", "a.b.c;drop", t["full_name"]):
        assert client.put(f"/api/dq/tables/{t['id']}/error-records", json={"quarantine_table": bad}).status_code == 400, bad
    saved = client.put(f"/api/dq/tables/{t['id']}/error-records",
                       json={"keep_samples": True, "show_text": True, "quarantine_table": "retail_catalog.dq.customer_master_errors"}).json()
    assert saved["show_text"] is True and saved["quarantine_table"] == "retail_catalog.dq.customer_master_errors"
    run = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    assert run["result"]["quarantine"]["table"] == "retail_catalog.dq.customer_master_errors"
    assert run["result"]["samples"]["masked"] is False
    assert any(e["action"] == "dq.error_records" for e in client.get("/api/admin/audit").json()["items"])

    # real text values only reach people who manage quality; others see that rows exist
    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    ana = client.get(f"/api/dq/tables/{t['id']}", headers={"X-Dev-User": "ana@test.local"}).json()
    latest = next(r for r in ana["runs"] if r["kind"] == "check")
    assert latest["result"]["samples"] is None and latest["result"]["samples_hidden"] is True
    assert client.put(f"/api/dq/tables/{t['id']}/error-records", headers={"X-Dev-User": "ana@test.local"},
                      json={"show_text": False}).status_code == 403
    # only the latest run keeps its rows in the view
    mine = client.get(f"/api/dq/tables/{t['id']}").json()
    checks = [r for r in mine["runs"] if r["kind"] == "check"]
    assert checks[0]["result"]["samples"] and checks[1]["result"].get("samples") is None

    # off: no rows come back
    client.put(f"/api/dq/tables/{t['id']}/error-records", json={"keep_samples": False, "show_text": True})
    assert client.get(f"/api/dq/tables/{t['id']}").json()["error_records"]["show_text"] is False
    run = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    assert "samples" not in run["result"]


def test_pipeline_export_has_the_active_checks_and_code(client):
    t = _tables(client)["orders"]
    on = client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "filled", "column": "currency"}).json()
    off = client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "unique", "columns": ["order_id"]}).json()
    client.patch(f"/api/dq/rules/{off['id']}", json={"status": "off"})
    p = client.get(f"/api/dq/tables/{t['id']}/pipeline").json()
    assert [c["name"] for c in p["checks"]] == [on["name"]] and p["skipped"] == []
    assert "apply_checks_by_metadata_and_split" in p["snippet"] and on["name"] in p["snippet"]
    start = p["snippet"].index("r'''") + 4
    assert json.loads(p["snippet"][start:p["snippet"].index("'''", start)])[0]["name"] == on["name"]


def test_databricks_runner_sends_error_record_options():
    from test.test_dq import FakeApi, _runner
    api = FakeApi(state="RUNNING")
    _runner(api).start("check", "main.sales.orders", [{"name": "x", "check": {"function": "is_not_null"}}], None,
                       {"samples": 100, "show_text": False, "quarantine": "main.dq.orders_errors"})
    params = api.calls[0][3]["tasks"][0]["notebook_task"]["base_parameters"]
    assert params["samples"] == "100" and params["show_text"] == "false" and params["quarantine"] == "main.dq.orders_errors"
    api = FakeApi(state="RUNNING")
    _runner(api).start("profile", "main.sales.orders")
    assert "samples" not in api.calls[0][3]["tasks"][0]["notebook_task"]["base_parameters"]


def test_samples_are_trimmed_when_kept():
    from app.dq.service import DqService
    raw = {"columns": [f"c{i}" for i in range(60)], "masked": False,
           "rows": [{"values": ["x" * 500] * 60, "errors": ["a"], "warnings": []}] * 150}
    kept = DqService._samples(raw)
    assert len(kept["columns"]) == 40 and len(kept["rows"]) == 100 and len(kept["rows"][0]["values"][0]) == 120
    assert DqService._samples({"rows": "nope"}) is None and DqService._samples(None) is None


def test_one_rule_over_two_tables(client):
    tables = _tables(client)
    orders, items, customers = tables["orders"], tables["order_items"], tables["customer_master"]
    rule = client.post(f"/api/dq/tables/{orders['id']}/checks", json={
        "kind": "match", "match": "condition", "ref_table_id": items["id"], "columns": ["order_id"], "ref_columns": ["order_id"],
        "parts": [{"column": "amount", "operator": "=", "ref_column": "quantity", "agg": "sum", "tolerance_pct": 0.5}]}).json()
    args = rule["check"]["check"]["arguments"]
    assert rule["check"]["check"]["function"] == "catos_cross_condition" and rule["dimension"] == "consistency"
    assert args["ref_table"] == "retail_catalog.sales.order_items" and args["missing"] == "pass" and args["join"] == "and"
    assert args["parts"] == [{"column": "amount", "operator": "=", "ref_column": "quantity", "agg": "sum", "tolerance_pct": 0.5}]
    assert args["msg"] == "amount equals sum of quantity (within 0.5%) in sales.order_items per order_id"

    # across schemas, several conditions, unmatched rows fail
    two = client.post(f"/api/dq/tables/{orders['id']}/checks", json={
        "kind": "match", "match": "condition", "ref_table_id": customers["id"], "columns": ["customer_id"], "ref_columns": ["customer_id"],
        "join": "or", "missing": "fail", "parts": [
            {"column": "order_date", "operator": ">=", "ref_column": "created_at"},
            {"column": "currency", "operator": "<>", "ref_column": "country", "agg": "value"}]}).json()
    assert two["check"]["check"]["arguments"]["missing"] == "fail" and " or " in two["check"]["check"]["arguments"]["msg"]

    base = {"kind": "match", "match": "condition", "ref_table_id": items["id"], "columns": ["order_id"], "ref_columns": ["order_id"]}
    for parts, extra in [([], {}),                                                                                   # no condition
                         ([{"column": "amount", "operator": "=", "ref_column": "nope"}], {}),                      # not a column there
                         ([{"column": "amount", "operator": "~", "ref_column": "quantity"}], {}),
                         ([{"column": "amount", "operator": "=", "ref_column": "product_id", "agg": "sum"}], {}),  # text can't be summed
                         ([{"column": "currency", "operator": "=", "ref_column": "product_id", "tolerance_pct": 2}], {}),  # % on text
                         ([{"column": "amount", "operator": ">", "ref_column": "quantity", "tolerance_pct": 2}], {}),       # % needs "="
                         ([{"column": "amount", "operator": "=", "ref_column": "quantity", "agg": "avg"}], {}),
                         ([{"column": "amount", "operator": "=", "ref_column": "quantity"}], {"missing": "skip"}),
                         ([{"column": "amount", "operator": "=", "ref_column": "quantity"}], {"ref_columns": []})]:
        assert client.post(f"/api/dq/tables/{orders['id']}/checks", json={**base, "parts": parts, **extra}).status_code == 400, (parts, extra)

    done = _finish(client, client.post(f"/api/dq/tables/{orders['id']}/run").json()["id"])
    assert done["status"] == "success" and {rule["name"], two["name"]} <= {c["name"] for c in done["result"]["checks"]}
    assert set(client.get(f"/api/dq/tables/{orders['id']}/pipeline").json()["skipped"]) == {rule["name"], two["name"]}
