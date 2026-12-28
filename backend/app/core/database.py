"""
The SQL database that stores what the scanner finds.

Two backends, same tables, chosen in .env with DATABASE_BACKEND:
  sqlite     a local file (default) - zero setup, used on your laptop and in tests
  azure_sql  Azure SQL Database (serverless, free offer) - signs in with Microsoft Entra
             (your `az login` locally, the app's managed identity in Azure). No passwords.

Data model (each module owns its tables; see app/<module>/tables.py)
----------
source_systems    a connected platform (Unity Catalog, Snowflake, ADLS...)
cadence_sources   WHAT to scan (one schema of a source) and HOW OFTEN (cadence)
scan_runs         every scan: when, status, counts, review status
table_metadata    tables found by a scan          (status: pending -> current)
column_metadata   columns of those tables
lineage_metadata  which table feeds which          (status: pending -> current)
data_products     a named group of 1-2 schemas
data_product_schemas  which schemas belong to which product

"Keep first, verify, then overwrite"
------------------------------------
A scan writes its results with status='pending'. Nothing the users rely on
changes yet. When an admin verifies the scan, the old 'current' rows for that
schema are deleted and the pending rows become 'current'. Rejecting a scan
deletes its pending rows.

Why a small adapter instead of an ORM
-------------------------------------
SQLite (sqlite3) and Azure SQL (pyodbc) both use `?` placeholders, so almost all
SQL in the repository is shared. The few real differences live in this file:
  - table definitions   AUTOINCREMENT vs IDENTITY, TEXT vs NVARCHAR
  - "create if missing" CREATE TABLE IF NOT EXISTS vs IF OBJECT_ID(...) IS NULL
  - new row ids         cursor.lastrowid vs OUTPUT INSERTED.id
  - row limits          LIMIT ? vs OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY
"""

import logging
import sqlite3
import struct
import functools
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

log = logging.getLogger("database")


class DuplicateError(Exception):
    """A UNIQUE rule was broken (e.g. two sources with the same name). Same class for every backend."""


# --------------------------------------------------------------------------- tables
# Tokens are filled in per backend, so both get the same columns.
_TYPES = {
    "sqlite": {
        "PK": "INTEGER PRIMARY KEY AUTOINCREMENT",
        "NAME": "TEXT", "CODE": "TEXT", "TS": "TEXT", "FULL": "TEXT", "LONG": "TEXT", "NUM": "REAL", "BIG": "INTEGER",
        # SQLite: deleting a parent removes its children automatically.
        "CASCADE": "ON DELETE CASCADE",
    },
    "azure_sql": {
        "PK": "INT IDENTITY(1,1) PRIMARY KEY",
        # NVARCHAR = Unicode text. Sized columns can be indexed / compared; MAX is for free text.
        "NAME": "NVARCHAR(255)", "CODE": "NVARCHAR(40)", "TS": "NVARCHAR(40)",
        "FULL": "NVARCHAR(1000)", "LONG": "NVARCHAR(MAX)", "NUM": "FLOAT", "BIG": "BIGINT",
        # SQL Server refuses two cascade paths to the same table (error 1785), so the
        # repository deletes children explicitly and only two simple cascades remain.
        "CASCADE": "",
    },
}

# Each module registers its own tables (see app/<module>/tables.py), in dependency order:
# onboarding -> catalog -> admin. Parents are always registered before the tables that point to them.
TABLES: list[tuple[str, str]] = []
INDEXES: list[tuple[str, str, str]] = []


# Columns added to a table after it first shipped. "Create if missing" never changes a table that already
# exists, so on start each of these is added where it's missing (a new database gets it from CREATE TABLE).
# Only nullable columns: existing rows get NULL.
COLUMNS: list[tuple[str, str, str]] = []      # (table, column, definition with the same tokens as TABLES)


def register_columns(columns: list[tuple[str, str, str]]) -> None:
    known = {(t, c) for t, c, _ in COLUMNS}
    COLUMNS.extend(col for col in columns if (col[0], col[1]) not in known)


