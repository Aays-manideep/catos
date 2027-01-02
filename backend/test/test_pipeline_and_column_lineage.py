"""Results of checks run inside a pipeline, and column-level lineage."""

import ast
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from test.helpers import make_client, plain  # noqa: E402
from test.test_dq_custom import MODULES, _finish, _tables  # noqa: E402


@pytest.fixture(autouse=True)
def fake_source(monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)


@pytest.fixture
def client(tmp_path):
    c = make_client(tmp_path, modules=MODULES)
    c.app.state.ctx.service("dq").runner_for("fake").delay = 0
    return c


def test_pipeline_results_are_picked_up_and_never_change_the_tables_score(client):
    t = _tables(client)["orders"]
    url = f"/api/dq/tables/{t['id']}"
    client.post(f"{url}/checks", json={"kind": "filled", "column": "currency"})
    _finish(client, client.post(f"{url}/run").json()["id"])
    score = client.get(url).json()["score"]

    assert client.post(f"{url}/pipeline/collect").status_code == 400            # nowhere to read from yet
    for bad in ("x", "a.b", "a.b.c; drop table x", t["full_name"]):
        assert client.put(f"{url}/pipeline", json={"results_table": bad}).status_code == 400, bad
    p = client.put(f"{url}/pipeline", json={"results_table": "retail_catalog.dq.pipeline_results"}).json()
    assert p["results_table"] == "retail_catalog.dq.pipeline_results" and 'RESULTS = "retail_catalog.dq.pipeline_results"' in p["snippet"]
    ast.parse(p["snippet"])                                                     # it is valid Python

    run = _finish(client, client.post(f"{url}/pipeline/collect").json()["id"])
    assert run["status"] == "success" and run["result"]["found"] == 8
    v = client.get(url).json()
    assert len(v["pipeline"]["runs"]) == 8 and v["pipeline"]["runs"][0]["checks"][0]["name"]
    assert v["score"] == score and all(r["kind"] != "pipeline" for r in v["runs"])
    dates = [r["finished_at"] for r in v["pipeline"]["runs"]]
    assert dates == sorted(dates, reverse=True)

    # a normal check run brings new pipeline results along
    _finish(client, client.post(f"{url}/run").json()["id"])
    assert len(client.get(url).json()["pipeline"]["runs"]) == 9
    # changing where failing rows go keeps the results table
    client.put(f"{url}/error-records", json={"keep_samples": True})
    assert client.get(url).json()["pipeline"]["results_table"] == "retail_catalog.dq.pipeline_results"

    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    ana = {"X-Dev-User": "ana@test.local"}
    assert client.put(f"{url}/pipeline", headers=ana, json={"results_table": ""}).status_code == 403
    assert client.post(f"{url}/pipeline/collect", headers=ana).status_code == 403


def test_pipeline_results_are_checked_before_they_are_kept(client):
    t = _tables(client)["orders"]
    svc = client.app.state.ctx.service("dq")
    run = {"source_system_id": t["source_system_id"], "table_full_name": t["full_name"]}
    good = {"run_key": "r1", "finished_at": "2026-12-30T10:00:00+05:30",
            "result": '{"rows": 10, "rows_failed": 99, "rows_warned": -4, "checks": [{"name": "a", "rows": 3}], "pipeline": "p"}'}
    found = [good, dict(good), {"run_key": "r2"}, {"run_key": "r3", "finished_at": "not a date", "result": {}},
             {"run_key": "r4", "finished_at": "2026-12-30T10:00:00Z", "result": "[1]"}, "junk"]
    assert svc._keep_pipeline_runs(run, found) == 1          # the repeat and the four unreadable ones are left out
    assert svc._keep_pipeline_runs(run, "nope") == 0
    kept = svc.repo.pipeline_runs(t["source_system_id"], t["full_name"])[0]
    assert kept["finished_at"] == "2026-12-30T04:30:00+00:00"
    assert (kept["rows_checked"], kept["rows_failed"], kept["rows_warned"]) == (10, 10, 0)


def test_pipeline_code_survives_awkward_text(client):
    t = _tables(client)["orders"]
    client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "one_of", "column": "currency", "allowed": ["it's", "a'''b", 'q"q', "back\\slash"]})
    p = client.get(f"/api/dq/tables/{t['id']}/pipeline").json()
    tree = ast.parse(p["snippet"])
    call = next(n.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == "CHECKS")
    import json
    assert json.loads(ast.literal_eval(call.args[0])) == p["checks"]


def test_column_lineage_is_read_then_kept(client):
    tables = _tables(client)
    t = tables["orders"]
    url = f"/api/catalog/tables/{t['id']}/column-lineage"
    first = client.get(url).json()
    assert first["supported"] and first["can_read"] and first["read_at"] is None and first["upstream"] == []
    got = client.post(url).json()
    assert got["read_at"] and got["upstream"]
    ups = {(e["table"], e["other_column"], e["column"]) for e in got["upstream"]}
    assert ("retail_catalog.customers.customer_master", "customer_id", "customer_id") in ups
    assert all(e["table_id"] for e in got["upstream"])                         # both tables are in the catalog
    assert client.get(url).json()["upstream"] == got["upstream"]
    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    assert client.get(url, headers={"X-Dev-User": "ana@test.local"}).json()["can_read"] is False
    assert client.post(url, headers={"X-Dev-User": "ana@test.local"}).status_code == 403


def _response(rows):
    return SimpleNamespace(status=SimpleNamespace(state="SUCCEEDED", error=None), result=SimpleNamespace(data_array=rows))


def test_unity_column_lineage_with_a_warehouse():
    from app.core.connectors.unity import UnityCatalogConnector
    seen = {}

    def execute(statement, warehouse_id, wait_timeout, parameters):
        seen.update(sql=statement, params=parameters)
        return _response([["c.s.a", "x", "c.s.it's", "y", "2026-12-30 01:00:00"]])
    conn = UnityCatalogConnector(SimpleNamespace(statement_execution=SimpleNamespace(execute_statement=execute)), warehouse_id="w")
    out = conn.get_column_lineage("c.s.it's", ["y"])
    assert out["edges"] == [{"source_table": "c.s.a", "source_column": "x", "target_table": "c.s.it's", "target_column": "y",
                             "last_seen": "2026-12-30 01:00:00"}]
    assert "system.access.column_lineage" in seen["sql"] and "it's" not in seen["sql"]
    assert plain(seen["params"]) == [{"name": "table", "value": "c.s.it's"}]


def test_unity_column_lineage_without_a_warehouse():
    from app.core.connectors.unity import UnityCatalogConnector
    calls = []

    def do(method, path, body=None, **kw):
        calls.append((path, body))
        if body["column_name"] == "total":
            return {"upstream_cols": [{"name": "amount", "catalog_name": "c", "schema_name": "s", "table_name": "lines"}, {"name": "f"}],
                    "downstream_cols": [{"name": "sales", "catalog_name": "c", "schema_name": "g", "table_name": "kpi"}]}
        return {}
    conn = UnityCatalogConnector(SimpleNamespace(api_client=SimpleNamespace(do=do)))
    edges = conn.get_column_lineage("c.s.orders", ["id", "total"])["edges"]
    assert [(e["source_table"], e["source_column"], e["target_table"], e["target_column"]) for e in edges] == [
        ("c.s.lines", "amount", "c.s.orders", "total"), ("c.s.orders", "total", "c.g.kpi", "sales")]
    assert calls[0] == ("/api/2.0/lineage-tracking/column-lineage", {"table_name": "c.s.orders", "column_name": "id"})
