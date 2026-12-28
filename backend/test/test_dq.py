"""Data quality (DQX): suggestions, accepting, running, scores, and the Databricks job calls."""

import gzip
import base64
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
    c.app.state.ctx.service("dq").runner_for("fake").delay = 0     # sample results at once
    return c


def _table(client) -> dict:
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                "schema_name": "sales", "cadence": "manual"}).json()
    client.post(f"/api/schedules/{sched['id']}/scan")
    run = client.get("/api/scans").json()[0]
    client.post(f"/api/scans/{run['id']}/verify")
    return client.get("/api/catalog/tables").json()[0]


def _finish(client, run_id):
    for _ in range(20):
        run = client.get(f"/api/dq/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.01)
    raise AssertionError("run never finished")


def test_suggest_accept_run_and_score(client):
    t = _table(client)
    view = client.get(f"/api/dq/tables/{t['id']}").json()
    assert view["setup"]["ready"] is True and view["can_manage"] is True and view["rules"] == [] and view["score"] is None

    # nothing to run yet
    assert client.post(f"/api/dq/tables/{t['id']}/run").status_code == 400

    # 1. DQX suggests checks
    run = client.post(f"/api/dq/tables/{t['id']}/suggest").json()
    assert run["status"] == "running" and run["kind"] == "profile"
    done = _finish(client, run["id"])
    assert done["status"] == "success" and "suggested" in done["message"]
    rules = client.get(f"/api/dq/tables/{t['id']}").json()["rules"]
    assert rules and all(r["status"] == "suggested" and r["origin"] == "profiler" for r in rules)

    # suggesting again doesn't duplicate checks the table already has
    client.patch(f"/api/dq/rules/{rules[0]['id']}", json={"status": "active"})
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    again = client.get(f"/api/dq/tables/{t['id']}").json()["rules"]
    assert len(again) == len(rules)

    # 2. accept the rest, edit one, run
    assert client.post(f"/api/dq/tables/{t['id']}/accept").json()["accepted"] == len(rules) - 1
    edited = client.patch(f"/api/dq/rules/{rules[0]['id']}", json={"criticality": "warn",
                          "arguments": dict(rules[0]["check"]["check"]["arguments"])}).json()
    assert edited["criticality"] == "warn" and edited["origin"] == "edited"
    check = client.post(f"/api/dq/tables/{t['id']}/run").json()
    assert client.post(f"/api/dq/tables/{t['id']}/run").status_code in (202, 409)
    result = _finish(client, check["id"])
    assert result["status"] == "success" and result["rows_checked"] > 0
    assert result["score"] == round(100 * (result["rows_checked"] - result["rows_failed"]) / result["rows_checked"], 2)
    assert {c["name"] for c in result["result"]["checks"]} == {r["name"] for r in rules}

    # 3. the score shows up for the cards and the overview
    scores = client.get("/api/dq/scores").json()
    assert scores[str(t["id"])]["score"] == result["score"]
    overview = client.get("/api/dq/overview").json()
    assert overview[0]["table_id"] == t["id"] and overview[0]["active"] == len(rules)


def test_rule_validation_and_delete(client):
    t = _table(client)
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    rule = client.get(f"/api/dq/tables/{t['id']}").json()["rules"][0]
    assert client.patch(f"/api/dq/rules/{rule['id']}", json={"criticality": "fatal"}).status_code == 400
    assert client.patch(f"/api/dq/rules/{rule['id']}", json={"status": "maybe"}).status_code == 400
    assert client.patch(f"/api/dq/rules/{rule['id']}", json={"arguments": {"min_limit": 1}}).status_code == 400
    assert client.delete(f"/api/dq/rules/{rule['id']}").status_code == 204
    assert client.delete(f"/api/dq/rules/{rule['id']}").status_code == 404


def test_analyst_can_see_but_not_change(client, tmp_path):
    t = _table(client)
    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    ana = {"X-Dev-User": "ana@test.local"}
    view = client.get(f"/api/dq/tables/{t['id']}", headers=ana).json()
    assert view["can_manage"] is False
    assert client.post(f"/api/dq/tables/{t['id']}/suggest", headers=ana).status_code == 403


def test_deleting_the_source_removes_its_checks(client):
    t = _table(client)
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    dq = client.app.state.ctx.service("dq").repo
    assert dq.rule_counts()
    client.delete(f"/api/sources/{t['source_system_id']}")
    assert dq.rule_counts() == [] and dq.score_history() == []


# ------------------------------------------------------------ the Databricks side
class FakeApi:
    """Answers the Jobs API like Databricks would, and remembers what it was sent."""

    def __init__(self, state="TERMINATED", result="SUCCESS", output=None):
        self.calls = []
        self.state, self.result, self.output = state, result, output

    def do(self, method, path, query=None, body=None):
        self.calls.append((method, path, query, body))
        if path.endswith("/runs/submit"):
            return {"run_id": 11}
        if path.endswith("/runs/get"):
            return {"run_page_url": "https://adb/run/11", "state": {"life_cycle_state": self.state, "result_state": self.result,
                                                                    "state_message": "boom"}, "tasks": [{"run_id": 12}]}
        if path.endswith("/runs/get-output"):
            assert query == {"run_id": 12}       # the task's run, not the parent
            return self.output or {}
        raise AssertionError(path)


def _runner(api, cluster=None):
    from types import SimpleNamespace
    from app.dq.runner import DatabricksRunner
    return DatabricksRunner(SimpleNamespace(api_client=api), "/Workspace/catos_dqx", cluster)


def test_databricks_runner_submits_a_notebook_run():
    api = FakeApi(state="RUNNING")
    runner = _runner(api)
    run_id, url = runner.start("check", "main.sales.orders", [{"name": "qty", "check": {"function": "is_not_null"}}])
    assert (run_id, url) == ("11", "https://adb/run/11")
    body = api.calls[0][3]
    task = body["tasks"][0]
    assert task["notebook_task"]["notebook_path"] == "/Workspace/catos_dqx"
    assert task["notebook_task"]["base_parameters"]["mode"] == "check"
    assert json.loads(task["notebook_task"]["base_parameters"]["checks"])[0]["name"] == "qty"
    assert "existing_cluster_id" not in task and runner.compute == "serverless"
    assert runner.poll("11").state == "running"

    on_cluster = FakeApi()
    _runner(on_cluster, "0101-abc").start("profile", "main.sales.orders")
    assert on_cluster.calls[0][3]["tasks"][0]["existing_cluster_id"] == "0101-abc"


def test_databricks_runner_reads_results_and_failures():
    ok = FakeApi(output={"notebook_output": {"result": json.dumps({"mode": "check", "rows": 10, "rows_failed": 1})}})
    poll = _runner(ok).poll("11")
    assert poll.state == "success" and poll.result["rows"] == 10

    failed = FakeApi(result="FAILED", output={"error": "AnalysisException: table not found"})
    poll = _runner(failed).poll("11")
    assert poll.state == "failed" and "table not found" in poll.message

    empty = FakeApi(output={"notebook_output": {}})
    assert _runner(empty).poll("11").state == "failed"


def test_long_check_lists_are_packed():
    from app.core.errors import BadRequest
    from app.dq.runner import PARAM_LIMIT, pack_checks
    checks = [{"name": f"c{i}", "criticality": "error", "check": {"function": "is_not_null", "arguments": {"column": f"col_{i}"}}}
              for i in range(200)]
    packed = pack_checks(checks)
    assert packed.startswith("gz:") and len(packed) <= PARAM_LIMIT
    assert json.loads(gzip.decompress(base64.b64decode(packed[3:]))) == checks
    with pytest.raises(BadRequest):
        pack_checks([{"name": base64.b64encode(bytes([i % 256]) * 50).decode() + str(i)} for i in range(4000)])


def test_unity_tables_need_the_notebook_path(tmp_path):
    from app.core.errors import Unavailable
    from app.dq.runner import DatabricksRunner
    from test.helpers import make_settings
    with pytest.raises(Unavailable, match="DQX_NOTEBOOK_PATH"):
        DatabricksRunner.from_settings(make_settings(modules=MODULES))


def test_suggest_also_profiles_columns(client):
    t = _table(client)
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    profile = client.get(f"/api/dq/tables/{t['id']}").json()["profile"]
    assert profile["rows"] > 0 and profile["profiled_at"]
    assert {c["name"] for c in profile["columns"]} == {c["column_name"] for c in client.get(f"/api/catalog/tables/{t['id']}").json()["columns"]}


def test_schedules_run_checks_by_themselves(client):
    from datetime import datetime, timedelta, timezone
    t = _table(client)
    # nothing to run yet -> can't schedule
    assert client.put(f"/api/dq/tables/{t['id']}/schedule", json={"cadence": "daily"}).status_code == 400
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    client.post(f"/api/dq/tables/{t['id']}/accept")
    assert client.put(f"/api/dq/tables/{t['id']}/schedule", json={"cadence": "hourly"}).status_code == 400
    sched = client.put(f"/api/dq/tables/{t['id']}/schedule", json={"cadence": "daily"}).json()["schedule"]
    assert sched["cadence"] == "daily"
    assert client.get(f"/api/dq/tables/{t['id']}").json()["schedule"]["cadence"] == "daily"

    svc = client.app.state.ctx.service("dq")
    assert svc.run_due() == []                                       # not due yet
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
    started = svc.run_due(tomorrow)
    assert len(started) == 1
    assert svc.finish_running() == 0                                 # the sample run finishes at once
    run = client.get(f"/api/dq/runs/{started[0]}").json()
    assert run["status"] == "success" and run["started_by"] == "schedule"
    assert svc.run_due(tomorrow) == []                               # moved on to the day after

    from app.dq.scheduler import DqScheduler
    assert 60 <= DqScheduler(svc).tick(tomorrow) <= 6 * 3600

    assert client.put(f"/api/dq/tables/{t['id']}/schedule", json={"cadence": None}).json()["schedule"] is None
    client.delete(f"/api/sources/{t['source_system_id']}")
    assert svc.repo.next_schedule_at() is None


def test_analyst_cannot_schedule(client):
    t = _table(client)
    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    r = client.put(f"/api/dq/tables/{t['id']}/schedule", json={"cadence": "daily"}, headers={"X-Dev-User": "ana@test.local"})
    assert r.status_code == 403


def test_size_and_freshness(client):
    t = _table(client)
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])   # every run reports it too
    stats = client.get("/api/dq/stats").json()[str(t["id"])]
    assert stats["row_count"] > 0 and stats["size_bytes"] > 0 and stats["last_modified"]
    assert client.get(f"/api/dq/tables/{t['id']}").json()["stats"]["row_count"] == stats["row_count"]

    run = client.post("/api/dq/details", json={"source_system_id": t["source_system_id"], "container": t["container"],
                                               "schema_name": t["schema_name"]}).json()
    assert run["kind"] == "details" and run["table_full_name"].endswith(".*")
    done = _finish(client, run["id"])
    assert done["status"] == "success" and done["message"].startswith("Updated size and freshness of")
    assert len(client.get("/api/dq/stats").json()) == len(client.get("/api/catalog/tables").json())
    assert client.get("/api/dq/details-runs").json()[0]["id"] == run["id"]
    assert client.post("/api/dq/details", json={"source_system_id": t["source_system_id"], "container": "nope",
                                                "schema_name": "nope"}).status_code == 400


