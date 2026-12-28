"""
Tests for the database adapter (SQLite + Azure SQL) and the sleeping scheduler.

Azure SQL itself can't run in a unit test, so its parts are checked with small
fakes: the generated SQL, how new ids are read, and the retry while a paused
database wakes up. The real connection is tested by hand (see README).
"""

import ast
import re
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test.helpers import Repos
from app.core.database import (AzureSqlDatabase, Database, DuplicateError, Session, make_database,
                                 schema_statements)
from app.core.connectors.fake import FakeConnector
from app.onboarding.scanner import Scanner
from app.onboarding.scheduler import CadenceScheduler

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def repo(tmp_path):
    db = Database(str(tmp_path / "c.db"))
    db.init()
    return Repos(db)


def _schedule(repo, cadence="daily", next_run_at=None, schema="sales"):
    src = repo.list_sources()[0] if repo.list_sources() else repo.create_source("Demo", "fake")
    return repo.create_cadence(src["id"], "retail_catalog", schema, cadence, next_run_at)


# ------------------------------------------------------------ table definitions
def test_azure_sql_schema_uses_sql_server_types():
    sql = "\n".join(schema_statements("azure_sql"))
    assert "INT IDENTITY(1,1) PRIMARY KEY" in sql
    assert "AUTOINCREMENT" not in sql and " TEXT" not in sql      # SQLite-only words
    assert "CREATE TABLE IF NOT EXISTS" not in sql                 # not valid T-SQL
    assert sql.count("IF OBJECT_ID(") == 31                        # one guard per table
    # SQL Server allows only one cascade path per table, so only these remain
    # (columns and tags -> table_metadata, data_product_schemas, data_product_assets and data_product_markets
    #  -> data_products, domain_products -> domains, user_roles and product_assignments -> users):
    assert sql.count("ON DELETE CASCADE") == 8


def test_both_backends_define_the_same_tables_and_columns():
    def columns(dialect):
        out = {}
        for stmt in schema_statements(dialect):
            m = re.search(r"CREATE TABLE (?:IF NOT EXISTS )?(?:dbo\.)?(\w+)", stmt)
            if m:
                out[m.group(1)] = re.findall(r"^\s+(\w+)\s+[A-Z]", stmt, re.M)
        return out
    assert columns("sqlite") == columns("azure_sql")
    assert len(columns("sqlite")) == 31


def test_repository_sql_has_no_sqlite_only_limit():
    """LIMIT doesn't exist in Azure SQL; the repository must use `c.limit` instead."""
    root = Path(__file__).resolve().parent.parent / "app"
    for path in root.glob("*/repository.py"):
        code = path.read_text()
        code = code.replace(ast.get_docstring(ast.parse(code), clean=False) or "", "")   # skip the explanation at the top
        sql_lines = [l for l in code.splitlines() if '"' in l and not l.strip().startswith("#")]
        assert not [l for l in sql_lines if re.search(r"\bLIMIT\b", l)], path


# ------------------------------------------------------------- session behaviour
class _FakeCursor:
    def __init__(self, log):
        self.log, self.description = log, [("id",)]

    def execute(self, sql, params=None):
        self.log.append((sql, params))

    def fetchone(self):
        return (42,)


class _FakeConn:
    def __init__(self):
        self.log = []

    def cursor(self):
        return _FakeCursor(self.log)


def test_azure_insert_reads_new_id_with_output_inserted():
    conn = _FakeConn()
    new_id = Session(conn, "azure_sql", KeyError).insert("source_systems", {"name": "Demo", "source_type": "fake"})
    sql, params = conn.log[0]
    assert new_id == 42
    assert sql == "INSERT INTO source_systems (name, source_type) OUTPUT INSERTED.id VALUES (?, ?)"
    assert params == ("Demo", "fake")


def test_limit_clause_per_backend():
    assert Session(None, "sqlite", KeyError).limit == "LIMIT ?"
    assert Session(None, "azure_sql", KeyError).limit == "OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY"


def test_duplicate_name_raises_the_same_error_on_every_backend(repo):
    repo.create_source("Demo", "fake")
    with pytest.raises(DuplicateError):
        repo.create_source("Demo", "fake")


def test_insert_many_batches_large_scans(repo):
    """2,500 columns must save correctly across several batched statements."""
    cadence = _schedule(repo)
    run = repo.create_run(cadence["id"], "manual")
    cols = [{"name": f"c{i}", "data_type": "string", "nullable": True, "position": i} for i in range(2500)]
    repo.save_scan_results(cadence, run["id"], [{"table_name": "wide", "full_name": "x.y.wide", "columns": cols}], [])
    snap = repo.snapshot(run_id=run["id"])
    assert len(snap["x.y.wide"]["columns"]) == 2500


