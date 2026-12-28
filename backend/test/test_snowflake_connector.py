"""
Snowflake connector tests with a FAKE connection/cursor.
The fake records every SQL statement, so we can check what we send.
"""

import pytest

from app.core.connectors.models import AssetType
from app.core.connectors.base import ConnectorError, NotFoundError
from app.core.connectors.snowflake import ProgrammingError, SnowflakeConnector, _quote_ident


class FakeCursor:
    def __init__(self, responses, log):
        self._responses = responses
        self._log = log
        self._rows = []
        self.description = []

    def execute(self, sql, params=None):
        self._log.append((sql, params))
        for key, (columns, rows, error) in self._responses.items():
            if key in sql:
                if error:
                    raise error
                self.description = [(c,) for c in columns]
                self._rows = list(rows)
                return
        raise AssertionError(f"Unexpected SQL: {sql}")

    def fetchmany(self, size):
        batch, self._rows = self._rows[:size], self._rows[size:]
        return batch


class FakeConnection:
    def __init__(self, responses, log):
        self._responses = responses
        self._log = log
        self.closed = False

    def cursor(self):
        return FakeCursor(self._responses, self._log)

    def close(self):
        self.closed = True


RESPONSES = {
    "CURRENT_USER()": (["USER_NAME", "ROLE_NAME"], [("MANIDEEP", "ANALYST")], None),
    "SHOW DATABASES": (["created_on", "name", "comment"],
                       [("2026", "SALES_DB", "Sales"), ("2026", "SNOWFLAKE_SAMPLE_DATA", "")], None),
    "SCHEMATA": (["SCHEMA_NAME", "COMMENT"], [("PUBLIC", None), ("RAW", "landing")], None),
    "INFORMATION_SCHEMA.TABLES": (["TABLE_NAME", "TABLE_TYPE", "COMMENT"],
                                  [(f"T{i}", "BASE TABLE", None) for i in range(5)] + [("V1", "VIEW", None)],
                                  None),
    "INFORMATION_SCHEMA.COLUMNS": (
        ["COLUMN_NAME", "DATA_TYPE", "IS_NULLABLE", "ORDINAL_POSITION", "COMMENT",
         "NUMERIC_PRECISION", "NUMERIC_SCALE"],
        [("ID", "NUMBER", "NO", 1, "primary key", 38, 0), ("NAME", "TEXT", "YES", 2, None, None, None)],
        None,
    ),
}


@pytest.fixture
def log():
    return []


@pytest.fixture
def conn(log):
    return SnowflakeConnector(lambda: FakeConnection(RESPONSES, log), batch_size=2)


def test_connection(conn):
    assert conn.test_connection().message == "Connected as MANIDEEP (role ANALYST)"


def test_list_containers(conn):
    containers = conn.list_containers()
    assert [c.name for c in containers] == ["SALES_DB", "SNOWFLAKE_SAMPLE_DATA"]
    assert containers[1].description is None  # empty comment -> None


def test_list_schemas_quotes_database_name(conn, log):
    assert [s.name for s in conn.list_schemas("SALES_DB")] == ["PUBLIC", "RAW"]
    assert '"SALES_DB".INFORMATION_SCHEMA.SCHEMATA' in log[-1][0]


def test_list_assets_reads_all_batches(conn, log):
    # 6 rows with batch_size=2 -> read in 3 batches, nothing lost
    assets = conn.list_assets("SALES_DB", "PUBLIC")
    assert len(assets) == 6
    assert assets[0].id == "SALES_DB.PUBLIC.T0"
    assert assets[-1].asset_type == AssetType.VIEW
    assert log[-1][1] == ("PUBLIC",)  # schema passed as a bind parameter, not pasted into SQL


def test_get_columns(conn, log):
    cols = conn.get_columns("SALES_DB.PUBLIC.CUSTOMERS")
    assert [(c.name, c.data_type, c.nullable, c.position) for c in cols] == [
        ("ID", "NUMBER(38,0)", False, 0),
        ("NAME", "TEXT", True, 1),
    ]
    assert log[-1][1] == ("PUBLIC", "CUSTOMERS")


def test_quote_ident_blocks_injection():
    assert _quote_ident('evil"; DROP TABLE x; --') == '"evil""; DROP TABLE x; --"'


def test_missing_database_is_not_found(log):
    responses = dict(RESPONSES)
    responses["SCHEMATA"] = ([], [], ProgrammingError("Database 'NOPE' does not exist", errno=2003))
    conn = SnowflakeConnector(lambda: FakeConnection(responses, log))
    with pytest.raises(NotFoundError):
        conn.list_schemas("NOPE")


def test_missing_schema_is_not_found(log):
    """Found on a real account: a typo in the schema used to return [] instead of 404."""
    responses = dict(RESPONSES)
    responses["INFORMATION_SCHEMA.TABLES"] = (["TABLE_NAME", "TABLE_TYPE", "COMMENT"], [], None)
    responses["SCHEMATA"] = (["SCHEMA_NAME"], [], None)  # schema doesn't exist
    conn = SnowflakeConnector(lambda: FakeConnection(responses, log))
    with pytest.raises(NotFoundError):
        conn.list_assets("SNOWFLAKE_SAMPLE_DATA", "TPC-H scaling factor 10")
    assert log[-1][1] == ("TPC-H scaling factor 10",)  # still a bind parameter


def test_empty_schema_returns_empty_list(log):
    responses = dict(RESPONSES)
    responses["INFORMATION_SCHEMA.TABLES"] = (["TABLE_NAME", "TABLE_TYPE", "COMMENT"], [], None)
    responses["SCHEMATA"] = (["SCHEMA_NAME"], [("EMPTY_SCHEMA",)], None)  # exists, just empty
    conn = SnowflakeConnector(lambda: FakeConnection(responses, log))
    assert conn.list_assets("SALES_DB", "EMPTY_SCHEMA") == []


def test_other_errors_are_connector_errors(log):
    responses = dict(RESPONSES)
    responses["SHOW DATABASES"] = ([], [], ProgrammingError("warehouse suspended", errno=606))
    conn = SnowflakeConnector(lambda: FakeConnection(responses, log))
    with pytest.raises(ConnectorError):
        conn.list_containers()


def test_connection_is_always_closed(log):
    connections = []

    def connect():
        c = FakeConnection(RESPONSES, log)
        connections.append(c)
        return c

    SnowflakeConnector(connect).list_containers()
    assert connections[0].closed is True
