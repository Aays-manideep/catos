"""Hardik's onboarding flow: product type and domain hierarchy on the product form, each table's description,
SLA, promises and dimension targets, profiling and rules, then publish -> review -> certify."""

import time

import pytest

pytest.importorskip("fastapi")

from test.helpers import make_client, plain  # noqa: E402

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


def _tables(client) -> dict:
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                "schema_name": "sales", "cadence": "manual"}).json()
    client.post(f"/api/schedules/{sched['id']}/scan")
    run = client.get("/api/scans").json()[0]
    assert client.post(f"/api/scans/{run['id']}/verify").status_code == 200
    out = {t["table_name"]: t for t in client.get("/api/catalog/tables").json()}
    out["_schedule"] = sched
    out["_source"] = src
    return out


def _hierarchy(client) -> dict:
    lob = client.post("/api/domains", json={"name": "Retail"}).json()
    dom = client.post("/api/domains", json={"name": "Sales", "parent_id": lob["id"]}).json()
    sub = client.post("/api/domains", json={"name": "Orders", "parent_id": dom["id"]}).json()
    return {"lob": lob, "domain": dom, "sub": sub}


def _product(client, table_ids, **extra) -> dict:
    body = {"name": "Order health", "purpose": "Are orders arriving complete and on time?",
            "product_type": "gold", "table_ids": table_ids, **extra}
    r = client.post("/api/data-products", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _person(client, email, roles, products=None):
    body = {"email": email, "roles": roles, **({"products": products} if products else {})}
    assert client.post("/api/admin/users", json=body).status_code == 201, email
    return {"X-Dev-User": email}


def _finish(client, run_id):
    for _ in range(40):
        run = client.get(f"/api/dq/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(0.01)
    raise AssertionError("run never finished")


def _describe(client, table_id, **promises):
    assert client.patch(f"/api/catalog/tables/{table_id}/notes",
                        json={"description": "One row per order line."}).status_code == 200
    body = {"sla_frequency": "daily", "sla_ready_by": "07:30", "promises": ["order_id is never empty"],
            "targets": {"completeness": 95}, **promises}
    r = client.put(f"/api/catalog/tables/{table_id}/promises", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _onboarding(client, product_id, headers=None):
    r = client.get(f"/api/data-products/{product_id}/onboarding", headers=headers or {})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ the form
def test_product_form_takes_type_and_place_in_the_domain_tree(client):
    t = _tables(client)
    h = _hierarchy(client)
    p = _product(client, [t["orders"]["id"]], domain_id=h["sub"]["id"])
    assert p["status"] == "draft" and p["product_type"] == "gold"
    assert p["domain"]["id"] == h["sub"]["id"] and p["domain"]["level"] == 3
    assert p["domain"]["path"] == ["Retail", "Sales", "Orders"]
    assert [c["name"] for c in p["domain"]["chain"]] == ["Retail", "Sales", "Orders"]

    # listed the same way; the domain's product count follows
    listed = next(x for x in client.get("/api/data-products").json() if x["id"] == p["id"])
    assert listed["domain"]["path"] == ["Retail", "Sales", "Orders"] and listed["status"] == "draft"

    # move it up a level, change the type, then take it out of any domain
    moved = client.patch(f"/api/data-products/{p['id']}", json={"domain_id": h["domain"]["id"],
                                                                 "product_type": "source_system"}).json()
    assert moved["domain"]["path"] == ["Retail", "Sales"] and moved["product_type"] == "source_system"
    assert client.patch(f"/api/data-products/{p['id']}", json={"domain_id": None}).json()["domain"] is None
    # sending other fields leaves the domain alone
    client.patch(f"/api/data-products/{p['id']}", json={"domain_id": h["lob"]["id"]})
    assert client.patch(f"/api/data-products/{p['id']}", json={"used_by": "Ops"}).json()["domain"]["id"] == h["lob"]["id"]

    entries = client.get("/api/admin/audit").json()["items"]
    assert any(e["action"] == "product.update" and "domain_id" in (e.get("details") or {}) for e in entries)


def test_product_form_rejects_unknown_types_and_domains(client):
    t = _tables(client)
    bad = client.post("/api/data-products", json={"name": "X", "table_ids": [t["orders"]["id"]], "product_type": "platinum"})
    assert bad.status_code == 400 and "Bronze" in bad.json()["detail"]
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [t["orders"]["id"]],
                                                   "domain_id": 999}).status_code == 404
    assert client.get("/api/data-products").json() == []          # nothing half-made


# ------------------------------------------------------------- table promises
def test_table_promises_are_checked_and_versioned(client):
    t = _tables(client)
    tid = t["orders"]["id"]
    empty = client.get(f"/api/catalog/tables/{tid}/promises").json()
    assert empty["version"] == 0 and empty["promises"] == [] and empty["targets"] == {} and empty["can_edit"] is True

    for body, word in (({"sla_frequency": "fortnightly"}, "SLA"), ({"sla_ready_by": "7.30"}, "Ready by"),
                       ({"sla_ready_by": "24:00"}, "Ready by"), ({"targets": {"completeness": 101}}, "0 to 100"),
                       ({"targets": {"freshness": 90}}, "dimension"), ({"promises": ["x" * 201]}, "200"),
                       ({"promises": [f"p{i}" for i in range(11)]}, "10")):
        r = client.put(f"/api/catalog/tables/{tid}/promises", json=body)
        assert r.status_code == 400 and word in r.json()["detail"], (body, r.text)

    saved = client.put(f"/api/catalog/tables/{tid}/promises", json={
        "sla_frequency": "daily", "sla_ready_by": "06:00", "sla_note": "  after the nightly load ",
        "promises": ["  order_id is never   empty ", "ORDER_ID is never empty", "", "amounts are in INR"],
        "targets": {"completeness": "98.5", "uniqueness": 100, "validity": None}, "version": 0}).json()
    assert saved["version"] == 1 and saved["sla_note"] == "after the nightly load"
    assert saved["promises"] == ["order_id is never empty", "amounts are in INR"]       # tidied, no repeats
    assert saved["targets"] == {"completeness": 98.5, "uniqueness": 100}                 # blank = no target

    # someone saved in between: refused, nothing lost
    stale = client.put(f"/api/catalog/tables/{tid}/promises", json={"sla_frequency": "hourly", "version": 0})
    assert stale.status_code == 409
    assert client.get(f"/api/catalog/tables/{tid}/promises").json()["sla_frequency"] == "daily"

    # a re-scan keeps them
    client.post(f"/api/schedules/{t['_schedule']['id']}/scan")
    run = next(r for r in client.get("/api/scans").json() if r["review_status"] == "pending")
    client.post(f"/api/scans/{run['id']}/verify")
    tid2 = next(x["id"] for x in client.get("/api/catalog/tables").json() if x["table_name"] == "orders")
    assert client.get(f"/api/catalog/tables/{tid2}/promises").json()["promises"] == saved["promises"]


def test_analysts_read_promises_but_cannot_change_them(client):
    t = _tables(client)
    tid = t["orders"]["id"]
    _describe(client, tid)
    analyst = _person(client, "ana@x.com", ["data_analyst"])
    view = client.get(f"/api/catalog/tables/{tid}/promises", headers=analyst).json()
    assert view["can_edit"] is False and view["sla_frequency"] == "daily"
    assert client.put(f"/api/catalog/tables/{tid}/promises", json={"sla_frequency": "hourly"},
                      headers=analyst).status_code == 403


def test_deleting_the_source_removes_its_promises(client):
    t = _tables(client)
    _describe(client, t["orders"]["id"])
    db = client.app.state.ctx.db
    with db.connect() as c:
        assert c.row("SELECT COUNT(*) AS n FROM table_promises")["n"] == 1
    assert client.delete(f"/api/sources/{t['_source']['id']}").status_code in (200, 204)
    with db.connect() as c:
        assert c.row("SELECT COUNT(*) AS n FROM table_promises")["n"] == 0


# ------------------------------------------------------- publish and certify
def test_full_flow_draft_publish_review_certify(client):
    t = _tables(client)
    h = _hierarchy(client)
    tid = t["orders"]["id"]
    p = _product(client, [tid], domain_id=h["sub"]["id"])
    pid = p["id"]

    view = _onboarding(client, pid)
    assert view["status"] == "draft" and view["ready"] == {"publish": False, "certify": False}
    assert view["actions"]["publish"] is True and view["actions"]["certify"] is False   # certify needs published
    assert all(i["done"] for i in view["product_items"])           # the form filled in everything it asks
    row = view["tables"][0]
    assert row["table_id"] == tid and row["quality"]["supported"] is True
    assert {i["key"]: i["done"] for i in row["described"]} == {"description": bool(t["orders"].get("description")),
                                                                "sla": False, "promises": False, "targets": False}

    # publishing before the tables are described says what's missing
    r = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "publish"})
    assert r.status_code == 400 and "orders" in r.json()["detail"] and "SLA" in r.json()["detail"]

    _describe(client, tid)
    view = _onboarding(client, pid)
    assert view["ready"]["publish"] is True and view["ready"]["certify"] is False
    assert view["tables"][0]["notes_version"] >= 1 and view["tables"][0]["description"] == "One row per order line."
    published = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "publish"}).json()
    assert published["status"] == "published" and published["published_by"]
    assert client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "publish"}).status_code == 409

    # the steward can't certify before profiling, rules and a scored run
    r = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "certify"})
    assert r.status_code == 400 and "profiled" in r.json()["detail"]
    assert _onboarding(client, pid)["sample_fraction"] == pytest.approx(0.3)

    # profile (on a sample), accept the suggested rules, run them
    _finish(client, client.post(f"/api/dq/tables/{tid}/suggest").json()["id"])
    row = _onboarding(client, pid)["tables"][0]
    assert row["quality"]["profiled_at"] and row["quality"]["suggested"] > 0 and row["quality"]["active"] == 0
    client.post(f"/api/dq/tables/{tid}/accept")
    _finish(client, client.post(f"/api/dq/tables/{tid}/run").json()["id"])
    row = _onboarding(client, pid)["tables"][0]
    q = row["quality"]
    assert q["active"] > 0 and q["score"] is not None and q["dimensions"]
    measured = {k: v["score"] for k, v in q["dimensions"].items() if v["score"] is not None}
    unmeasured = next(d for d in ("timeliness", "accuracy", "consistency", "uniqueness", "validity", "completeness")
                      if d not in measured)

    # a target on a dimension with no checks blocks certification, and says so
    dim, score = next(iter(measured.items()))
    version = _describe(client, tid, targets={dim: 0, unmeasured: 90})["version"]
    row = _onboarding(client, pid)["tables"][0]
    met = next(i for i in row["checks"] if i["key"] == "targets_met")
    assert met["done"] is False and "not measured" in met["hint"]
    r = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "certify"})
    assert r.status_code == 400 and "targets" in r.json()["detail"]

    # sending it back needs a note, and it goes back to draft with the note
    assert client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "send_back"}).status_code == 400
    back = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "send_back",
                                                                     "note": "Add a timeliness check"}).json()
    assert back["status"] == "draft" and back["review_note"] == "Add a timeliness check"

    # targets the table meets: publish again, then certify
    client.put(f"/api/catalog/tables/{tid}/promises", json={"sla_frequency": "daily", "promises": ["ok"],
                                                            "targets": {dim: 0}, "version": version})
    assert client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "publish"}).json()["review_note"] is None
    view = _onboarding(client, pid)
    assert view["ready"]["certify"] is True and view["actions"]["certify"] is True
    cert = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "certify", "note": "Looks right"}).json()
    assert cert["status"] == "certified" and cert["certified_by"] and cert["review_note"] == "Looks right"
    assert _onboarding(client, pid)["attention"] is False

    # a target raised above the score: still certified, but flagged
    if score < 100:
        cur = client.get(f"/api/catalog/tables/{tid}/promises").json()
        client.put(f"/api/catalog/tables/{tid}/promises", json={**cur, "targets": {dim: 100}})
        assert _onboarding(client, pid)["attention"] is True
        client.put(f"/api/catalog/tables/{tid}/promises", json={**cur, "version": None})

    # changing a certified product's tables sends it back for review
    again = client.patch(f"/api/data-products/{pid}", json={"table_ids": [tid, t["order_items"]["id"]]}).json()
    assert again["status"] == "published" and "review it again" in again["review_note"]
    # name changes don't
    client.patch(f"/api/data-products/{pid}", json={"table_ids": [tid]})
    view = _onboarding(client, pid)
    assert view["ready"]["certify"] is True
    client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "certify"})
    assert client.patch(f"/api/data-products/{pid}", json={"name": "Order health v2"}).json()["status"] == "certified"

    # revoking needs a note
    assert client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "revoke"}).status_code == 400
    rev = client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "revoke", "note": "Source changing"}).json()
    assert rev["status"] == "published" and rev["certified_at"] is None

    actions = {e["action"] for e in client.get("/api/admin/audit?limit=500").json()["items"]}
    assert {"product.publish", "product.send_back", "product.certify", "product.revoke", "table.promises"} <= actions
    assert client.post(f"/api/data-products/{pid}/lifecycle", json={"action": "approve"}).status_code == 400


