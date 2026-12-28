"""
Pydantic models = the SHAPE of data our API returns.

Every connector (Unity Catalog, Snowflake, Azure Storage...) speaks a different language:
  - Unity Catalog says "catalog / schema / table"
  - Snowflake says    "database / schema / table"
  - Azure Storage says "container / folder / file"

We translate all of them into ONE common shape:
  Container -> Schema -> Asset -> Column

That's the whole point of this service: the frontend (and later DQX)
never needs to know which platform the data came from.
"""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AssetType(str, Enum):
    TABLE = "table"
    VIEW = "view"
    FILE = "file"
    FOLDER = "folder"  # e.g. a Delta table or partitioned Parquet stored as a folder
    REPORT = "report"  # a Power BI / Tableau report: no columns, sits at the end of lineage


class ConnectionStatus(BaseModel):
    source: str
    ok: bool
    message: str


class Container(BaseModel):
    """Top level: UC catalog / Snowflake database / storage container."""
    name: str
    source: str
    description: Optional[str] = None


class Schema(BaseModel):
    """Second level: UC schema / Snowflake schema / top-level storage folder."""
    name: str
    container: str
    description: Optional[str] = None


class Asset(BaseModel):
    """Something you can profile / run DQ on: a table, view, file or folder."""
    id: str = Field(
        ...,
        description="Unique id within the source. Tables: 'container.schema.name'. "
                    "Storage: 'container/path/to/file.parquet'.",
    )
    name: str
    asset_type: AssetType
    container: str
    schema_name: str  # 'schema' clashes with a Pydantic name, so we use schema_name
    format: Optional[str] = None       # delta, parquet, csv, iceberg...
    location: Optional[str] = None     # storage path, if known
    description: Optional[str] = None
    size_bytes: Optional[int] = None   # files only
    updated_at: Optional[datetime] = None


class LineageEdge(BaseModel):
    """One 'source feeds target' link, e.g. raw.orders -> curated.orders."""
    source: str
    target: str
    source_type: Optional[str] = None
    target_type: Optional[str] = None
    last_seen: Optional[str] = None


class Column(BaseModel):
    name: str
    data_type: str
    nullable: bool = True
    position: int
    description: Optional[str] = None
