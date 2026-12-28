"""
The registry = a phone book: source name -> how to build that connector.

The API receives /sources/{source}/... and asks the registry:
"give me the connector for 'unity'". The API never imports Snowflake,
Azure or Databricks code directly.

Connectors are built once and reused (cached), because creating SDK
clients on every request is wasteful. If a source isn't configured, the
error is NOT cached, so fixing .env + restarting works.
"""

from typing import Callable

from app.core.connectors.base import BaseConnector
from app.core.connectors.fake import FakeConnector


class UnknownSourceError(Exception):
    pass


# Each factory imports its connector + settings lazily, so a missing SDK
# for one source never breaks the others.

def _unity() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.unity import UnityCatalogConnector
    return UnityCatalogConnector.from_settings(settings)


def _snowflake() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.snowflake import SnowflakeConnector
    return SnowflakeConnector.from_settings(settings)


def _adls() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.azure_storage import AzureStorageConnector
    return AzureStorageConnector.from_settings(settings)


def _sqlserver() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.sqlserver import SqlServerConnector
    return SqlServerConnector.from_settings(settings)


def _postgres() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.postgres import PostgresConnector
    return PostgresConnector.from_settings(settings)


def _powerbi() -> BaseConnector:
    from app.core.config import settings
    from app.core.connectors.powerbi import PowerBIConnector
    return PowerBIConnector.from_settings(settings)


_FACTORIES: dict[str, Callable[[], BaseConnector]] = {
    "fake": FakeConnector,
    "unity": _unity,
    "snowflake": _snowflake,
    "adls": _adls,
    "sqlserver": _sqlserver,
    "postgres": _postgres,
    "powerbi": _powerbi,
}

_cache: dict[str, BaseConnector] = {}


def _fake_enabled() -> bool:
    """The sample-data source is for local dev/tests; ENABLE_FAKE_SOURCE=false hides it in Azure."""
    try:
        from app.core.config import settings
    except ImportError:  # settings library missing (e.g. a bare test environment) -> keep default
        return True
    return settings.enable_fake_source


def available_sources() -> list[str]:
    return sorted(s for s in _FACTORIES if s != "fake" or _fake_enabled())


def get_connector(source: str) -> BaseConnector:
    key = source.lower()
    if key == "fake" and not _fake_enabled():
        raise UnknownSourceError(f"Unknown source '{source}'. Available: {', '.join(available_sources())}")
    if key in _cache:
        return _cache[key]
    factory = _FACTORIES.get(key)
    if factory is None:
        raise UnknownSourceError(
            f"Unknown source '{source}'. Available: {', '.join(available_sources())}"
        )
    connector = factory()  # may raise NotConfiguredError -> not cached
    _cache[key] = connector
    return connector