def test_who_may_publish_and_who_may_certify(client):
    t = _tables(client)
    tid = t["orders"]["id"]
    h = _hierarchy(client)
    p = _product(client, [tid], domain_id=h["sub"]["id"])
    other = _product(client, [t["order_items"]["id"]], name="Customers", domain_id=h["sub"]["id"])
    owner = _person(client, "owner@x.com", ["product_owner"], {"product_owner": [p["id"]]})
    steward = _person(client, "steward@x.com", ["data_steward"], {"data_steward": [p["id"]]})
    analyst = _person(client, "ana@x.com", ["data_analyst"])

    # the owner describes the table and publishes; the analyst can only look
    assert client.put(f"/api/catalog/tables/{tid}/promises", headers=owner,
                      json={"sla_frequency": "daily", "promises": ["ok"], "targets": {"completeness": 0}}).status_code == 200
    assert client.patch(f"/api/catalog/tables/{tid}/notes", headers=owner, json={"description": "Orders"}).status_code == 200
    view = _onboarding(client, p["id"], analyst)
    assert view["can_edit"] is False and not any(view["actions"].values())
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", headers=analyst,
                       json={"action": "publish"}).status_code == 403
    assert _onboarding(client, p["id"], owner)["actions"]["publish"] is True
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", headers=owner,
                       json={"action": "publish"}).status_code == 200

    # the owner can't certify their own product; the steward of this product can review it
    assert _onboarding(client, p["id"], owner)["actions"]["certify"] is False
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", headers=owner,
                       json={"action": "certify"}).status_code == 403
    assert _onboarding(client, p["id"], steward)["actions"]["send_back"] is True
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", headers=steward,
                       json={"action": "send_back", "note": "Needs checks"}).status_code == 200

    # ...but not a product they don't steward
    assert _onboarding(client, other["id"], steward)["actions"]["send_back"] is False
    listed = {x["id"]: x for x in client.get("/api/data-products", headers=steward).json()}
    assert listed[p["id"]]["can_certify"] is True and listed[other["id"]]["can_certify"] is False


