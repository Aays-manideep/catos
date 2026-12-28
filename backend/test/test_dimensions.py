"""The six quality dimensions: each check has one, each run is scored per dimension, products roll them up."""

import json

import pytest

pytest.importorskip("fastapi")

from app.dq import dimensions  # noqa: E402
from test.test_dq import _finish, _table  # noqa: E402,F401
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


def _checked(client):
    t = _table(client)
    _finish(client, client.post(f"/api/dq/tables/{t['id']}/suggest").json()["id"])
    client.post(f"/api/dq/tables/{t['id']}/accept")
    run = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    assert run["status"] == "success"
    return t, run


@pytest.mark.parametrize("function,expected", [
    ("is_not_null", "completeness"), ("is_not_null_and_not_empty", "completeness"), ("is_unique", "uniqueness"),
    ("is_in_range", "validity"), ("is_valid_date", "validity"), ("regex_match", "validity"),
    ("is_older_than_n_days", "timeliness"), ("is_data_fresh", "timeliness"), ("foreign_key", "consistency"),
    ("is_aggr_not_greater_than", "consistency"), ("some_new_null_check", "completeness"), ("whatever", "validity"),
])
def test_a_check_gets_the_dimension_its_dqx_function_measures(function, expected):
    assert dimensions.infer({"check": {"function": function}}) == expected
    assert "accuracy" not in {dimensions.infer({"check": {"function": f}}) for f in dimensions.FUNCTIONS}   # never guessed


def test_scores_count_a_row_once_per_dimension_and_say_when_they_estimate():
    checks = [{"name": "a", "dimension": "completeness", "rows": 30}, {"name": "b", "dimension": "completeness", "rows": 50},
              {"name": "c", "dimension": "validity", "rows": 10, "criticality": "warn"}]
    exact = dimensions.scores(1000, checks, {"completeness": 60})
    assert exact["completeness"] == {**exact["completeness"], "rows_failed": 60, "score": 94.0, "exact": True, "checks": 2}
    assert exact["validity"]["score"] is None and exact["validity"]["warn_rows"] == 10        # warn-only: no score
    assert exact["accuracy"]["checks"] == 0 and exact["accuracy"]["score"] is None
    guess = dimensions.scores(1000, checks)                                                  # older notebook
    assert guess["completeness"]["rows_failed"] == 50 and guess["completeness"]["exact"] is False
    assert dimensions.scores(0, checks)["completeness"]["score"] is None                     # empty table


def test_suggested_checks_get_dimensions_and_a_run_is_scored_per_dimension(client):
    t, run = _checked(client)
    view = client.get(f"/api/dq/tables/{t['id']}").json()
    assert all(r["dimension"] in dimensions.DIMENSIONS for r in view["rules"])
    assert any(r["dimension"] == "completeness" for r in view["rules"])
    dims = {d["key"]: d for d in view["dimensions"]}
    assert list(dims) == list(dimensions.DIMENSIONS)                      # all six, always in the same order
    assert dims["completeness"]["score"] is not None and dims["completeness"]["exact"] is True
    assert dims["accuracy"]["score"] is None and dims["accuracy"]["active_checks"] == 0
    # each dimension's failing rows: at least its worst check, at most every failing row
    worst = {}
    for c in run["result"]["checks"]:
        if c["criticality"] != "warn":
            worst[c["dimension"]] = max(worst.get(c["dimension"], 0), c["rows"])
    for key, rows in worst.items():
        assert rows <= dims[key]["rows_failed"] <= max(run["rows_failed"], rows)


def test_the_dimensions_are_sent_to_databricks_as_a_small_separate_parameter(client):
    from test.test_dq import FakeApi, _runner
    api = FakeApi(state="RUNNING")
    _runner(api).start("check", "main.sales.orders", [{"name": "a"}, {"name": "b"}], {"completeness": [0], "validity": [1]})
    params = api.calls[0][3]["tasks"][0]["notebook_task"]["base_parameters"]
    assert json.loads(params["dimensions"]) == {"completeness": [0], "validity": [1]}
    assert "dimension" not in params["checks"]                            # the checks stay plain DQX checks


def test_a_steward_can_change_a_checks_dimension(client):
    t, _ = _checked(client)
    rule = client.get(f"/api/dq/tables/{t['id']}").json()["rules"][0]
    changed = client.patch(f"/api/dq/rules/{rule['id']}", json={"dimension": "accuracy"}).json()
    assert changed["dimension"] == "accuracy" and changed["origin"] == rule["origin"]     # the check itself didn't change
    assert client.patch(f"/api/dq/rules/{rule['id']}", json={"dimension": "beauty"}).status_code == 400
    log = client.get("/api/admin/audit?action=dq.rule.update").json()["items"]
    assert log[0]["details"]["dimension"] == "accuracy"
    # the next run scores accuracy too
    run = _finish(client, client.post(f"/api/dq/tables/{t['id']}/run").json()["id"])
    acc = {d["key"]: d for d in client.get(f"/api/dq/tables/{t['id']}").json()["dimensions"]}["accuracy"]
    assert acc["active_checks"] == 1 and (acc["score"] is not None or rule["criticality"] == "warn")
    assert run["status"] == "success"


def test_checks_saved_before_dimensions_existed_get_one_at_start_up(client):
    t, _ = _checked(client)
    db = client.app.state.ctx.db
    with db.connect() as c:
        c.execute("UPDATE dq_rules SET dimension = NULL")
    repo = client.app.state.ctx.service("dq").repo
    assert repo.fill_dimensions() > 0 and repo.fill_dimensions() == 0
    assert all(r["dimension"] for r in client.get(f"/api/dq/tables/{t['id']}").json()["rules"])


def test_runs_from_before_dimensions_are_estimated_from_their_checks(client):
    t, run = _checked(client)
    with client.app.state.ctx.db.connect() as c:
        result = json.loads(c.scalar("SELECT result_json FROM dq_runs WHERE id = ?", (run["id"],)))
        result.pop("dimensions")
        for ch in result["checks"]:
            ch.pop("dimension")
        c.execute("UPDATE dq_runs SET result_json = ?, dimensions_json = NULL WHERE id = ?", (json.dumps(result), run["id"]))
    dims = {d["key"]: d for d in client.get(f"/api/dq/tables/{t['id']}").json()["dimensions"]}
    assert dims["completeness"]["score"] is not None and dims["completeness"]["exact"] is False


def test_products_and_domains_roll_up_each_dimension(client):
    t, run = _checked(client)
    sched = t["cadence_source_id"]
    p = client.post("/api/data-products", json={"name": "Sales", "cadence_source_ids": [sched]}).json()
    roll = client.get("/api/dq/rollups").json()["products"][str(p["id"])]
    comp = roll["dimensions"]["completeness"]
    mine = {d["key"]: d for d in client.get(f"/api/dq/tables/{t['id']}").json()["dimensions"]}["completeness"]
    assert comp["tables"] == 1 and comp["score"] == mine["score"]
    assert "accuracy" not in roll["dimensions"]                          # nothing measured it