def register_tables(tables: list[tuple[str, str]], indexes: list[tuple[str, str, str]] = ()) -> None:
    """Called once per module at import time. Re-registering the same table is ignored."""
    known = {name for name, _ in TABLES}
    TABLES.extend(t for t in tables if t[0] not in known)
    known_ix = {ix for ix, _, _ in INDEXES}
    INDEXES.extend(i for i in indexes if i[0] not in known_ix)


def schema_statements(dialect: str) -> list[str]:
    """The CREATE statements for one backend. Safe to run on every start (create only if missing)."""
    types = _TYPES[dialect]
    out = []
    for name, body in TABLES:
        cols = body.format(**types)
        if dialect == "sqlite":
            out.append(f"CREATE TABLE IF NOT EXISTS {name} ({cols}\n)")
        else:
            out.append(f"IF OBJECT_ID(N'dbo.{name}', N'U') IS NULL CREATE TABLE dbo.{name} ({cols}\n)")
    for ix, table, cols in INDEXES:
        if dialect == "sqlite":
            out.append(f"CREATE INDEX IF NOT EXISTS {ix} ON {table} ({cols})")
        else:
            out.append(f"IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'{ix}') "
                       f"CREATE INDEX {ix} ON dbo.{table} ({cols})")
    if dialect != "sqlite":     # SQLite can't say "if missing" here; SqliteDatabase.init checks instead
        for table, column, definition in COLUMNS:
            out.append(f"IF COL_LENGTH(N'dbo.{table}', N'{column}') IS NULL "
                       f"ALTER TABLE dbo.{table} ADD {column} {definition.format(**types)}")
    return out