def test_fill_empty_tables_never_overwrites(client):
    t = _tables(client)
    sched = t["_schedule"]
    p = client.post("/api/data-products", json={"name": "Sales", "cadence_source_ids": [sched["id"]],
                                                "product_type": "silver"}).json()
    _describe(client, t["orders"]["id"], sla_frequency="hourly", targets={"validity": 99})
    r = client.post(f"/api/data-products/{p['id']}/fill-promises",
                    json={"sla_frequency": "daily", "promises": ["Loaded nightly"], "targets": {"completeness": 90}})
    assert r.status_code == 200
    rows = {row["table_name"]: row["promises"] for row in _onboarding(client, p["id"])["tables"]}
    assert len(rows) >= 2 and r.json()["filled"] == len(rows) - 1
    assert rows["orders"]["sla_frequency"] == "hourly" and rows["orders"]["targets"] == {"validity": 99}
    assert all(v["sla_frequency"] == "daily" and v["targets"] == {"completeness": 90} and v["promises"] == ["Loaded nightly"]
               for k, v in rows.items() if k != "orders")
    # nothing to copy
    assert client.post(f"/api/data-products/{p['id']}/fill-promises", json={}).status_code == 400
    analyst = _person(client, "ana@x.com", ["data_analyst"])
    assert client.post(f"/api/data-products/{p['id']}/fill-promises", headers=analyst,
                       json={"sla_frequency": "daily"}).status_code == 403


