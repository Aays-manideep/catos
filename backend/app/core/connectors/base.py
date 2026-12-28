"""
The CONTRACT every connector must follow.

ABC = "Abstract Base Class". It says: any connector MUST implement these
5 methods. If you create SnowflakeConnector and forget get_columns(),
Python refuses to even create the object. That's how we guarantee every
source behaves the same way.

Adding a new source later (BigQuery, GCS, Postgres...) = write one new
class that implements these 5 methods. Nothing else in the app changes.
"""

from abc import ABC, abstractmethod

from app.core.connectors.models import Asset, Column, ConnectionStatus, Container, LineageEdge, Schema

# How many items to request per page/batch from a source.
# Big enough to keep round trips low, small enough to avoid timeouts and memory spikes.
DEFAULT_PAGE_SIZE = 500


# ---- Errors -----------------------------------------------------------------
# Connectors raise THESE (never raw Snowflake/Azure/Databricks errors). The
# controller turns them into clean HTTP responses, so raw infrastructure
# errors never leak to the browser.

class ConnectorError(Exception):
    """The source failed (bad credentials, network, platform error...)."""


class NotFoundError(ConnectorError):
    """The container / schema / asset doesn't exist (or we can't see it)."""


class NotConfiguredError(ConnectorError):
    """Required settings (.env values) for this source are missing."""


class UnsupportedAssetError(ConnectorError):
    """We can't read a schema from this kind of asset (e.g. an image file)."""


# ---- The contract -----------------------------------------------------------

class BaseConnector(ABC):
    source_name: str = "base"

    @abstractmethod
    def test_connection(self) -> ConnectionStatus:
        """Cheap call that proves credentials + network work."""

    @abstractmethod
    def list_containers(self) -> list[Container]:
        """Catalogs / databases / storage containers."""

    @abstractmethod
    def list_schemas(self, container: str) -> list[Schema]:
        """Schemas inside a container (or top-level folders for storage)."""

    @abstractmethod
    def list_assets(self, container: str, schema: str) -> list[Asset]:
        """Tables / views / files inside a schema."""

    @abstractmethod
    def get_columns(self, asset_id: str) -> list[Column]:
        """Column names + types. METADATA ONLY - never read row data."""

    # Optional (not abstract): only some platforms have tags.
    def get_tags(self, asset_id: str) -> dict[str, str]:
        """Key/value tags on a table, e.g. {'domain': 'Inventory'}. Default: not supported -> none."""
        return {}

    # Optional (not abstract): only some platforms expose lineage.
    def get_lineage(self, container: str, schema: str) -> list[LineageEdge]:
        """Table-to-table lineage touching this schema. Default: not supported -> empty."""
        return []