def test_deletes_work_without_database_cascades(tmp_path):
    """Azure SQL has no cascade on most links, so the repository deletes children itself."""
    class NoCascade(Database):
        def _open(self):
            conn = super()._open()
            conn.execute("PRAGMA foreign_keys = OFF")  # behave like a database with no cascades
            return conn

    db = NoCascade(str(tmp_path / "nc.db")); db.init()
    repo = Repos(db)
    src = repo.create_source("Demo", "fake")
    cad = repo.create_cadence(src["id"], "retail_catalog", "sales", "manual", None)
    Scanner(repo, lambda _: FakeConnector()).scan(cad["id"])
    repo.create_product("P", None, None, [cad["id"]])

    assert repo.delete_source(src["id"])
    with db.connect() as c:
        for table in ("cadence_sources", "scan_runs", "table_metadata", "column_metadata",
                      "lineage_metadata", "data_product_schemas"):
            assert c.scalar(f"SELECT COUNT(*) FROM {table}") == 0, table


# --------------------------------------------------------------- choosing backend
def _settings(**kw):
    base = dict(database_backend="sqlite", database_path="x.db", azure_sql_server=None,
                azure_sql_database=None, azure_sql_driver="ODBC Driver 18 for SQL Server")
    return types.SimpleNamespace(**{**base, **kw})


def test_make_database_defaults_to_sqlite():
    db = make_database(_settings())
    assert db.dialect == "sqlite" and db.path == "x.db"


def test_make_database_azure_sql_needs_server_and_database():
    with pytest.raises(ValueError, match="AZURE_SQL_SERVER"):
        make_database(_settings(database_backend="azure_sql"))
    db = make_database(_settings(database_backend="azure_sql", azure_sql_server="aays-metadata-sql",
                                 azure_sql_database="metadata-catalog"))
    assert isinstance(db, AzureSqlDatabase)
    assert db.server == "aays-metadata-sql.database.windows.net"  # short name is completed


def test_make_database_rejects_unknown_backend():
    with pytest.raises(ValueError, match="Unknown DATABASE_BACKEND"):
        make_database(_settings(database_backend="oracle"))


# ------------------------------------------------- Azure SQL sign-in and wake-up
class _Token:
    token = "abc"
    expires_on = 4102444800  # year 2100: never expires in tests


class _Credential:
    calls = 0

    def get_token(self, scope):
        assert scope == "https://database.windows.net/.default"
        _Credential.calls += 1
        return _Token()


def _fake_pyodbc(monkeypatch, failures):
    mod = types.ModuleType("pyodbc")

    class Error(Exception):
        pass

    mod.Error, mod.IntegrityError, mod.calls = Error, type("IntegrityError", (Error,), {}), []

    def connect(conn_str, attrs_before):
        mod.calls.append((conn_str, attrs_before))
        if failures:
            raise Error(failures.pop(0))
        return "connection"

    mod.connect = connect
    monkeypatch.setitem(sys.modules, "pyodbc", mod)
    monkeypatch.setattr("app.core.database.time.sleep", lambda s: None)
    return mod


def test_azure_sql_signs_in_with_an_entra_token(monkeypatch):
    mod = _fake_pyodbc(monkeypatch, [])
    db = AzureSqlDatabase("aays-metadata-sql", "metadata-catalog", credential=_Credential())
    assert db._open() == "connection"
    conn_str, attrs = mod.calls[0]
    assert "Server=tcp:aays-metadata-sql.database.windows.net,1433" in conn_str
    assert "Database=metadata-catalog" in conn_str and "Encrypt=yes" in conn_str
    assert "Pwd" not in conn_str and "Password" not in conn_str   # no passwords anywhere
    assert 1256 in attrs                                         # the token is handed to the driver


def test_azure_sql_retries_while_a_paused_database_wakes_up(monkeypatch):
    mod = _fake_pyodbc(monkeypatch, ["[40613] Database is not currently available", "[HYT00] timeout"])
    db = AzureSqlDatabase("s", "d", credential=_Credential())
    assert db._open() == "connection"
    assert len(mod.calls) == 3


def test_azure_sql_does_not_retry_real_errors(monkeypatch):
    mod = _fake_pyodbc(monkeypatch, ["[28000] Login failed for user"])
    db = AzureSqlDatabase("s", "d", credential=_Credential())
    with pytest.raises(mod.Error, match="Login failed"):
        db._open()
    assert len(mod.calls) == 1


# ------------------------------------------------------ scheduler sleeps, not polls
def test_scheduler_sleeps_the_maximum_when_nothing_is_scheduled(repo):
    _schedule(repo, cadence="manual")
    sched = CadenceScheduler(repo, scanner=None, min_wait_seconds=30, max_sleep_seconds=21600)
    assert sched.seconds_until_next(NOW) == 21600