def test_an_empty_draft_lists_its_tables_once_added_and_cannot_publish_empty(client):
    t = _tables(client)
    p = client.post("/api/data-products", json={"name": "Later", "purpose": "x", "product_type": "gold"}).json()
    assert client.get(f"/api/data-products/{p['id']}/tables").json() == []
    view = _onboarding(client, p["id"])
    assert next(i for i in view["product_items"] if i["key"] == "tables")["done"] is False
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", json={"action": "publish"}).status_code == 400
    client.patch(f"/api/data-products/{p['id']}", json={"cadence_source_ids": [t["_schedule"]["id"]]})
    rows = client.get(f"/api/data-products/{p['id']}/tables").json()
    assert {r["table_name"] for r in rows} >= {"orders", "order_items"} and set(rows[0]) >= {"id", "full_name", "source_type"}
    assert client.get("/api/data-products/9999/tables").status_code == 404


def test_products_from_before_the_life_cycle_count_as_published(client):
    t = _tables(client)
    p = _product(client, [t["orders"]["id"]])
    ctx = client.app.state.ctx
    with ctx.db.connect() as c:
        c.execute("UPDATE data_products SET status = NULL WHERE id = ?", (p["id"],))
    assert client.get(f"/api/data-products/{p['id']}").json()["status"] == "published"
    assert ctx.service("catalog").repo.mark_existing_published() == 1
    with ctx.db.connect() as c:
        assert c.row("SELECT status FROM data_products WHERE id = ?", (p["id"],))["status"] == "published"


