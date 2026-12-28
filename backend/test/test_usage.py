"""The "Use this table" box: the name, a first query and a link, written the way each platform wants them."""

import pytest

from app.catalog.usage import how_to_use


def _t(kind, c="main", s="sales", t="orders", **kw):
    return {"source_type": kind, "container": c, "schema_name": s, "table_name": t, "full_name": f"{c}.{s}.{t}", **kw}


def test_databricks_name_query_and_link():
    u = how_to_use(_t("unity"), "adb-123.4.azuredatabricks.net/")
    assert u["name"] == "main.sales.orders"
    assert u["query"] == "SELECT *\nFROM main.sales.orders\nLIMIT 100" and u["language"] == "Databricks SQL"
    assert u["open_url"] == "https://adb-123.4.azuredatabricks.net/explore/data/main/sales/orders"
    assert u["open_label"] == "Open in Databricks"


def test_databricks_quotes_only_what_needs_it():
    u = how_to_use(_t("unity", c="dev-cat", s="sales", t="order lines"), "https://x.azuredatabricks.net")
    assert u["name"] == "`dev-cat`.sales.`order lines`"
    assert u["open_url"].endswith("/explore/data/dev-cat/sales/order%20lines")
    assert how_to_use(_t("unity", t="weird`name"))["name"] == "main.sales.`weird``name`"
    assert how_to_use(_t("unity", t="order"))["name"] == "main.sales.`order`"       # a reserved word


def test_no_link_without_a_workspace_or_on_plain_http():
    assert how_to_use(_t("unity"))["open_url"] is None
    assert how_to_use(_t("unity"), "http://insecure.example")["open_url"] is None


@pytest.mark.parametrize("kind,parts,name,query_start", [
    ("snowflake", ("SALES_DB", "PUBLIC", "ORDERS"), "SALES_DB.PUBLIC.ORDERS", "SELECT *\nFROM SALES_DB.PUBLIC.ORDERS"),
    ("snowflake", ("SALES_DB", "PUBLIC", "Orders"), 'SALES_DB.PUBLIC."Orders"', "SELECT *"),
    ("sqlserver", ("crm", "dbo", "Order Lines"), "[crm].[dbo].[Order Lines]", "SELECT TOP (100) *\nFROM [crm].[dbo].[Order Lines]"),
    ("postgres", ("shop", "public", "orders"), "public.orders", "-- connect to the shop database"),
    ("postgres", ("shop", "public", "Orders"), 'public."Orders"', "-- connect"),
])
def test_each_platform_quotes_its_own_way(kind, parts, name, query_start):
    u = how_to_use(_t(kind, *parts))
    assert u["name"] == name and u["query"].startswith(query_start)


def test_power_bi_tables_get_dax_and_reports_get_their_link():
    model = how_to_use(_t("powerbi", c="CatOS test", s="Sales model", t="Customer's orders", asset_type="table"))
    assert model["language"] == "DAX" and model["query"] == "EVALUATE\nTOPN(100, 'Customer''s orders')"
    report = how_to_use(_t("powerbi", t="Sales report", asset_type="report",
                           location="https://app.powerbi.com/groups/g/reports/r"))
    assert report["query"] is None and report["open_url"].startswith("https://app.powerbi.com")
    assert report["open_label"] == "Open in Power BI"


def test_storage_files_get_a_databricks_query_when_spark_can_read_them():
    delta = how_to_use(_t("adls", format="delta", location="abfss://raw@acct.dfs.core.windows.net/sales/orders"))
    assert delta["query"] == "SELECT *\nFROM delta.`abfss://raw@acct.dfs.core.windows.net/sales/orders`\nLIMIT 100"
    csv = how_to_use(_t("adls", format="csv", location="abfss://raw@acct.dfs.core.windows.net/it's.csv"))
    assert "read_files('abfss://raw@acct.dfs.core.windows.net/it''s.csv', format => 'csv')" in csv["query"]
    assert how_to_use(_t("adls", format="xlsx", location="abfss://raw@a/x.xlsx"))["query"] is None


def test_the_table_page_includes_it(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from app.core.connectors import registry
    from test.helpers import make_client
    monkeypatch.setattr(registry, "_fake_enabled", lambda: True)
    client = make_client(tmp_path, modules="onboarding,catalog,admin")
    src = client.post("/api/sources", json={"name": "Demo lake", "source_type": "fake"}).json()
    sched = client.post("/api/schedules", json={"source_system_id": src["id"], "container": "retail_catalog",
                                                "schema_name": "sales", "cadence": "manual"}).json()
    client.post(f"/api/schedules/{sched['id']}/scan")
    client.post(f"/api/scans/{client.get('/api/scans').json()[0]['id']}/verify")
    t = client.get("/api/catalog/tables").json()[0]
    use = client.get(f"/api/catalog/tables/{t['id']}").json()["use"]
    assert use["name"] == t["full_name"] and use["query"].endswith("LIMIT 100")