def test_rollups_per_product_and_domain(client):
    t = _table(client)
    parent = client.post("/api/domains", json={"name": "Supply"}).json()
    child = client.post("/api/domains", json={"name": "Orders", "parent_id": parent["id"]}).json()
    product = client.post("/api/data-products", json={"name": "Sales core", "cadence_source_ids": [t["cadence_source_id"]]}).json()
    client.patch(f"/api/domains/{child['id']}", json={"data_product_ids": [product["id"]]})
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    client.post(f"/api/dq/tables/{t['id']}/accept")
    check = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])

    roll = client.get("/api/dq/rollups").json()
    p = roll["products"][str(product["id"])]
    assert p["tables_checked"] == 1 and p["tables"] >= 1 and p["worst"]["table_id"] == t["id"]
    assert p["score"] == check["score"]                       # one checked table: its score
    if roll["domains"]:                                       # the product's domain and the level above it
        assert set(roll["domains"]) <= {str(parent["id"]), str(child["id"])}


def test_alerts_for_drops_and_failures(client):
    t = _table(client)
    svc = client.app.state.ctx.service("dq")
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    client.post(f"/api/dq/tables/{t['id']}/accept")
    first = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    second = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    # make the newer run clearly worse, then a failed run
    svc.repo.finish_run(second["id"], "success", rows_checked=100, rows_failed=40, score=60.0)
    svc.repo.finish_run(first["id"], "success", rows_checked=100, rows_failed=1, score=99.0)
    alerts = client.get("/api/dq/alerts").json()
    assert alerts and alerts[0]["kind"] == "score_drop" and "99% to 60%" in alerts[0]["message"]
    assert alerts[0]["table_id"] == t["id"]

    run = client.post(f"/api/dq/tables/{t['id']}/suggest").json()
    svc.repo.finish_run(run["id"], "failed", "Table not found")
    kinds = {a["kind"] for a in client.get("/api/dq/alerts").json()}
    assert kinds == {"score_drop", "run_failed"}

    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    assert client.get("/api/dq/alerts", headers={"X-Dev-User": "ana@test.local"}).json() == []