def test_scheduler_sleeps_until_the_next_due_scan(repo):
    _schedule(repo, next_run_at=(NOW + timedelta(hours=2)).isoformat(timespec="seconds"))
    _schedule(repo, next_run_at=(NOW + timedelta(hours=5)).isoformat(timespec="seconds"), schema="customers")
    sched = CadenceScheduler(repo, scanner=None, min_wait_seconds=30, max_sleep_seconds=21600)
    assert sched.seconds_until_next(NOW) == 7200   # the earlier of the two


def test_scheduler_never_spins_on_an_overdue_scan(repo):
    _schedule(repo, next_run_at=(NOW - timedelta(minutes=5)).isoformat(timespec="seconds"))
    sched = CadenceScheduler(repo, scanner=None, min_wait_seconds=30, max_sleep_seconds=21600)
    assert sched.seconds_until_next(NOW) == 30


def test_scheduler_ignores_paused_sources(repo):
    cad = _schedule(repo, next_run_at=(NOW + timedelta(hours=1)).isoformat(timespec="seconds"))
    repo.update_source(cad["source_system_id"], is_active=0)
    assert repo.next_due_at() is None


def test_wake_runs_a_new_schedule_without_waiting(repo):
    scanner = Scanner(repo, lambda _: FakeConnector())
    sched = CadenceScheduler(repo, scanner, min_wait_seconds=3600, max_sleep_seconds=3600)
    sched.start()
    try:
        import time
        time.sleep(0.2)                     # first check finds nothing, then sleeps an hour
        cad = _schedule(repo, next_run_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        sched.wake()                        # what the controller does after a schedule changes
        for _ in range(50):
            if repo.list_runs():
                break
            time.sleep(0.1)
        runs = repo.list_runs()
        assert runs and runs[0]["cadence_source_id"] == cad["id"] and runs[0]["trigger_type"] == "schedule"
    finally:
        sched.stop()


# ------------------------------------------------- speed: reuse, but let it pause
class _FakeCursor2:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        if self.conn.broken:
            raise RuntimeError("08S01 communication link failure")
        self.conn.sql.append(sql)
        return self

    def fetchone(self):
        return (1,)


class _FakeConn2:
    def __init__(self):
        self.sql, self.closed, self.broken, self.commits = [], False, False, 0

    def cursor(self):
        return _FakeCursor2(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        if self.broken:
            raise RuntimeError("connection is broken")

    def close(self):
        self.closed = True


def _pooled_db(monkeypatch, now):
    mod = _fake_pyodbc(monkeypatch, [])
    opened = []

    def connect(conn_str, attrs_before):
        opened.append(_FakeConn2())
        return opened[-1]

    mod.connect = connect
    db = AzureSqlDatabase("s", "d", credential=_Credential(), clock=lambda: now[0])
    monkeypatch.setattr(db, "_reaper", object())  # no background thread in tests
    return db, opened


def test_azure_sql_reuses_connections_and_the_token(monkeypatch):
    now = [0.0]
    _Credential.calls = 0
    db, opened = _pooled_db(monkeypatch, now)
    for _ in range(5):                      # five requests, like one page refresh
        with db.connect() as c:
            c.execute("SELECT 1")
    assert len(opened) == 1                 # one connection, reused
    assert _Credential.calls == 1           # one sign-in token, reused
    assert opened[0].commits == 5


def test_azure_sql_replaces_a_connection_the_database_dropped(monkeypatch):
    now = [0.0]
    db, opened = _pooled_db(monkeypatch, now)
    with db.connect() as c:
        c.execute("SELECT 1")
    opened[0].broken = True                 # e.g. the database paused meanwhile
    now[0] = 120                            # idle long enough to be pinged first
    with db.connect() as c:
        c.execute("SELECT name FROM source_systems")
    assert len(opened) == 2 and opened[0].closed
    assert opened[1].sql == ["SELECT name FROM source_systems"]


def test_azure_sql_closes_idle_connections_so_it_can_pause(monkeypatch):
    now = [0.0]
    db, opened = _pooled_db(monkeypatch, now)
    with db.connect() as c:
        c.execute("SELECT 1")
    now[0] = 200
    assert db.close_idle() == 0             # 200 s idle: kept
    now[0] = 400
    assert db.close_idle() == 1 and opened[0].closed   # over 5 minutes: closed


def test_azure_sql_does_not_reuse_a_broken_connection(monkeypatch):
    now = [0.0]
    db, opened = _pooled_db(monkeypatch, now)
    with pytest.raises(RuntimeError):
        with db.connect() as c:
            opened[0].broken = True
            c.execute("SELECT 1")
    assert opened[0].closed and db._pool == []


def test_azure_sql_adds_missing_columns_safely():
    sql = "\n".join(schema_statements("azure_sql"))
    assert "IF COL_LENGTH(N'dbo.domains', N'parent_id') IS NULL ALTER TABLE dbo.domains ADD parent_id INTEGER REFERENCES domains(id)" in sql