def test_without_data_quality_the_quality_items_do_not_apply(tmp_path):
    client = make_client(tmp_path, modules="onboarding,catalog,admin")
    t = _tables(client)
    h = _hierarchy(client)
    p = _product(client, [t["orders"]["id"]], domain_id=h["sub"]["id"])
    _describe(client, t["orders"]["id"])
    view = _onboarding(client, p["id"])
    assert view["quality_on"] is False
    assert all(i["done"] is None for i in view["tables"][0]["checks"])       # not applicable, not missing
    assert view["ready"] == {"publish": True, "certify": True}
    client.post(f"/api/data-products/{p['id']}/lifecycle", json={"action": "publish"})
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", json={"action": "certify"}).json()["status"] == "certified"


# ------------------------------------------------- panel 10: transformation and usage
def test_transformation_and_usage_are_read_on_request_and_kept(client):
    t = _tables(client)
    tid = t["orders"]["id"]
    first = client.get(f"/api/catalog/tables/{tid}/activity").json()
    assert first["supported"] is True and first["can_read"] is True and first["read_at"] is None
    assert first["writes"] == [] and first["reads"] == []
    read = client.post(f"/api/catalog/tables/{tid}/activity")
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["read_at"] and body["read_by"] and body["writes"][0]["entity_type"] == "JOB"
    assert {r["entity_type"] for r in body["reads"]} == {"DBSQL_QUERY", "DASHBOARD_V3"}
    # kept: the next look doesn't ask Databricks again
    assert client.get(f"/api/catalog/tables/{tid}/activity").json()["writes"] == body["writes"]
    client.post(f"/api/catalog/tables/{tid}/activity")          # read again: replaced, not added
    with client.app.state.ctx.db.connect() as c:
        assert c.row("SELECT COUNT(*) AS n FROM table_activity")["n"] == 1
    # an analyst sees what was read, but can't run the query
    analyst = _person(client, "ana@x.com", ["data_analyst"])
    seen = client.get(f"/api/catalog/tables/{tid}/activity", headers=analyst).json()
    assert seen["can_read"] is False and seen["writes"] == body["writes"]
    assert client.post(f"/api/catalog/tables/{tid}/activity", headers=analyst).status_code == 403
    assert "table.activity_read" in {e["action"] for e in client.get("/api/admin/audit?limit=200").json()["items"]}
    # deleting the source forgets it
    client.delete(f"/api/sources/{t['_source']['id']}")
    with client.app.state.ctx.db.connect() as c:
        assert c.row("SELECT COUNT(*) AS n FROM table_activity")["n"] == 0


def test_unity_activity_query_is_scoped_and_escaped():
    from types import SimpleNamespace
    from app.core.connectors.unity import UnityCatalogConnector
    seen = []

    class Exec:
        def execute_statement(self, statement, warehouse_id, wait_timeout, parameters=None):
            seen.append((statement, parameters))
            return SimpleNamespace(status=SimpleNamespace(state="SUCCEEDED"),
                                   result=SimpleNamespace(data_array=[["JOB", "1", "a@x.com", "c.s.src", "3", "2026-12-20 01:00:00"]]))

    conn = UnityCatalogConnector(SimpleNamespace(statement_execution=Exec()), warehouse_id="wh")
    out = conn.get_table_activity("cat.sch.it's", days=9999)
    assert out["days"] == 365 and out["writes"][0] == {"entity_type": "JOB", "entity_id": "1", "created_by": "a@x.com",
                                                       "other_table": "c.s.src", "events": 3, "last_seen": "2026-12-20 01:00:00"}
    # the name goes in as a parameter, never into the SQL text (a quote or backslash can't break the query)
    assert "target_table_full_name = :table" in seen[0][0] and "source_table_full_name = :table" in seen[1][0]
    assert "it's" not in seen[0][0] and plain(seen[0][1]) == [{"name": "table", "value": "cat.sch.it's"}]
    assert "date_sub(current_date(), 365)" in seen[0][0]
    no_wh = UnityCatalogConnector(SimpleNamespace(), warehouse_id=None)
    with pytest.raises(Exception, match="warehouse"):
        no_wh.get_table_activity("a.b.c")


