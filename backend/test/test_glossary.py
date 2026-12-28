"""The business glossary: terms with what they mean, linked to the columns that hold them (Hardik's sketch:
column > description and business glossary description). Also the Loomstead demo catalog for laptops."""

import pytest

pytest.importorskip("fastapi")

from test.helpers import make_client  # noqa: E402
from test.test_onboarding_flow import _person, _product, _tables, fake_source  # noqa: E402,F401


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path, modules="onboarding,catalog,admin")


def test_terms_are_kept_by_stewards_and_linked_to_columns(client):
    t = _tables(client)
    orders = t["orders"]
    term = client.post("/api/glossary", json={"name": "Order value", "definition": "What the customer pays, tax included."})
    assert term.status_code == 201, term.text
    tid = term.json()["id"]
    # one "Order value" however it's typed
    assert client.post("/api/glossary", json={"name": "order VALUE", "definition": "x"}).status_code == 409
    assert client.post("/api/glossary", json={"name": " ", "definition": "x"}).status_code == 400
    assert client.post("/api/glossary", json={"name": "Empty", "definition": ""}).status_code == 400

    column = next(c["column_name"] for c in client.get(f"/api/catalog/tables/{orders['id']}").json()["columns"])
    r = client.put(f"/api/catalog/tables/{orders['id']}/columns/{column}/term", json={"term_id": tid})
    assert r.status_code == 200, r.text
    col = next(c for c in r.json()["columns"] if c["column_name"] == column)
    assert col["term"] == {"id": tid, "name": "Order value", "definition": "What the customer pays, tax included."}
    listed = client.get("/api/glossary").json()
    assert listed["can_edit"] is True and listed["terms"][0]["column_count"] == 1
    assert client.get(f"/api/glossary/{tid}/columns").json()[0]["table_id"] == orders["id"]

    # an analyst can read the glossary but not change it, nor link columns
    analyst = _person(client, "ana@x.com", ["data_analyst"])
    assert client.get("/api/glossary", headers=analyst).json()["can_edit"] is False
    assert client.post("/api/glossary", headers=analyst, json={"name": "A", "definition": "b"}).status_code == 403
    assert client.put(f"/api/catalog/tables/{orders['id']}/columns/{column}/term", headers=analyst,
                      json={"term_id": None}).status_code == 403
    # a steward of any product keeps the glossary
    p = _product(client, [orders["id"]])
    steward = _person(client, "stew@x.com", ["data_steward"], {"data_steward": [p["id"]]})
    assert client.patch(f"/api/glossary/{tid}", headers=steward, json={"definition": "Paid, tax included."}).status_code == 200

    # unknown column or term: clear errors; unlinking and deleting work
    assert client.put(f"/api/catalog/tables/{orders['id']}/columns/nope/term", json={"term_id": tid}).status_code == 404
    assert client.put(f"/api/catalog/tables/{orders['id']}/columns/{column}/term", json={"term_id": 999}).status_code == 400
    assert client.delete(f"/api/glossary/{tid}").status_code == 204
    col = next(c for c in client.get(f"/api/catalog/tables/{orders['id']}").json()["columns"] if c["column_name"] == column)
    assert col["term"] is None


def test_demo_catalog_only_when_switched_on(client, monkeypatch):
    from app.core.connectors import fake
    from app.core.connectors.fake import FakeConnector
    monkeypatch.setattr(fake, "_demo_on", lambda: False)
    assert "loomstead_demo" not in [c.name for c in FakeConnector().list_containers()]
    monkeypatch.setattr(fake, "_demo_on", lambda: True)
    conn = FakeConnector()
    assert "loomstead_demo" in [c.name for c in conn.list_containers()]
    reports = conn.list_assets("loomstead_demo", "reports")
    assert reports and all(a.asset_type.value == "report" for a in reports)
    cols = conn.get_columns("loomstead_demo.gold_supply.inventory_health")
    assert cols[0].description and any(e.target.endswith("inventory_health") for e in conn.get_lineage("loomstead_demo", "gold_supply"))
