"""Data products: business plan, tables and reports from any source, regions and markets, and what follows from
belonging to a product (owners, stewards' rights, access decisions)."""

import pytest

pytest.importorskip("fastapi")

from test.helpers import ADMIN, make_client  # noqa: E402

MODULES = "onboarding,catalog,admin,dq"


@pytest.fixture(autouse=True)
def fake_source(monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, modules=MODULES)


def _scan(client, sched_id):
    client.post(f"/api/schedules/{sched_id}/scan")
    run = next(r for r in client.get("/api/scans").json() if r["cadence_source_id"] == sched_id
               and r["review_status"] == "pending")
    assert client.post(f"/api/scans/{run['id']}/verify").status_code == 200


def _two_sources(client):
    """Two different sources (as if Databricks and Azure SQL), each with a scanned schema."""
    out = {}
    for name, container, schema in (("Lake", "retail_catalog", "sales"), ("Finance DB", "finance_catalog", "ledger")):
        src = client.post("/api/sources", json={"name": name, "source_type": "fake"}).json()
        sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": container,
                                                    "schema_name": schema, "cadence": "manual"}).json()
        _scan(client, sched["id"])
        out[name] = {"source": src, "schedule": sched}
    tables = {t["full_name"]: t for t in client.get("/api/catalog/tables").json()}
    return out, tables


def _person(client, email, roles, products=None):
    body = {"email": email, "roles": roles, **({"products": products} if products else {})}
    assert client.post("/api/admin/users", json=body).status_code == 201
    return {"X-Dev-User": email}


def _markets(client):
    apac = client.post("/api/markets", json={"kind": "region", "name": "APAC"}).json()
    india = client.post("/api/markets", json={"kind": "market", "name": "India", "region_id": apac["id"]}).json()
    uae = client.post("/api/markets", json={"kind": "market", "name": "UAE"}).json()
    return apac, india, uae


def test_a_product_from_single_tables_of_two_sources_with_its_business_plan(client):
    _, tables = _two_sources(client)
    orders, txns = tables["retail_catalog.sales.orders"], tables["finance_catalog.ledger.transactions"]
    apac, india, uae = _markets(client)
    r = client.post("/api/data-products", json={
        "name": "Order to cash", "description": "Orders joined to the ledger",
        "purpose": "How fast do orders turn into cash?", "used_by": "Finance ops; the cash dashboard",
        "refresh": "daily", "table_ids": [orders["id"], txns["id"]], "market_ids": [apac["id"], india["id"]]})
    assert r.status_code == 201, r.json()
    p = r.json()
    assert (p["purpose"], p["used_by"], p["refresh"]) == ("How fast do orders turn into cash?",
                                                          "Finance ops; the cash dashboard", "daily")
    assert {a["full_name"] for a in p["assets"]} == {orders["full_name"], txns["full_name"]}
    assert {a["source_name"] for a in p["assets"]} == {"Lake", "Finance DB"}
    assert p["table_count"] == 2 and p["schemas"] == []
    assert p["regions"] == [{"id": apac["id"], "name": "APAC"}]
    assert p["markets"] == [{"id": india["id"], "name": "India", "region_id": apac["id"]}]

    # the tables now show the product; a table that isn't in it doesn't
    listed = {t["full_name"]: t for t in client.get("/api/catalog/tables").json()}
    assert [x["name"] for x in listed[orders["full_name"]]["data_products"]] == ["Order to cash"]
    assert listed["retail_catalog.sales.order_items"]["data_products"] == []
    assert client.get(f"/api/data-products/{p['id']}").json()["can_manage"] is True


def test_rules_for_creating(client):
    _, tables = _two_sources(client)
    tid = tables["retail_catalog.sales.orders"]["id"]
    empty = client.post("/api/data-products", json={"name": "Empty"})          # a draft may start empty
    assert empty.status_code == 201 and empty.json()["status"] == "draft" and empty.json()["table_count"] == 0
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [tid], "refresh": "sometimes"}).status_code == 400
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [999999]}).status_code == 404
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [tid], "market_ids": [999]}).status_code == 404
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [tid]}).status_code == 201
    assert client.post("/api/data-products", json={"name": "X", "table_ids": [tid]}).status_code == 409   # same name