def test_discovery_cards_get_usage_only_for_tables_that_were_read(client):
    t = _tables(client)
    assert client.get("/api/catalog/usage").json() == {}
    client.post(f"/api/catalog/tables/{t['orders']['id']}/activity")
    usage = client.get("/api/catalog/usage").json()
    assert list(usage) == [str(t["orders"]["id"])]
    assert usage[str(t["orders"]["id"])]["reads"] == 262 and usage[str(t["orders"]["id"])]["people"] == 2


# ------------------------------------------------------------------ SLA checks
def test_sla_check_rules():
    from datetime import datetime, timezone
    from app.catalog.lifecycle import sla_check
    utc = timezone.utc
    now = datetime(2026, 12, 21, 6, 0, tzinfo=utc)          # 11:30 in India
    daily = {"sla_frequency": "daily", "sla_ready_by": "07:30"}  # due 02:00 UTC each day
    stats = lambda last, seen="2026-12-21T05:00:00+00:00": {"last_modified": last, "checked_at": seen}
    assert sla_check({}, None, now) is None
    assert sla_check({"sla_frequency": "on_demand"}, None, now)["state"] == "none"
    assert sla_check(daily, None, now)["state"] == "unknown"
    # changed after yesterday's 07:30 IST (02:00 UTC 20 Dec): on time today
    assert sla_check(daily, stats("2026-12-20T20:00:00Z"), now)["state"] == "on_time"
    # older than that, and CatOS looked after today's deadline: late
    late = sla_check(daily, stats("2026-12-19 23:00:00"), now)
    assert late["state"] == "late" and "07:30" in late["text"]
    # older, but CatOS last looked before today's deadline: can't say yet
    assert sla_check(daily, stats("2026-12-20T01:00:00+00:00", "2026-12-20T03:00:00+00:00"), now)["state"] == "unknown"
    # hourly without a ready-by time: 75 minutes allowed
    hourly = {"sla_frequency": "hourly"}
    assert sla_check(hourly, stats("2026-12-21T05:10:00+00:00", "2026-12-21T05:55:00+00:00"), now)["state"] == "on_time"
    assert sla_check(hourly, stats("2026-12-21T03:00:00+00:00", "2026-12-21T05:55:00+00:00"), now)["state"] == "late"
    # a ready-by time with an hourly SLA is ignored (it only means something for daily and longer)
    assert sla_check({"sla_frequency": "hourly", "sla_ready_by": "07:30"}, stats("2026-12-21T05:30:00Z"), now)["state"] == "on_time"
    # unreadable timestamps don't crash
    assert sla_check(daily, stats("yesterday"), now)["state"] == "unknown"


def test_sla_endpoint_and_checklist(client):
    t = _tables(client)
    tid = t["orders"]["id"]
    assert client.get("/api/catalog/sla").json() == {}
    _describe(client, tid, sla_frequency="daily", sla_ready_by="07:30")
    db = client.app.state.ctx.db
    from app.core.timeutil import utcnow
    with db.connect() as c:
        c.insert("dq_table_stats", {"source_system_id": t["_source"]["id"], "table_full_name": t["orders"]["full_name"],
                                    "last_modified": "2020-01-01T00:00:00+00:00", "checked_at": utcnow()})
    sla = client.get("/api/catalog/sla").json()
    assert sla[str(tid)]["state"] == "late" and sla[str(tid)]["mine"] is True and sla[str(tid)]["ready_by"] == "07:30"
    analyst = _person(client, "ana@x.com", ["data_analyst"])
    assert client.get("/api/catalog/sla", headers=analyst).json()[str(tid)]["mine"] is False
    p = _product(client, [tid])
    row = _onboarding(client, p["id"])["tables"][0]
    assert row["sla_check"]["state"] == "late"


