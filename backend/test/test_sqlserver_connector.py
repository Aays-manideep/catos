"""
SQL Server connector tests with a FAKE connection (no driver, no server).
The fake answers by matching a piece of the SQL, and records every (database, sql, params).
"""

import pytest

from app.core.connectors.base import ConnectorError, NotConfiguredError, NotFoundError
from app.core.connectors.models import AssetType
from app.core.connectors.sqlserver import SqlServerConnector, format_type


class FakeCursor:
    def __init__(self, responses, log, database):
        self._responses, self._log, self._db = responses, log, database
        self._rows, self.description = [], []

    def execute(self, sql, params=()):
        self._log.append((self._db, sql, params))
        for key, (columns, rows) in self._responses.items():
            if key in sql:
                if isinstance(rows, Exception):
                    raise rows
                self.description = [(c,) for c in columns]
                self._rows = [tuple(r) for r in rows]
                return
        raise AssertionError(f"Unexpected SQL: {sql}")

    def fetchmany(self, size):
        batch, self._rows = self._rows[:size], self._rows[size:]
        return batch


def make(responses, **kw):
    log = []

    class Conn:
        def __init__(self, db):
            self.db = db

        def cursor(self):
            return FakeCursor(responses, log, self.db)

        def close(self):
            pass

    return SqlServerConnector(lambda db: Conn(db), **kw), log


def test_format_type_matches_ssms():
    assert format_type("nvarchar", 510, 0, 0) == "nvarchar(255)"
    assert format_type("nvarchar", -1, 0, 0) == "nvarchar(max)"
    assert format_type("varchar", 40, 0, 0) == "varchar(40)"
    assert format_type("decimal", 9, 18, 2) == "decimal(18,2)"
    assert format_type("datetime2", 8, 27, 7) == "datetime2(7)"
    assert format_type("int", 4, 10, 0) == "int"


def test_databases_hide_system_ones_unless_a_list_is_set():
    conn, log = make({"sys.databases": (["name"], [["master"], ["metadata-catalog"], ["tempdb"], ["sales"]])})
    assert [c.name for c in conn.list_containers()] == ["metadata-catalog", "sales"]
    fixed, _ = make({}, databases=["metadata-catalog"])
    assert [c.name for c in fixed.list_containers()] == ["metadata-catalog"]


def test_schemas_skip_system_schemas():
    conn, log = make({"sys.schemas": (["name", "description"],
                                      [["dbo", "Default"], ["sys", None], ["INFORMATION_SCHEMA", None], ["sales", None]])})
    assert [s.name for s in conn.list_schemas("db1")] == ["dbo", "sales"]
    assert log[0][0] == "db1"                     # queried inside that database


def test_tables_and_views_with_descriptions():
    conn, log = make({"FROM sys.objects": (["name", "type", "description"],
                                           [["orders", "U ", "One row per order"], ["v_open", "V ", None]])})
    assets = conn.list_assets("db1", "dbo")
    assert [(a.id, a.asset_type, a.description) for a in assets] == [
        ("db1.dbo.orders", AssetType.TABLE, "One row per order"), ("db1.dbo.v_open", AssetType.VIEW, None)]
    assert log[0][2] == ("dbo",)                  # schema passed as a parameter, not pasted into SQL


def test_missing_schema_is_not_found():
    conn, _ = make({"FROM sys.objects": (["name", "type", "description"], []),
                    "SELECT 1 AS ok": (["ok"], [])})
    with pytest.raises(NotFoundError, match="not found"):
        conn.list_assets("db1", "nope")


def test_columns_use_object_id_with_brackets():
    conn, log = make({"FROM sys.columns": (
        ["name", "type_name", "max_length", "precision", "scale", "is_nullable", "column_id", "description"],
        [["id", "int", 4, 10, 0, False, 1, None], ["name", "nvarchar", 510, 0, 0, True, 2, "Customer name"]])})
    cols = conn.get_columns("db1.dbo.my]table")
    assert [(c.name, c.data_type, c.nullable, c.position) for c in cols] == [
        ("id", "int", False, 0), ("name", "nvarchar(255)", True, 1)]
    assert cols[1].description == "Customer name"
    assert log[0][2] == ("[dbo].[my]]table]",)


def test_lineage_from_views_and_foreign_keys():
    cols = ["src_schema", "src_name", "src_type", "tgt_schema", "tgt_name", "tgt_type"]
    conn, _ = make({"sql_expression_dependencies": (cols, [["dbo", "orders", "U ", "dbo", "v_open", "V "]]),
                    "sys.foreign_keys": (cols, [["dbo", "customers", "U", "dbo", "orders", "U"]])})
    edges = conn.get_lineage("db1", "dbo")
    assert [(e.source, e.target, e.source_type, e.target_type) for e in edges] == [
        ("db1.dbo.orders", "db1.dbo.v_open", "TABLE", "VIEW"),
        ("db1.dbo.customers", "db1.dbo.orders", "TABLE", "TABLE")]


def test_login_failure_explains_the_fix():
    conn, _ = make({"SUSER_SNAME": (["who", "db"], Exception("[28000] Login failed for user '<token-identified principal>'. (18456)"))})
    with pytest.raises(ConnectorError, match="needs a user in this database"):
        conn.test_connection()


def test_bad_database_name_never_reaches_the_connection_string():
    from types import SimpleNamespace as NS
    settings = NS(sqlserver_server="srv", sqlserver_databases="", sqlserver_driver=None, azure_sql_server=None,
                  azure_sql_database=None, azure_sql_driver="ODBC Driver 18 for SQL Server", page_size=100)
    conn = SqlServerConnector.from_settings(settings, credential=object())
    assert conn.server == "srv.database.windows.net"
    with pytest.raises(NotFoundError, match="not a valid database name"):
        conn.list_schemas("x;Server=evil")


def test_falls_back_to_catos_own_database():
    from types import SimpleNamespace as NS
    settings = NS(sqlserver_server=None, sqlserver_databases=None, sqlserver_driver=None,
                  azure_sql_server="aays-metadata-sql.database.windows.net", azure_sql_database="metadata-catalog",
                  azure_sql_driver="ODBC Driver 18 for SQL Server", page_size=100)
    conn = SqlServerConnector.from_settings(settings, credential=object())
    assert conn.server == "aays-metadata-sql.database.windows.net" and conn.databases == ["metadata-catalog"]
    with pytest.raises(NotConfiguredError):
        SqlServerConnector.from_settings(NS(**{**vars(settings), "azure_sql_server": None}))