def test_schemas_and_tables_mixed_and_counted_once(client):
    srcs, tables = _two_sources(client)
    sales = srcs["Lake"]["schedule"]["id"]
    orders = tables["retail_catalog.sales.orders"]["id"]          # already in the sales schema
    txns = tables["finance_catalog.ledger.transactions"]["id"]
    p = client.post("/api/data-products", json={"name": "Mixed", "cadence_source_ids": [sales],
                                                "table_ids": [orders, txns]}).json()
    assert p["table_count"] == 2 + 1          # 2 tables in sales (orders counted once) + transactions


def test_a_product_keeps_its_tables_after_a_rescan_and_loses_them_with_the_source(client):
    srcs, tables = _two_sources(client)
    orders = tables["retail_catalog.sales.orders"]
    p = client.post("/api/data-products", json={"name": "Orders", "table_ids": [orders["id"]]}).json()
    _scan(client, srcs["Lake"]["schedule"]["id"])                  # new ids for every table
    again = client.get(f"/api/data-products/{p['id']}").json()
    asset = again["assets"][0]
    assert asset["missing"] is False and asset["table_id"] != orders["id"] and again["table_count"] == 1
    client.delete(f"/api/sources/{srcs['Lake']['source']['id']}")
    assert client.get(f"/api/data-products/{p['id']}").json()["assets"] == []


def test_updating_only_changes_what_is_sent_and_is_audited(client):
    _, tables = _two_sources(client)
    orders, txns = tables["retail_catalog.sales.orders"]["id"], tables["finance_catalog.ledger.transactions"]["id"]
    apac, india, uae = _markets(client)
    p = client.post("/api/data-products", json={"name": "P", "purpose": "Why", "refresh": "daily",
                                                "table_ids": [orders]}).json()
    u = client.patch(f"/api/data-products/{p['id']}", json={"table_ids": [orders, txns], "market_ids": [uae["id"]],
                                                            "refresh": "weekly"}).json()
    assert u["purpose"] == "Why" and u["refresh"] == "weekly" and u["table_count"] == 2
    assert [m["name"] for m in u["markets"]] == ["UAE"]
    assert client.patch(f"/api/data-products/{p['id']}", json={"purpose": None}).json()["purpose"] is None
    assert client.patch(f"/api/data-products/{p['id']}", json={"table_ids": []}).status_code == 200   # a draft can be emptied
    client.patch(f"/api/data-products/{p['id']}", json={"table_ids": [orders]})
    with client.app.state.ctx.db.connect() as c:
        c.execute("UPDATE data_products SET status = 'published' WHERE id = ?", (p["id"],))
    r = client.patch(f"/api/data-products/{p['id']}", json={"table_ids": []})
    assert r.status_code == 400 and "published" in r.json()["detail"]              # a published one can't
    log = client.get("/api/admin/audit?action=product.update").json()["items"]
    assert any("tables" in e["details"] and e["details"].get("refresh") == "weekly" for e in log)


def test_belonging_by_single_table_gives_the_products_people_their_rights(client):
    srcs, tables = _two_sources(client)
    orders = tables["retail_catalog.sales.orders"]
    items = tables["retail_catalog.sales.order_items"]
    p = client.post("/api/data-products", json={"name": "Orders", "table_ids": [orders["id"]]}).json()
    stew = _person(client, "stew@test.local", ["data_steward"], {"data_steward": [p["id"]]})
    owner = _person(client, "own@test.local", ["product_owner"], {"product_owner": [p["id"]]})
    ana = _person(client, "ana@test.local", ["data_analyst"])

    # steward: edits and checks quality of that table, not its neighbour
    assert client.get(f"/api/catalog/tables/{orders['id']}", headers=stew).json()["can_curate"] is True
    assert client.get(f"/api/catalog/tables/{items['id']}", headers=stew).json()["can_curate"] is False
    assert client.get(f"/api/dq/tables/{orders['id']}", headers=stew).json()["can_manage"] is True
    assert client.get(f"/api/dq/tables/{items['id']}", headers=stew).json()["can_manage"] is False
    # ...and may review scans of the schema the table is in
    _ = client.post(f"/api/schedules/{srcs['Lake']['schedule']['id']}/scan")
    flags = {r["cadence_source_id"]: r["can_review"] for r in client.get("/api/scans", headers=stew).json()
             if r["review_status"] == "pending"}
    assert flags.get(srcs["Lake"]["schedule"]["id"]) is True

    # the product's owner decides access requests for that table
    req = client.post("/api/access-requests", json={"table_id": orders["id"], "reason": "report"}, headers=ana).json()
    mine = client.get("/api/access-requests", headers=owner).json()["to_decide"]
    assert any(r["id"] == req["id"] and r["can_decide"] for r in mine)
    assert client.get(f"/api/catalog/tables/{orders['id']}").json()["owners"][0]["email"] == "own@test.local"