def test_checklist_says_plainly_when_dqx_cannot_run_here(client):
    t = _tables(client)
    p = _product(client, [t["orders"]["id"]])
    assert _onboarding(client, p["id"])["quality_problem"] is None
    lc = client.app.state.ctx.service("lifecycle")
    lc.quality_setup = lambda st: {"ready": False, "problem": "CatOS can't sign in to Databricks on this server yet."}
    assert "sign in" in _onboarding(client, p["id"])["quality_problem"]


def test_unity_says_key_vault_when_the_secret_could_not_be_read():
    from types import SimpleNamespace
    from app.core.connectors.base import NotConfiguredError
    from app.core.connectors.unity import UnityCatalogConnector
    s = SimpleNamespace(databricks_host="https://x", databricks_token=None, databricks_client_id=None,
                        databricks_client_secret=None, databricks_auth_type=None, key_vault_url="https://kv.vault.azure.net/")
    with pytest.raises(NotConfiguredError, match="Key Vault Secrets User"):
        UnityCatalogConnector.client_kwargs(s)
    s.key_vault_url = None
    with pytest.raises(NotConfiguredError, match="DATABRICKS_TOKEN"):
        UnityCatalogConnector.client_kwargs(s)


def test_whoever_published_a_product_does_not_certify_it_too(client):
    """Four eyes: a person who is owner and steward of a product publishes it; someone else certifies it."""
    t = _tables(client)
    tid = t["orders"]["id"]
    p = _product(client, [tid], domain_id=_hierarchy(client)["sub"]["id"])
    both = _person(client, "both@x.com", ["product_owner", "data_steward"],
                   {"product_owner": [p["id"]], "data_steward": [p["id"]]})
    other = _person(client, "other@x.com", ["data_steward"], {"data_steward": [p["id"]]})
    client.put(f"/api/catalog/tables/{tid}/promises", headers=both,
               json={"sla_frequency": "daily", "promises": ["ok"], "targets": {"completeness": 0}})
    client.patch(f"/api/catalog/tables/{tid}/notes", headers=both, json={"description": "Orders"})
    assert client.post(f"/api/data-products/{p['id']}/lifecycle", headers=both, json={"action": "publish"}).status_code == 200

    mine = _onboarding(client, p["id"], both)
    assert mine["own_review"] is True and mine["actions"]["certify"] is False and mine["actions"]["send_back"] is True
    r = client.post(f"/api/data-products/{p['id']}/lifecycle", headers=both, json={"action": "certify"})
    assert r.status_code == 403 and "another data steward" in r.json()["detail"]
    assert _onboarding(client, p["id"], other)["own_review"] is False
    listed = {x["id"]: x for x in client.get("/api/data-products", headers=both).json()}
    assert listed[p["id"]]["own_review"] is True


def test_targets_store_zero_not_minus_zero_and_audit_dates_are_checked(client):
    tid = _tables(client)["orders"]["id"]
    saved = client.put(f"/api/catalog/tables/{tid}/promises", json={"targets": {"completeness": -0.0}}).json()
    assert str(saved["targets"]["completeness"]) == "0.0"
    r = client.get("/api/admin/audit?since=notadate")
    assert r.status_code == 400 and "date" in r.json()["detail"]
    assert client.get("/api/admin/audit?since=2026-12-01&until=2026-12-31T00:00:00Z").status_code == 200


def test_failed_runs_are_explained_in_plain_words():
    from app.dq.service import plain_reason
    assert "couldn't find this table" in plain_reason("AnalysisException: [TABLE_OR_VIEW_NOT_FOUND] table or view not found")
    assert "isn't allowed" in plain_reason("PERMISSION_DENIED: User does not have USE SCHEMA")
    assert "too long" in plain_reason("Statement timed out after 50s")
    assert plain_reason("HTTP 403 Forbidden") and not plain_reason("checked 1403 rows")
    assert plain_reason("something nobody has seen before") == ""


def test_the_page_may_not_be_framed_and_stays_on_https(tmp_path):
    import fastapi
    if not hasattr(fastapi.FastAPI, "middleware"):
        pytest.skip("needs the real FastAPI (the bare test shim has no middleware)")
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<title>CatOS</title>")
    page = make_client(tmp_path, web_dir=str(web)).get("/catalog")
    assert page.status_code == 200 and page.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["Strict-Transport-Security"].startswith("max-age=")
