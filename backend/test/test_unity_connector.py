"""
Unity Catalog connector tests with a FAKE WorkspaceClient.
No Databricks account needed: we only check that our code calls the SDK
correctly and translates its answers into our common shape.
"""

from enum import Enum
from types import SimpleNamespace as NS

import pytest

from app.core.connectors.models import AssetType
from app.core.connectors.base import ConnectorError, NotFoundError
from app.core.connectors.unity import NotFound, PermissionDenied, UnityCatalogConnector


class TableType(Enum):  # mimics the SDK's enums
    MANAGED = "MANAGED"
    VIEW = "VIEW"


class Format(Enum):
    DELTA = "DELTA"


class FakeTables:
    def __init__(self):
        self.list_calls = []

    def list(self, catalog_name, schema_name, max_results=None):
        self.list_calls.append(max_results)
        if schema_name == "secret":
            raise PermissionDenied("no access")
        return iter([
            NS(name="orders", full_name=f"{catalog_name}.{schema_name}.orders",
               table_type=TableType.MANAGED, data_source_format=Format.DELTA,
               storage_location="abfss://lake/orders", comment="All orders"),
            NS(name="orders_v", full_name=f"{catalog_name}.{schema_name}.orders_v",
               table_type=TableType.VIEW, data_source_format=None, storage_location=None, comment=None),
        ])

    def get(self, full_name):
        if full_name == "samples.bakehouse.shared_table":
            return NS(columns=None)  # how shared (Delta Sharing) tables can come back
        if full_name != "main.sales.orders":
            raise NotFound("table not found")
        return NS(columns=[
            NS(name="order_id", type_text="bigint", type_name=None, nullable=False, position=0, comment="PK"),
            NS(name="amount", type_text="decimal(10,2)", type_name=None, nullable=None, position=None, comment=None),
        ])


@pytest.fixture
def fake_client():
    return NS(
        current_user=NS(me=lambda: NS(user_name="manideep@aays.com")),
        catalogs=NS(list=lambda max_results=None: iter([NS(name="main", comment="Main catalog"),
                                                         NS(name="system", comment=None)])),
        schemas=NS(list=lambda catalog_name, max_results=None: iter([
            NS(name="sales", comment=None), NS(name="information_schema", comment=None)])),
        tables=FakeTables(),
    )


@pytest.fixture
def conn(fake_client):
    return UnityCatalogConnector(fake_client, page_size=100)


def test_connection(conn):
    assert "manideep@aays.com" in conn.test_connection().message


def test_list_containers(conn):
    assert [c.name for c in conn.list_containers()] == ["main", "system"]


def test_list_schemas_hides_information_schema(conn):
    assert [s.name for s in conn.list_schemas("main")] == ["sales"]


def test_system_catalog_keeps_information_schema(conn):
    """system.information_schema holds metadata for ALL catalogs, so it stays visible."""
    assert "information_schema" in [s.name for s in conn.list_schemas("system")]


def test_list_assets_maps_types_and_uses_paging(conn, fake_client):
    assets = conn.list_assets("main", "sales")
    orders, view = assets
    assert orders.id == "main.sales.orders"
    assert orders.asset_type == AssetType.TABLE
    assert orders.format == "delta"
    assert view.asset_type == AssetType.VIEW
    assert fake_client.tables.list_calls == [100]  # page size passed through = batching


def test_get_columns(conn):
    cols = conn.get_columns("main.sales.orders")
    assert [(c.name, c.data_type, c.nullable, c.position) for c in cols] == [
        ("order_id", "bigint", False, 0),
        ("amount", "decimal(10,2)", True, 1),  # None nullable -> True, None position -> index
    ]


def test_errors_are_translated(conn):
    with pytest.raises(NotFoundError):
        conn.get_columns("main.sales.missing")
    with pytest.raises(NotFoundError):
        conn.get_columns("bad-id")
    with pytest.raises(ConnectorError):
        conn.list_assets("main", "secret")


# ---- choosing how to log in ----

def _settings(**overrides):
    base = dict(databricks_host="https://adb-123.azuredatabricks.net", databricks_token=None,
                databricks_client_id=None, databricks_client_secret=None, databricks_tenant_id=None,
                databricks_auth_type=None)
    base.update(overrides)
    return NS(**base)


