"""API tests: the full flow over HTTP on a temporary database, plus sign-in and roles."""

import pytest

pytest.importorskip("fastapi")

from test.helpers import ADMIN, make_client  # noqa: E402


@pytest.fixture(autouse=True)
def fake_source(monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)   # no "with": the background scheduler does not start in tests


def test_full_admin_flow(client):
    # 1. register a source and browse it live
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    assert client.post(f"/api/sources/{src['id']}/test").json()["ok"] is True
    containers = client.get(f"/api/sources/{src['id']}/containers").json()
    assert "retail_catalog" in [c["name"] for c in containers]

    # 2. schedule a schema and scan it now
    sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                "schema_name": "sales", "cadence": "daily"}).json()
    assert sched["next_run_at"] is not None
    assert client.post(f"/api/schedules/{sched['id']}/scan").status_code == 202

    # 3. the scan waits for review
    run = client.get("/api/scans").json()[0]
    assert run["status"] == "success" and run["review_status"] == "pending" and run["can_review"] is True
    changes = client.get(f"/api/scans/{run['id']}/changes").json()
    assert changes["is_first_scan"] is True and len(changes["added_tables"]) == 2
    assert client.get("/api/catalog/tables").json() == []

    # 4. verify -> metadata becomes current
    assert client.post(f"/api/scans/{run['id']}/verify").json()["review_status"] == "verified"
    tables = client.get("/api/catalog/tables").json()
    assert len(tables) == 2
    assert len(client.get(f"/api/catalog/tables/{tables[0]['id']}").json()["columns"]) > 0
    assert client.post(f"/api/scans/{run['id']}/verify").status_code == 409   # can't verify twice

    # 5. data product from 1 schema, then rename it
    product = client.post("/api/data-products", json={"name": "Sales", "cadence_source_ids": [sched["id"]]}).json()
    assert product["table_count"] == 2
    assert client.patch(f"/api/data-products/{product['id']}", json={"name": "Sales 360"}).json()["name"] == "Sales 360"
    summary = client.get("/api/summary").json()
    assert summary["tables"] == 2 and summary["data_products"] == 1 and summary["pending_reviews"] == 0
    assert summary["people"] == 1 and {m["name"] for m in summary["modules"]} == {"onboarding", "catalog", "admin"}


def test_validation_errors(client):
    assert client.post("/api/sources", json={"name": "X", "source_type": "oracle"}).status_code == 400
    client.post("/api/sources", json={"name": "Dup", "source_type": "fake"})
    assert client.post("/api/sources", json={"name": "Dup", "source_type": "fake"}).status_code == 409
    assert client.post("/api/schedules", json={"source_system_id": 999, "container": "a", "schema_name": "b"}).status_code == 404
    assert client.post("/api/schedules", json={"source_system_id": 1, "container": "a", "schema_name": "b",
                                               "cadence": "every_minute"}).status_code == 422


def test_data_product_schema_limit(client):
    src = client.post("/api/sources", json={"name": "Demo", "source_type": "fake"}).json()
    ids = [client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                               "schema_name": s, "cadence": "manual"}).json()["id"]
           for s in ["sales", "customers"]]
    third = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "finance_catalog",
                                                "schema_name": "ledger", "cadence": "manual"}).json()["id"]
    assert client.post("/api/data-products", json={"name": "Two", "cadence_source_ids": ids}).status_code == 201
    assert client.post("/api/data-products", json={"name": "Three", "cadence_source_ids": ids + [third]}).status_code == 400


# ------------------------------------------------------------- sign-in & roles
def test_me_shows_roles_and_permissions(client):
    me = client.get("/api/me").json()
    assert me["email"] == ADMIN and me["roles"] == ["admin"] and me["permissions"]["users.manage"] is True
    assert len(client.get("/api/roles").json()) == 5


def test_nobody_picked_gets_403_with_a_clear_message(tmp_path):
    anon = make_client(tmp_path, as_user=None)
    resp = anon.get("/api/sources")
    assert resp.status_code == 403 and "don't have access yet" in resp.json()["detail"]
    assert anon.get("/api/me").json()["known"] is False          # the page can still ask who you are


def test_easyauth_needs_microsoft_sign_in_and_ignores_the_dev_header(tmp_path):
    prod = make_client(tmp_path, auth_mode="easyauth")
    assert prod.get("/api/sources").status_code == 401           # X-Dev-User alone is not a sign-in
    assert prod.get("/api/dev/users").status_code == 404         # no switcher in production
    ok = prod.get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL-NAME": ADMIN}).json()
    assert ok["roles"] == ["admin"]


def test_admin_adds_an_analyst_who_can_read_but_not_change(client, tmp_path):
    assert client.post("/api/admin/users", json={"email": "ana@test.local", "roles": ["data_analyst"]}).status_code == 201
    assert "ana@test.local" in [u["email"] for u in client.get("/api/dev/users").json()]
    ana = {"X-Dev-User": "ana@test.local"}
    assert client.get("/api/sources", headers=ana).status_code == 200
    resp = client.post("/api/sources", json={"name": "Nope", "source_type": "fake"}, headers=ana)
    assert resp.status_code == 403 and "manage sources" in resp.json()["detail"]
    assert client.get("/api/admin/users", headers=ana).status_code == 403


def test_people_api_guards(client):
    me = client.get("/api/admin/users").json()[0]
    assert client.patch(f"/api/admin/users/{me['id']}", json={"roles": ["data_analyst"]}).status_code == 409
    assert client.delete(f"/api/admin/users/{me['id']}").status_code == 409
    assert client.post("/api/admin/users", json={"email": "x@test.local", "roles": ["wizard"]}).status_code == 400


def test_static_web_apps_sign_in_over_http(tmp_path):
    import base64, json
    api = make_client(tmp_path, as_user=None, auth_mode="swa")
    assert api.get("/api/sources").status_code == 401
    principal = base64.b64encode(json.dumps({"identityProvider": "aad", "userDetails": ADMIN,
                                             "userRoles": ["anonymous", "authenticated"]}).encode()).decode()
    me = api.get("/api/me", headers={"x-ms-client-principal": principal}).json()
    assert me["roles"] == ["admin"] and me["auth_mode"] == "swa"