# ---- checks a person adds ----

def _add(client, t, **body):
    return client.post(f"/api/dq/tables/{t['id']}/checks", json=body)


def test_people_can_add_checks_for_every_dimension(client):
    t = _table(client)
    cols = [c["column_name"] for c in client.get(f"/api/catalog/tables/{t['id']}").json()["columns"]]
    a, b = cols[0], cols[1]
    made = [
        _add(client, t, kind="filled", column=a),
        _add(client, t, kind="unique", columns=[a]),
        _add(client, t, kind="one_of", column=a, allowed=["X", " Y ", ""]),
        _add(client, t, kind="between", column=b, min_limit=1, max_limit=22.5),
        _add(client, t, kind="pattern", column=a, pattern=r"^[A-Z]{2}\d+$"),
        _add(client, t, kind="recent", column=b, days=2, criticality="warn"),
        _add(client, t, kind="compare", column=a, operator="<=", other_column=b),
        _add(client, t, kind="rule", expression=f"{b} >= 0", description="Never negative", dimension="accuracy"),
    ]
    assert [r.status_code for r in made] == [201] * 8
    rules = [r.json() for r in made]
    assert [r["dimension"] for r in rules] == ["completeness", "uniqueness", "validity", "validity", "validity",
                                                "timeliness", "consistency", "accuracy"]
    assert all(r["status"] == "active" and r["origin"] == "person" for r in rules)
    unique, one_of, between, recent, compare = rules[1], rules[2], rules[3], rules[5], rules[6]
    assert unique["check"]["check"] == {"function": "is_unique", "arguments": {"columns": [a]}}
    assert one_of["check"]["check"]["arguments"]["allowed"] == ["X", "Y"]           # trimmed, blanks dropped
    assert between["check"]["check"]["arguments"] == {"column": b, "min_limit": 1, "max_limit": 22.5}
    assert recent["criticality"] == "warn"
    assert recent["check"]["check"]["arguments"]["expression"] == f"`{b}` >= current_timestamp() - INTERVAL 2 DAYS"
    assert compare["check"]["check"]["arguments"] == {"expression": f"`{a}` <= `{b}`", "msg": f"{a} is at most {b}"}
    assert set(rules[0]["check"]) == {"name", "criticality", "check"}               # only keys DQX accepts

    # the same check twice is refused; the run includes the new checks and scores all six dimensions it can
    assert _add(client, t, kind="filled", column=a).status_code == 409
    result = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    assert result["status"] == "success"
    view = client.get(f"/api/dq/tables/{t['id']}").json()
    dims = {d["key"]: d for d in view["dimensions"]}
    assert all(dims[k]["active_checks"] >= 1 for k in ("completeness", "uniqueness", "validity", "timeliness",
                                                      "consistency", "accuracy"))
    assert any(e["action"] == "dq.rule.add" for e in client.get("/api/admin/audit").json()["items"])