def test_auth_token_first():
    kw = UnityCatalogConnector.client_kwargs(_settings(databricks_token="dapi1", databricks_auth_type="azure-cli"))
    assert kw == {"host": "https://adb-123.azuredatabricks.net", "token": "dapi1"}


def test_auth_service_principal():
    kw = UnityCatalogConnector.client_kwargs(_settings(databricks_client_id="id", databricks_client_secret="s"))
    assert kw["client_id"] == "id" and kw["client_secret"] == "s" and "token" not in kw
    assert kw["auth_type"] == "oauth-m2m"


def test_auth_service_principal_with_an_azure_secret():
    # A secret made in Azure (App registration) goes to Databricks as an Entra sign-in, and wins over an
    # App Service setting like DATABRICKS_AUTH_TYPE=azure-msi.
    kw = UnityCatalogConnector.client_kwargs(_settings(
        databricks_client_id="00dfbb55", databricks_client_secret="s", databricks_tenant_id="f9233a40",
        databricks_auth_type="azure-msi"))
    assert kw == {"host": "https://adb-123.azuredatabricks.net", "auth_type": "azure-client-secret",
                  "azure_client_id": "00dfbb55", "azure_client_secret": "s", "azure_tenant_id": "f9233a40"}


def test_auth_tenant_alone_is_not_enough():
    kw = UnityCatalogConnector.client_kwargs(_settings(databricks_tenant_id="t", databricks_auth_type="azure-cli"))
    assert kw["auth_type"] == "azure-cli" and "azure_tenant_id" not in kw


def test_auth_azure_cli_when_tokens_disabled():
    kw = UnityCatalogConnector.client_kwargs(_settings(databricks_auth_type="azure-cli"))
    assert kw == {"host": "https://adb-123.azuredatabricks.net", "auth_type": "azure-cli"}


def test_auth_missing_gives_clear_error():
    from app.core.connectors.base import NotConfiguredError
    with pytest.raises(NotConfiguredError, match="DATABRICKS_AUTH_TYPE"):
        UnityCatalogConnector.client_kwargs(_settings())
    with pytest.raises(NotConfiguredError, match="DATABRICKS_HOST"):
        UnityCatalogConnector.client_kwargs(_settings(databricks_host=None, databricks_token="x"))


def test_table_without_column_metadata_is_explained(conn):
    """Found on a real workspace: shared tables returned no columns -> clear 422, not a silent []."""
    from app.core.connectors.base import UnsupportedAssetError
    with pytest.raises(UnsupportedAssetError, match="no column metadata"):
        conn.get_columns("samples.bakehouse.shared_table")


# ---- clear reasons when Databricks says no ----

from app.core.connectors.unity import databricks_reason, signed_in_as

YOUR_403 = ("unable to parse response. This is likely a bug in the Databricks SDK for Python or the underlying API. "
            "Please report this issue ... Request log:```GET /api/2.0/preview/scim/v2/Me\n< 403 Forbidden\n"
            "< User not authorized.```")


def test_not_in_the_workspace_says_so_and_names_who():
    msg = databricks_reason(PermissionDenied(YOUR_403), "service principal 00dfbb55")
    assert "doesn't recognise service principal 00dfbb55" in msg and "Service principals > Add" in msg
    assert "Request log" not in msg and "bug in the Databricks SDK" not in msg


def test_missing_grant_names_the_grants():
    msg = databricks_reason(PermissionDenied("User does not have USE CATALOG on Catalog 'data_pulse'."), "your az login")
    assert msg.startswith("your az login isn't allowed") and "USE CATALOG on Catalog 'data_pulse'" in msg


def test_scan_error_carries_the_reason():
    class Catalogs:
        def list(self, **kw):
            raise PermissionDenied(YOUR_403)
    conn = UnityCatalogConnector(NS(catalogs=Catalogs()), who="service principal 00dfbb55")
    with pytest.raises(ConnectorError, match="doesn't recognise service principal 00dfbb55"):
        list(conn.list_containers())


def test_who_never_includes_the_secret():
    s = _settings(databricks_client_id="00dfbb55", databricks_client_secret="TOP-SECRET", databricks_tenant_id="t")
    assert signed_in_as(s) == "service principal 00dfbb55" and "TOP-SECRET" not in signed_in_as(s)
    assert signed_in_as(_settings(databricks_auth_type="azure-cli")) == "your az login"
