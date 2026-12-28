"""Power BI connector, against answers shaped like the real API (from the CatOS test workspace)."""

import pytest

from app.core.connectors.base import ConnectorError, NotFoundError
from app.core.connectors.powerbi import PowerBIConnector, source_tables

G, D = "fdc6990a-8d99-46db-8b10-f97f058f9b27", "bb46808b-265a-434e-bebb-217d213bb032"
M_SQL = ('let Source = Sql.Database("aays-metadata-sql.database.windows.net", "metadata-catalog"), '
         'dbo_table_metadata = Source{[Schema="dbo",Item="table_metadata"]}[Data] in dbo_table_metadata')
M_DBX = ('let Source = Databricks.Catalogs("adb-1.azuredatabricks.net", "/sql/1.0/warehouses/x"), '
         'c = Source{[Name="main",Kind="Database"]}[Data], s = c{[Name="sales",Kind="Schema"]}[Data], '
         't = s{[Name="orders",Kind="Table"]}[Data] in t')


class FakeApi:
    def __init__(self, partitions=True):
        self.calls, self.partitions = [], partitions

    def __call__(self, method, url, body):
        path = url.split("/myorg", 1)[1]
        self.calls.append((method, path, body))
        if path.startswith("/groups?"):
            return {"value": [{"id": G, "name": "CatOS test"}, {"id": "g2", "name": "Finance"}]}
        if path == f"/groups/{G}/datasets":
            return {"value": [{"id": D, "name": "CatOS test report"}]}
        if path == f"/groups/{G}/reports":
            return {"value": [{"id": "r1", "name": "CatOS test report", "datasetId": D, "webUrl": "https://app.powerbi.com/r1"},
                              {"id": "r2", "name": "Other", "datasetId": "elsewhere"}]}
        if path.endswith("/datasources"):
            return {"value": [{"datasourceType": "Sql", "connectionDetails": {
                "server": "aays-metadata-sql.database.windows.net", "database": "metadata-catalog"}}]}
        if path.endswith("/executeQueries"):
            q = body["queries"][0]["query"]
            rows = {
                "EVALUATE INFO.VIEW.TABLES()": [
                    {"[ID]": 12, "[Name]": "column_metadata", "[IsHidden]": False, "[StorageMode]": "Import"},
                    {"[ID]": 15, "[Name]": "table_metadata", "[IsHidden]": False, "[StorageMode]": "Import"},
                    {"[ID]": 20, "[Name]": "LocalDateTable_1", "[IsHidden]": True}],
                "EVALUATE INFO.VIEW.COLUMNS()": [
                    {"[Table]": "table_metadata", "[Name]": "schema_name", "[DataType]": "String"},
                    {"[Table]": "table_metadata", "[Name]": "full_name", "[DataType]": "String"},
                    {"[Table]": "table_metadata", "[Name]": "RowNumber-2662979B", "[DataType]": "Int64"},
                    {"[Table]": "column_metadata", "[Name]": "column_name", "[DataType]": "String"}],
                "EVALUATE INFO.VIEW.MEASURES()": [
                    {"[Table]": "table_metadata", "[Name]": "Tables", "[Expression]": "COUNTROWS(table_metadata)"}],
            }.get(q)
            if q == "EVALUATE INFO.PARTITIONS()":
                if not self.partitions:
                    raise ConnectorError("Power BI said 400: not allowed")
                rows = [{"[TableID]": 15, "[QueryDefinition]": M_SQL}, {"[TableID]": 12, "[QueryDefinition]": M_SQL.replace("table_metadata", "column_metadata")}]
            return {"results": [{"tables": [{"rows": rows or []}]}]}
        raise AssertionError(path)


def _pbi(**kw):
    api = FakeApi(**kw)
    return PowerBIConnector(lambda: "token", http=api), api


