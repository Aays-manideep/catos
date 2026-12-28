"""
PostgreSQL connector tests with a FAKE connection (no driver, no server).
"""

from types import SimpleNamespace as NS

import pytest

from app.core.connectors.base import ConnectorError, NotConfiguredError, NotFoundError
from app.core.connectors.models import AssetType
from app.core.connectors.postgres import PostgresConnector


class FakeCursor:
    def __init__(self, responses, log, database):
        self._responses, self._log, self._db = responses, log, database
        self._rows, self.description = [], []

    def execute(self, sql, params=None):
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

    return PostgresConnector(lambda db: Conn(db), **kw), log


def settings(**kw):
    base = dict(postgres_host="pg.example.com", postgres_user="me@aays.com", postgres_port=5432,
                postgres_databases="", postgres_auth="entra", postgres_password=None, page_size=100)
    return NS(**{**base, **kw})


def test_databases_skip_azure_internal_ones():
    conn, _ = make({"FROM pg_database": (["datname", "description"],
                                         [["azure_maintenance", None], ["postgres", None], ["sales", "Sales app"]])})
    assert [(c.name, c.description) for c in conn.list_containers()] == [("postgres", None), ("sales", "Sales app")]


def test_schemas_hide_system_ones_and_use_a_parameter():
    conn, log = make({"FROM pg_namespace": (["nspname", "description"],
                                            [["information_schema", None], ["public", "standard public schema"], ["sales", None]])})
    assert [s.name for s in conn.list_schemas("sales")] == ["public", "sales"]
    assert log[0][0] == "sales" and log[0][2] == ("pg\\_%",)


def test_tables_views_and_partitions():
    conn, log = make({"FROM pg_class c": (["relname", "relkind", "description"],
                                          [["orders", "r", "One row per order"], ["events", "p", None], ["daily", "m", None]])})
    assets = conn.list_assets("sales", "public")
    assert [(a.id, a.asset_type) for a in assets] == [("sales.public.orders", AssetType.TABLE),
                                                     ("sales.public.events", AssetType.TABLE),
                                                     ("sales.public.daily", AssetType.VIEW)]
    assert "NOT c.relispartition" in log[0][1] and log[0][2] == ("public",)


def test_missing_schema_is_not_found():
    conn, _ = make({"FROM pg_class c": (["relname", "relkind", "description"], []), "SELECT 1 AS ok": (["ok"], [])})
    with pytest.raises(NotFoundError):
        conn.list_assets("sales", "nope")


def test_columns_quote_names_for_to_regclass():
    conn, log = make({"FROM pg_attribute": (["attname", "data_type", "nullable", "attnum", "description"],
                                            [["id", "bigint", False, 1, None], ["note", "character varying(200)", True, 2, "Free text"]])})
    cols = conn.get_columns('sales.public.Order "Lines"')
    assert [(c.name, c.data_type, c.nullable, c.position) for c in cols] == [
        ("id", "bigint", False, 0), ("note", "character varying(200)", True, 1)]
    assert log[0][2] == ('"public"."Order ""Lines"""',)


def test_lineage_from_views_and_foreign_keys():
    cols = ["src_schema", "src_name", "src_kind", "tgt_schema", "tgt_name", "tgt_kind"]
    conn, _ = make({"pg_rewrite": (cols, [["public", "orders", "r", "public", "daily", "m"]]),
                    "pg_constraint": (cols, [["public", "customers", "r", "public", "orders", "r"]])})
    assert [(e.source, e.target, e.source_type, e.target_type) for e in conn.get_lineage("sales", "public")] == [
        ("sales.public.orders", "sales.public.daily", "TABLE", "VIEW"),
        ("sales.public.customers", "sales.public.orders", "TABLE", "TABLE")]


def test_sign_in_failure_explains_the_fix():
    conn, _ = make({"current_user": (["who", "db"], Exception('FATAL: password authentication failed for user "me"'))})
    with pytest.raises(ConnectorError, match="pgaadauth_create_principal"):
        conn.test_connection()


def test_settings():
    conn = PostgresConnector.from_settings(settings(postgres_databases="sales, hr"), credential=object())
    assert conn.databases == ["sales", "hr"] and conn.default_database == "sales" and conn.host == "pg.example.com"
    with pytest.raises(NotConfiguredError, match="POSTGRES_HOST"):
        PostgresConnector.from_settings(settings(postgres_host=None))
    with pytest.raises(NotConfiguredError, match="postgres-password"):
        PostgresConnector.from_settings(settings(postgres_auth="password"))
    assert PostgresConnector.from_settings(settings(postgres_auth="password", postgres_password="x"))
    with pytest.raises(NotConfiguredError, match="entra or password"):
        PostgresConnector.from_settings(settings(postgres_auth="kerberos"))