def test_added_checks_are_validated(client):
    t = _table(client)
    a = client.get(f"/api/catalog/tables/{t['id']}").json()["columns"][0]["column_name"]
    bad = [
        dict(kind="nonsense"),
        dict(kind="filled"),                                          # no column
        dict(kind="filled", column="not_a_column"),
        dict(kind="filled", column="x`; DROP TABLE y"),
        dict(kind="unique", columns=[]),
        dict(kind="one_of", column=a, allowed=[" "]),
        dict(kind="between", column=a, min_limit=5, max_limit=1),
        dict(kind="pattern", column=a, pattern="(unclosed"),
        dict(kind="recent", column=a, days=0),
        dict(kind="compare", column=a, other_column=a, operator="LIKE"),
        dict(kind="rule", expression="a > 0; DELETE FROM t", description="x", dimension="accuracy"),
        dict(kind="rule", expression="a > 0", dimension="accuracy"),  # no words
        dict(kind="rule", expression="a > 0", description="x", dimension="speed"),
        dict(kind="filled", column=a, criticality="fatal"),
    ]
    assert [_add(client, t, **b).status_code for b in bad] == [400] * len(bad)


def test_analyst_cannot_add_checks(client):
    t = _table(client)
    a = client.get(f"/api/catalog/tables/{t['id']}").json()["columns"][0]["column_name"]
    client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]})
    r = client.post(f"/api/dq/tables/{t['id']}/checks", json={"kind": "filled", "column": a},
                    headers={"X-Dev-User": "ana@test.local"})
    assert r.status_code == 403
