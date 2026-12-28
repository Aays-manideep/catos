"""Tests for the connector logic. No FastAPI or cloud access needed."""

import pytest

from app.core.connectors.base import BaseConnector, NotFoundError
from app.core.connectors.registry import UnknownSourceError, available_sources, get_connector
from app.core.connectors.fake import FakeConnector


@pytest.fixture
def conn() -> FakeConnector:
    return FakeConnector()


def test_connection_ok(conn):
    assert conn.test_connection().ok is True


def test_full_walk_down_the_tree(conn):
    """containers -> schemas -> assets -> columns, the same path the UI will take."""
    containers = [c.name for c in conn.list_containers()]
    assert "retail_catalog" in containers

    schemas = [s.name for s in conn.list_schemas("retail_catalog")]
    assert schemas == ["sales", "customers"]

    assets = conn.list_assets("retail_catalog", "sales")
    assert [a.id for a in assets] == ["retail_catalog.sales.orders", "retail_catalog.sales.order_items"]

    columns = conn.get_columns("retail_catalog.sales.orders")
    assert columns[0].name == "order_id"
    assert columns[0].nullable is False
    assert [c.position for c in columns] == list(range(len(columns)))


@pytest.mark.parametrize("call", [
    lambda c: c.list_schemas("nope"),
    lambda c: c.list_assets("retail_catalog", "nope"),
    lambda c: c.get_columns("retail_catalog.sales.nope"),
    lambda c: c.get_columns("not-a-valid-id"),
])
def test_missing_things_raise_not_found(conn, call):
    with pytest.raises(NotFoundError):
        call(conn)


def test_registry():
    assert "fake" in available_sources()
    assert isinstance(get_connector("FAKE"), BaseConnector)  # case-insensitive
    with pytest.raises(UnknownSourceError):
        get_connector("oracle")


def test_cannot_create_incomplete_connector():
    """The ABC contract: forgetting a method makes the class unusable."""
    class Broken(BaseConnector):
        def test_connection(self): ...

    with pytest.raises(TypeError):
        Broken()
