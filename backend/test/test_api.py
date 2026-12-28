"""Tests for the HTTP layer. Needs fastapi + httpx installed (see requirements.txt)."""

import pytest

pytest.importorskip("fastapi")

from test.helpers import make_client  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.core.connectors import registry
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)
    return make_client(tmp_path)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_list_source_types(client):
    assert "fake" in client.get("/sources").json()


def test_walk_tree_over_http(client):
    assert client.get("/sources/fake/test").json()["ok"] is True
    assert client.get("/sources/fake/containers").status_code == 200
    assets = client.get("/sources/fake/containers/retail_catalog/schemas/sales/assets").json()
    asset_id = assets[0]["id"]
    cols = client.get(f"/sources/fake/assets/{asset_id}/columns").json()
    assert cols[0]["name"] == "order_id"


def test_unknown_source_is_404(client):
    assert client.get("/sources/oracle/containers").status_code == 404


def test_missing_schema_is_404(client):
    assert client.get("/sources/fake/containers/retail_catalog/schemas/nope/assets").status_code == 404


def test_unconfigured_source_is_503(client, monkeypatch):
    from app.core.connectors import registry as connector_registry
    from app.core.connectors.base import NotConfiguredError

    def not_configured():
        raise NotConfiguredError("set DATABRICKS_HOST")

    monkeypatch.setitem(connector_registry._FACTORIES, "unity", not_configured)
    monkeypatch.setattr(connector_registry, "_cache", {})
    resp = client.get("/sources/unity/test")
    assert resp.status_code == 503
    assert "DATABRICKS_HOST" in resp.json()["detail"]