# -------------------------------------------------------------------------- session
class Session:
    """
    One open connection, used by the repository inside `with db.connect() as c:`.
    Gives every backend the same small API and returns rows as plain dicts.
    """

    def __init__(self, conn, dialect: str, integrity_error: type):
        self.conn = conn
        self.dialect = dialect
        self._integrity_error = integrity_error
        # appended after ORDER BY, takes one `?` parameter (the row count)
        self.limit = "LIMIT ?" if dialect == "sqlite" else "OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY"

    def page(self, limit: int, offset: int) -> tuple[str, list[int]]:
        """Clause to put after ORDER BY for one page of rows, and its parameters (the order differs per backend)."""
        if self.dialect == "sqlite":
            return "LIMIT ? OFFSET ?", [limit, offset]
        return "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY", [offset, limit]

    def execute(self, sql: str, params: Sequence[Any] = ()):
        cur = self.conn.cursor()
        try:
            cur.execute(sql, tuple(params)) if params else cur.execute(sql)
        except self._integrity_error as exc:
            raise DuplicateError(str(exc)) from exc
        return cur

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict]:
        cur = self.execute(sql, params)
        names = [d[0] for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    def row(self, sql: str, params: Sequence[Any] = ()) -> Optional[dict]:
        found = self.rows(sql, params)
        return found[0] if found else None

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        r = self.execute(sql, params).fetchone()
        return r[0] if r else None

    def insert(self, table: str, values: dict) -> int:
        """Insert one row and return its new id."""
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        if self.dialect == "sqlite":
            return self.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", list(values.values())).lastrowid
        cur = self.execute(f"INSERT INTO {table} ({cols}) OUTPUT INSERTED.id VALUES ({marks})", list(values.values()))
        return int(cur.fetchone()[0])

    def insert_many(self, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
        """
        Batched insert: many rows per statement, so 447 columns are ~2 round trips, not 447.
        Azure SQL allows 2100 parameters and 1000 rows per statement; we stay under both.
        """
        rows = [tuple(r) for r in rows]
        if not rows:
            return 0
        per_stmt = max(1, min(1000, 2000 // len(columns)))
        row_marks = "(" + ", ".join("?" for _ in columns) + ")"
        for i in range(0, len(rows), per_stmt):
            chunk = rows[i:i + per_stmt]
            sql = f"INSERT INTO {table} ({', '.join(columns)}) VALUES " + ", ".join(row_marks for _ in chunk)
            self.execute(sql, [v for r in chunk for v in r])
        return len(rows)


# ------------------------------------------------------------------------- backends
class _Nesting:
    """
    Lets one piece of work span several repository calls: inside `with db.connect():`, any further
    `db.connect()` on the same thread gets the same open transaction, and only the outermost commits
    (or rolls everything back). A service uses this to save a change and its audit entry together.
    Other threads still get their own connections.
    """

    def _current(self):
        local = self.__dict__.get("_tx_local")
        if local is None:
            local = self.__dict__.setdefault("_tx_local", threading.local())
        return getattr(local, "session", None)

    def _set_current(self, session) -> None:
        self._current()
        self.__dict__["_tx_local"].session = session

    def in_transaction(self) -> bool:
        return self._current() is not None


def atomic(method):
    """Run a service method in one transaction (its repository's database): all of it is saved, or none."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self.repo.db.connect():
            return method(self, *args, **kwargs)
    return wrapper


class Database(_Nesting):
    """Local SQLite file. `Database(path)` is kept as the name the tests and older code use."""

    dialect = "sqlite"

    def __init__(self, path: str):
        self.path = path

    def describe(self) -> str:
        return f"SQLite file {self.path}"

    def init(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            for stmt in schema_statements(self.dialect):
                c.execute(stmt)
            for table, column, definition in COLUMNS:
                if column not in {r["name"] for r in c.rows(f"PRAGMA table_info({table})")}:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition.format(**_TYPES[self.dialect])}")

    def _open(self):
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")  # lets the UI read while a scan writes
        return conn

    _integrity_error: type = sqlite3.IntegrityError

    @contextmanager
    def connect(self):
        """One connection per unit of work: commit on success, roll back on error.
        Inside another connect() on this thread: the same transaction (see _Nesting)."""
        current = self._current()
        if current is not None:
            yield current
            return
        conn = self._open()
        session = Session(conn, self.dialect, self._integrity_error)
        self._set_current(session)
        try:
            yield session
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._set_current(None)
            conn.close()


SqliteDatabase = Database

# Azure SQL errors that mean "try again in a moment" - e.g. a paused serverless
# database waking up (40613), or a brief failover.
_TRANSIENT = ("40613", "40197", "40501", "49918", "49919", "49920", "HYT00", "08S01", "08001")
_SQL_TOKEN_ATTR = 1256  # SQL_COPT_SS_ACCESS_TOKEN: hand an Entra token to the ODBC driver


class AzureSqlDatabase(Database):
    """Azure SQL Database with Microsoft Entra sign-in (no passwords)."""

    dialect = "azure_sql"

    def __init__(self, server: str, database: str, driver: str = "ODBC Driver 18 for SQL Server",
                 credential=None, retries: int = 4, pool_size: int = 4, idle_close_seconds: float = 300,
                 ping_after_seconds: float = 30, clock=time.monotonic):
        self.server = server if "." in server else f"{server}.database.windows.net"
        self.database = database
        self.driver = driver
        self._credential = credential
        self.retries = retries
        # Speed: opening an Azure SQL connection (TLS + Microsoft sign-in) takes about a second,
        # so open connections are kept and reused...
        self.pool_size = pool_size
        # ...but closed after 5 idle minutes, because a serverless database only pauses
        # (and stops costing) when no connections are open.
        self.idle_close_seconds = idle_close_seconds
        # A connection unused for 30s gets a cheap "SELECT 1" first; if the database dropped it
        # (e.g. it paused), a fresh one is opened instead of failing the request.
        self.ping_after_seconds = ping_after_seconds
        self._clock = clock
        self._pool: list[tuple[Any, float]] = []   # (connection, last used)
        self._pool_lock = threading.Lock()
        self._token: Optional[tuple[bytes, float]] = None  # (token struct, expires at, epoch seconds)
        self._reaper: Optional[threading.Thread] = None

    def describe(self) -> str:
        return f"Azure SQL {self.server}/{self.database}"

    def init(self) -> None:
        with self.connect() as c:
            for stmt in schema_statements(self.dialect):
                c.execute(stmt)

    @property
    def _integrity_error(self) -> type:
        import pyodbc
        return pyodbc.IntegrityError

    def _token_struct(self) -> bytes:
        if self._credential is None:
            from azure.identity import DefaultAzureCredential
            # Locally this uses your `az login`; in App Service it uses the managed identity.
            self._credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        # Tokens last about an hour. Getting one runs `az` in the background (1-2 s on Windows),
        # so reuse it until 5 minutes before it expires.
        if self._token is None or time.time() > self._token[1] - 300:
            access = self._credential.get_token("https://database.windows.net/.default")
            raw = access.token.encode("utf-16-le")
            self._token = (struct.pack(f"<I{len(raw)}s", len(raw), raw), float(access.expires_on))
        return self._token[0]

    def _open(self):
        import pyodbc
        conn_str = (f"Driver={{{self.driver}}};Server=tcp:{self.server},1433;Database={self.database};"
                    "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=60;")
        for attempt in range(1, self.retries + 1):
            try:
                return pyodbc.connect(conn_str, attrs_before={_SQL_TOKEN_ATTR: self._token_struct()})
            except pyodbc.Error as exc:
                if attempt == self.retries or not any(code in str(exc) for code in _TRANSIENT):
                    raise
                wait = 5 * 2 ** (attempt - 1)  # 5s, 10s, 20s: a paused database needs ~30-60s to wake
                log.warning("Azure SQL not ready (attempt %s/%s), retrying in %ss: %s", attempt, self.retries, wait, exc)
                time.sleep(wait)
        raise RuntimeError("unreachable")

    # ------------------------------------------------------- connection reuse
    @contextmanager
    def connect(self):
        """Same contract as SQLite: one unit of work, commit on success, roll back on error."""
        current = self._current()
        if current is not None:
            yield current
            return
        conn = self._checkout()
        session = Session(conn, self.dialect, self._integrity_error)
        self._set_current(session)
        try:
            yield session
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:          # the connection itself is broken: don't reuse it
                self._close(conn)
                conn = None
            raise
        finally:
            self._set_current(None)
            if conn is not None:
                self._checkin(conn)

    def _checkout(self):
        with self._pool_lock:
            item = self._pool.pop() if self._pool else None
        if item is None:
            return self._open()
        conn, last_used = item
        if self._clock() - last_used > self.ping_after_seconds:
            try:
                conn.cursor().execute("SELECT 1").fetchone()
            except Exception:
                self._close(conn)
                return self._open()
        return conn

    def _checkin(self, conn) -> None:
        with self._pool_lock:
            if len(self._pool) < self.pool_size:
                self._pool.append((conn, self._clock()))
                conn = None
            if self._reaper is None:
                self._reaper = threading.Thread(target=self._reap_forever, name="azure-sql-idle", daemon=True)
                self._reaper.start()
        if conn is not None:
            self._close(conn)

    def close_idle(self) -> int:
        """Close connections idle longer than idle_close_seconds. Returns how many were closed."""
        now = self._clock()
        with self._pool_lock:
            idle = [c for c, t in self._pool if now - t > self.idle_close_seconds]
            self._pool = [(c, t) for c, t in self._pool if now - t <= self.idle_close_seconds]
        for conn in idle:
            self._close(conn)
        return len(idle)

    def _reap_forever(self) -> None:
        while True:
            time.sleep(60)
            self.close_idle()

    @staticmethod
    def _close(conn) -> None:
        try:
            conn.close()
        except Exception:
            pass


def make_database(settings) -> Database:
    """Pick the backend from settings (.env)."""
    backend = (settings.database_backend or "sqlite").lower()
    if backend == "sqlite":
        return Database(settings.database_path)
    if backend == "azure_sql":
        if not settings.azure_sql_server or not settings.azure_sql_database:
            raise ValueError("DATABASE_BACKEND=azure_sql needs AZURE_SQL_SERVER and AZURE_SQL_DATABASE in .env")
        return AzureSqlDatabase(settings.azure_sql_server, settings.azure_sql_database, settings.azure_sql_driver)
    raise ValueError(f"Unknown DATABASE_BACKEND '{backend}'. Use sqlite or azure_sql.")