def test_regions_and_markets_are_kept_by_admins(client):
    apac, india, uae = _markets(client)
    ana = _person(client, "ana@test.local", ["data_analyst"])
    lists = client.get("/api/markets", headers=ana).json()                 # everyone can read them
    assert [m["name"] for m in lists["regions"]] == ["APAC"]
    assert {m["name"] for m in lists["markets"]} == {"India", "UAE"} and not lists["regions"][0]["can_manage"]
    assert client.post("/api/markets", json={"kind": "region", "name": "EMEA"}, headers=ana).status_code == 403
    assert client.post("/api/markets", json={"kind": "region", "name": "APAC"}).status_code == 409
    assert client.post("/api/markets", json={"kind": "planet", "name": "Mars"}).status_code == 400
    assert client.post("/api/markets", json={"kind": "region", "name": "X", "region_id": apac["id"]}).status_code == 400
    assert client.post("/api/markets", json={"kind": "market", "name": "Y", "region_id": uae["id"]}).status_code == 404

    renamed = client.patch(f"/api/markets/{uae['id']}", json={"name": "United Arab Emirates", "region_id": apac["id"]}).json()
    assert renamed["name"] == "United Arab Emirates" and renamed["region_id"] == apac["id"]

    _, tables = _two_sources(client)
    p = client.post("/api/data-products", json={"name": "P", "table_ids": [tables["retail_catalog.sales.orders"]["id"]],
                                                "market_ids": [apac["id"], india["id"]]}).json()
    assert client.delete(f"/api/markets/{apac['id']}").status_code == 204
    after = client.get(f"/api/data-products/{p['id']}").json()
    assert after["regions"] == [] and [m["name"] for m in after["markets"]] == ["India"]
    assert all(m["region_id"] is None for m in client.get("/api/markets").json()["markets"])
    actions = {e["action"] for e in client.get("/api/admin/audit").json()["items"]}
    assert {"region.create", "market.create", "market.update", "region.delete"} <= actions


def test_deleting_a_product_removes_its_tables_and_markets(client):
    _, tables = _two_sources(client)
    apac, _, _ = _markets(client)
    p = client.post("/api/data-products", json={"name": "P", "table_ids": [tables["retail_catalog.sales.orders"]["id"]],
                                                "market_ids": [apac["id"]]}).json()
    assert client.delete(f"/api/data-products/{p['id']}").status_code == 204
    with client.app.state.ctx.db.connect() as c:
        assert c.scalar("SELECT COUNT(*) FROM data_product_assets") == 0
        assert c.scalar("SELECT COUNT(*) FROM data_product_markets") == 0
    assert client.get("/api/markets").json()["regions"][0]["product_count"] == 0


def test_people_who_create_products_can_add_regions_and_markets_but_not_rename_them(client):
    owner = _person(client, "own@test.local", ["product_owner"])
    ana = _person(client, "ana@test.local", ["data_analyst"])
    assert client.get("/api/markets", headers=owner).json()["can_add"] is True
    assert client.get("/api/markets", headers=ana).json()["can_add"] is False
    made = client.post("/api/markets", json={"kind": "market", "name": "UAE"}, headers=owner)
    assert made.status_code == 201
    assert client.post("/api/markets", json={"kind": "market", "name": "uae"}, headers=owner).status_code == 409  # any case
    assert client.post("/api/markets", json={"kind": "region", "name": "uae"}, headers=owner).status_code == 201  # other kind
    assert client.post("/api/markets", json={"kind": "market", "name": "India"}, headers=ana).status_code == 403
    assert client.patch(f"/api/markets/{made.json()['id']}", json={"name": "U.A.E."}, headers=owner).status_code == 403
    assert client.delete(f"/api/markets/{made.json()['id']}", headers=owner).status_code == 403
    other = client.post("/api/markets", json={"kind": "market", "name": "India"}).json()
    assert client.patch(f"/api/markets/{other['id']}", json={"name": "UAE"}).status_code == 409
