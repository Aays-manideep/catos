"""
Snowflake connector (Snowflake Horizon Catalog's SQL metadata views).

Mapping to our common shape:
    Snowflake database -> Container
    Snowflake schema   -> Schema
    table / view       -> Asset     (id = "DATABASE.SCHEMA.TABLE")
    column             -> Column

Library: snowflake-connector-python
Auth:    key-pair (recommended), password (only for a trial account), or SSO (externalbrowser)
         Key-pair key can come from a FILE (local dev) or as TEXT (Azure: Key Vault -> app setting)

Where metadata comes from:
    SHOW DATABASES                              -> databases
    <db>.INFORMATION_SCHEMA.SCHEMATA / TABLES / COLUMNS -> everything else
INFORMATION_SCHEMA is real-time (ACCOUNT_USAGE can lag by up to hours).

Batching: results are read with cursor.fetchmany(batch_size) instead of
fetchall(), so a schema with 20,000 tables never lands in memory in one go
from the driver.

Security: database names can't be passed as SQL parameters, so we QUOTE them
(_quote_ident) to prevent SQL injection. Values (schema/table names in WHERE)
use real bind parameters (%s).
"""

from contextlib import contextmanager
from typing import Any, Callable

from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, Schema
from app.core.connectors.base import (
    DEFAULT_PAGE_SIZE, BaseConnector, ConnectorError, NotConfiguredError, NotFoundError,
)

try:
    from snowflake.connector.errors import Error as SnowflakeError
    from snowflake.connector.errors import ProgrammingError
except ImportError:  # pragma: no cover - only when the driver isn't installed
    class SnowflakeError(Exception):
        def __init__(self, msg: str = "", errno: int | None = None):
            super().__init__(msg)
            self.errno = errno

    class ProgrammingError(SnowflakeError):
        pass

# Snowflake error 2003: "Object does not exist or not authorized"
_ERRNO_NOT_FOUND = 2003
_VIEW_TYPES = {"VIEW", "MATERIALIZED VIEW"}


def _quote_ident(name: str) -> str:
    """Safely quote a Snowflake identifier: my"db -> "my""db" """
    return '"' + name.replace('"', '""') + '"'


def load_private_key_der(key_text: str, password: str | None = None) -> bytes:
    """
    Turn a private key given as TEXT (e.g. from Azure Key Vault / an app setting)
    into the DER bytes the Snowflake driver accepts. Handles 3 common formats:
      - a normal PEM with real line breaks
      - a PEM where line breaks were stored as the two characters \\n
      - just the base64 body, without the BEGIN/END lines
    """
    import textwrap

    from cryptography.hazmat.primitives import serialization

    pem = key_text.replace("\\n", "\n").strip()
    if "-----BEGIN" not in pem:
        body = "".join(pem.split())
        pem = "-----BEGIN PRIVATE KEY-----\n" + "\n".join(textwrap.wrap(body, 64)) + "\n-----END PRIVATE KEY-----"
    key = serialization.load_pem_private_key(pem.encode(), password=password.encode() if password else None)
    return key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )


def _format_type(row: dict) -> str:
    data_type = row.get("data_type") or "UNKNOWN"
    if data_type == "NUMBER" and row.get("numeric_precision") is not None:
        return f"NUMBER({row['numeric_precision']},{row.get('numeric_scale') or 0})"
    return data_type