def test_workspaces_models_tables_and_reports():
    pbi, _ = _pbi()
    assert pbi.test_connection().ok
    assert [c.name for c in pbi.list_containers()] == ["CatOS test", "Finance"]
    assert [s.name for s in pbi.list_schemas("CatOS test")] == ["CatOS test report"]
    assets = pbi.list_assets("CatOS test", "CatOS test report")
    assert [(a.name, a.asset_type.value) for a in assets] == [
        ("column_metadata", "table"), ("table_metadata", "table"), ("CatOS test report", "report")]  # hidden date table left out
    assert assets[2].location == "https://app.powerbi.com/r1"
    cols = pbi.get_columns("CatOS test.CatOS test report.table_metadata")
    assert [(c.name, c.data_type) for c in cols] == [("schema_name", "string"), ("full_name", "string"), ("Tables", "measure")]
    assert pbi.get_columns("CatOS test.CatOS test report.CatOS test report") == []
    with pytest.raises(NotFoundError):
        pbi.list_schemas("Nope")


def test_only_listed_workspaces():
    pbi = PowerBIConnector(lambda: "t", ["finance "], http=FakeApi())
    assert [c.name for c in pbi.list_containers()] == ["Finance"]


def test_lineage_from_source_table_to_report():
    pbi, _ = _pbi()
    pbi.list_assets("CatOS test", "CatOS test report")
    edges = {(e.source, e.target) for e in pbi.get_lineage("CatOS test", "CatOS test report")}
    assert ("metadata-catalog.dbo.table_metadata", "CatOS test.CatOS test report.table_metadata") in edges
    assert ("CatOS test.CatOS test report.table_metadata", "CatOS test.CatOS test report.CatOS test report") in edges
    assert len(edges) == 4


def test_lineage_without_partition_access_still_links_reports():
    pbi, _ = _pbi(partitions=False)
    pbi.list_assets("CatOS test", "CatOS test report")
    edges = {(e.source, e.target) for e in pbi.get_lineage("CatOS test", "CatOS test report")}
    # report links, plus "this database, any schema" guesses for the scanner to resolve by name
    assert ("metadata-catalog.*.table_metadata", "CatOS test.CatOS test report.table_metadata") in edges
    assert ("CatOS test.CatOS test report.table_metadata", "CatOS test.CatOS test report.CatOS test report") in edges
    assert len(edges) == 4


def test_scanner_keeps_a_guess_only_with_one_match():
    from types import SimpleNamespace
    from app.onboarding.scanner import Scanner
    tables = {("metadata-catalog", "table_metadata"): ["metadata-catalog.dbo.table_metadata"],
              ("metadata-catalog", "users"): ["metadata-catalog.dbo.users", "metadata-catalog.audit.users"]}
    repo = SimpleNamespace(find_current_tables=lambda container, table_name: tables.get((container, table_name), []))
    scanner = Scanner.__new__(Scanner)
    scanner.repo = repo
    edges = [{"source": "metadata-catalog.*.table_metadata", "target": "w.m.table_metadata"},
             {"source": "metadata-catalog.*.users", "target": "w.m.users"},          # two matches: dropped
             {"source": "metadata-catalog.*.missing", "target": "w.m.missing"},      # none: dropped
             {"source": "w.m.table_metadata", "target": "w.m.report"}]               # not a guess: kept
    kept, note = scanner._resolve_guesses(edges)
    assert [e["source"] for e in kept] == ["metadata-catalog.dbo.table_metadata", "w.m.table_metadata"]
    assert note.startswith("2 source table(s) not linked")


def test_source_tables_from_power_query():
    assert source_tables(M_SQL) == ["metadata-catalog.dbo.table_metadata"]
    assert source_tables(M_DBX) == ["main.sales.orders"]
    assert source_tables('Source{[Schema="dbo",Item="x"]}[Data]', "db") == ["db.dbo.x"]
    assert source_tables("let a = 1 in a") == []


def test_no_workspaces_is_not_ok():
    class Empty(FakeApi):
        def __call__(self, method, url, body):
            return {"value": []}
    pbi = PowerBIConnector(lambda: "t", http=Empty())
    assert not pbi.test_connection().ok