class SnowflakeConnector(BaseConnector):
    source_name = "snowflake"

    def __init__(self, connect: Callable[[], Any], batch_size: int = DEFAULT_PAGE_SIZE):
        # `connect` is a function that returns a new Snowflake connection.
        # Tests pass a fake one; from_settings() passes the real driver.
        self._connect = connect
        self.batch_size = batch_size

    @classmethod
    def from_settings(cls, settings) -> "SnowflakeConnector":
        params = cls.connection_params(settings)

        def connect():
            import snowflake.connector  # imported here so the app runs without it
            return snowflake.connector.connect(**params)

        return cls(connect, batch_size=settings.page_size)

    @staticmethod
    def connection_params(settings) -> dict[str, Any]:
        """Build the login options from settings. Separate method so tests can check it."""
        missing = [n for n in ("snowflake_account", "snowflake_user") if not getattr(settings, n)]
        if missing:
            raise NotConfiguredError(
                "Snowflake is not configured: set " + ", ".join(m.upper() for m in missing) + " in .env"
            )

        params: dict[str, Any] = {
            "account": settings.snowflake_account,
            "user": settings.snowflake_user,
            "login_timeout": 30,
        }
        if settings.snowflake_role:
            params["role"] = settings.snowflake_role
        if settings.snowflake_warehouse:
            params["warehouse"] = settings.snowflake_warehouse

        if settings.snowflake_private_key:               # key as TEXT (Azure: from Key Vault)
            try:
                params["private_key"] = load_private_key_der(
                    settings.snowflake_private_key, settings.snowflake_private_key_password,
                )
            except (ValueError, TypeError) as exc:  # bad format / wrong or missing password
                raise NotConfiguredError(f"SNOWFLAKE_PRIVATE_KEY could not be read: {exc}") from exc
        elif settings.snowflake_private_key_path:        # key as a FILE (local development)
            params["private_key_file"] = settings.snowflake_private_key_path
            if settings.snowflake_private_key_password:
                params["private_key_file_pwd"] = settings.snowflake_private_key_password
        elif settings.snowflake_authenticator:            # e.g. "externalbrowser" for SSO
            params["authenticator"] = settings.snowflake_authenticator
        elif settings.snowflake_password:                 # trial accounts only
            params["password"] = settings.snowflake_password
        else:
            raise NotConfiguredError(
                "Snowflake auth is not configured: set SNOWFLAKE_PRIVATE_KEY, SNOWFLAKE_PRIVATE_KEY_PATH, "
                "SNOWFLAKE_AUTHENTICATOR or SNOWFLAKE_PASSWORD"
            )
        return params

    # ---- the 5 contract methods ----

    def test_connection(self) -> ConnectionStatus:
        rows = self._query("SELECT CURRENT_USER() AS user_name, CURRENT_ROLE() AS role_name",
                           action="connect to Snowflake")
        row = rows[0]
        return ConnectionStatus(
            source=self.source_name, ok=True,
            message=f"Connected as {row['user_name']} (role {row['role_name']})",
        )

    def list_containers(self) -> list[Container]:
        rows = self._query("SHOW DATABASES", action="list databases")
        return [Container(name=r["name"], source=self.source_name, description=r.get("comment") or None)
                for r in rows]

    def list_schemas(self, container: str) -> list[Schema]:
        sql = (
            f"SELECT schema_name, comment FROM {_quote_ident(container)}.INFORMATION_SCHEMA.SCHEMATA "
            "WHERE schema_name <> 'INFORMATION_SCHEMA' ORDER BY schema_name"
        )
        rows = self._query(sql, action=f"list schemas in '{container}'")
        return [Schema(name=r["schema_name"], container=container, description=r.get("comment"))
                for r in rows]

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        sql = (
            f"SELECT table_name, table_type, comment FROM {_quote_ident(container)}.INFORMATION_SCHEMA.TABLES "
            "WHERE table_schema = %s ORDER BY table_name"
        )
        rows = self._query(sql, (schema,), action=f"list tables in '{container}.{schema}'")
        # No tables could mean "empty schema" OR "schema doesn't exist / typo".
        # Only in that case do we spend one extra query to tell them apart.
        if not rows and not self._schema_exists(container, schema):
            raise NotFoundError(f"Schema '{container}.{schema}' not found (or no access)")
        return [
            Asset(
                id=f"{container}.{schema}.{r['table_name']}",
                name=r["table_name"],
                asset_type=AssetType.VIEW if r.get("table_type") in _VIEW_TYPES else AssetType.TABLE,
                container=container,
                schema_name=schema,
                format="snowflake",
                description=r.get("comment"),
            )
            for r in rows
        ]

    def get_columns(self, asset_id: str) -> list[Column]:
        parts = asset_id.split(".")
        if len(parts) != 3:
            raise NotFoundError(f"Snowflake asset id must be 'DATABASE.SCHEMA.TABLE', got '{asset_id}'")
        database, schema, table = parts
        sql = (
            "SELECT column_name, data_type, is_nullable, ordinal_position, comment, "
            "numeric_precision, numeric_scale "
            f"FROM {_quote_ident(database)}.INFORMATION_SCHEMA.COLUMNS "
            "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position"
        )
        rows = self._query(sql, (schema, table), action=f"read columns of '{asset_id}'")
        if not rows:
            raise NotFoundError(f"Table '{asset_id}' not found (or no access)")
        return [
            Column(
                name=r["column_name"],
                data_type=_format_type(r),
                nullable=r.get("is_nullable") == "YES",
                position=int(r["ordinal_position"]) - 1,  # Snowflake counts from 1, we count from 0
                description=r.get("comment"),
            )
            for r in rows
        ]

    # ---- helpers ----

    def _schema_exists(self, database: str, schema: str) -> bool:
        sql = (
            f"SELECT schema_name FROM {_quote_ident(database)}.INFORMATION_SCHEMA.SCHEMATA "
            "WHERE schema_name = %s"
        )
        return bool(self._query(sql, (schema,), action=f"check schema '{database}.{schema}'"))

    def _query(self, sql: str, params: tuple | None = None, *, action: str) -> list[dict]:
        """Run a query and return rows as dicts with lowercase keys, read in batches."""
        with self._errors(action):
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
                columns = [d[0].lower() for d in cur.description]
                rows: list[dict] = []
                while True:
                    batch = cur.fetchmany(self.batch_size)
                    if not batch:
                        break
                    rows.extend(dict(zip(columns, r)) for r in batch)
                return rows
            finally:
                conn.close()

    @contextmanager
    def _errors(self, action: str):
        try:
            yield
        except ProgrammingError as exc:
            if getattr(exc, "errno", None) == _ERRNO_NOT_FOUND:
                raise NotFoundError(f"Could not {action}: does not exist or not authorized") from exc
            raise ConnectorError(f"Could not {action}: {exc}") from exc
        except SnowflakeError as exc:
            raise ConnectorError(f"Could not {action}: {exc}") from exc
