"""
Azure Storage (ADLS Gen2 / Blob v2) connector tests with a FAKE BlobServiceClient
backed by an in-memory dict of {"container": {"path": bytes}}.
"""

import io
import json
from types import SimpleNamespace as NS

import pytest

from app.core.connectors.models import AssetType, Column
from app.core.connectors.azure_storage import (
    ROOT_SCHEMA, AzureStorageConnector, BlobRangeReader, ResourceNotFoundError, parse_delta_schema,
)
from app.core.connectors.base import NotFoundError, UnsupportedAssetError

DELTA_SCHEMA = json.dumps({"type": "struct", "fields": [
    {"name": "order_id", "type": "long", "nullable": False, "metadata": {"comment": "PK"}},
    {"name": "items", "type": {"type": "array", "elementType": "string"}, "nullable": True, "metadata": {}},
]})

STORAGE = {
    "lake": {
        "readme.txt": b"hello",
        "raw/customers.csv": b"\xef\xbb\xbfcustomer_id,email,country\n1,a@b.com,IN\n",
        "raw/orders.parquet": b"PAR1....fake parquet bytes....PAR1",
        "raw/_SUCCESS": b"",
        "curated/orders_delta/_delta_log/00000000000000000000.json":
            (json.dumps({"protocol": {}}) + "\n" + json.dumps({"metaData": {"schemaString": DELTA_SCHEMA}})).encode(),
        "curated/orders_delta/part-0001.parquet": b"PAR1..PAR1",
        "curated/events/date=2026-12-01/part-0.parquet": b"PAR1..PAR1",
    },
}


class FakeDownload:
    def __init__(self, data):
        self._data = data

    def readall(self):
        return self._data


class FakeBlobClient:
    def __init__(self, data: bytes):
        self.data = data
        self.downloaded = 0

    def get_blob_properties(self):
        return NS(size=len(self.data))

    def download_blob(self, offset=0, length=None):
        end = len(self.data) if length is None else offset + length
        chunk = self.data[offset:end]
        self.downloaded += len(chunk)
        return FakeDownload(chunk)


class FakeContainerClient:
    def __init__(self, name, blobs):
        self.name = name
        self.blobs = blobs

    def _check(self):
        if self.blobs is None:
            raise ResourceNotFoundError("ContainerNotFound")

    def list_blobs(self, name_starts_with="", results_per_page=None):
        self._check()
        return iter(NS(name=n, size=len(d), last_modified=None)
                    for n, d in sorted(self.blobs.items()) if n.startswith(name_starts_with))

    def walk_blobs(self, name_starts_with="", delimiter="/", results_per_page=None):
        """Like Azure: return blobs at this level + 'folders' (names ending in '/')."""
        self._check()
        seen, out = set(), []
        for name, data in sorted(self.blobs.items()):
            if not name.startswith(name_starts_with):
                continue
            rest = name[len(name_starts_with):]
            if delimiter in rest:
                folder = name_starts_with + rest.split(delimiter, 1)[0] + delimiter
                if folder not in seen:
                    seen.add(folder)
                    out.append(NS(name=folder))
            else:
                out.append(NS(name=name, size=len(data), last_modified=None))
        return iter(out)

    def get_blob_client(self, blob):
        return FakeBlobClient(self.blobs[blob])


class FakeServiceClient:
    def list_containers(self, results_per_page=None):
        return iter(NS(name=n) for n in STORAGE)

    def get_container_client(self, container):
        return FakeContainerClient(container, STORAGE.get(container))

    def get_blob_client(self, container, blob):
        return FakeBlobClient(STORAGE[container][blob])


def fake_parquet_reader(blob_client, size):
    """Stands in for pyarrow so tests don't need it."""
    return [Column(name="from_parquet", data_type="int64", nullable=True, position=0)]


@pytest.fixture
def conn():
    return AzureStorageConnector(FakeServiceClient(), parquet_reader=fake_parquet_reader)


def test_connection(conn):
    assert conn.test_connection().ok


def test_list_containers(conn):
    assert [c.name for c in conn.list_containers()] == ["lake"]


def test_list_schemas_are_top_level_folders_plus_root(conn):
    assert [s.name for s in conn.list_schemas("lake")] == ["curated", "raw", ROOT_SCHEMA]


def test_list_assets_files_and_hidden(conn):
    assets = {a.name: a for a in conn.list_assets("lake", "raw")}
    assert set(assets) == {"customers.csv", "orders.parquet"}  # _SUCCESS skipped
    assert assets["orders.parquet"].format == "parquet"
    assert assets["orders.parquet"].asset_type == AssetType.FILE
    assert assets["orders.parquet"].id == "lake/raw/orders.parquet"


def test_list_assets_detects_delta_folders(conn):
    assets = {a.name: a for a in conn.list_assets("lake", "curated")}
    assert assets["orders_delta"].asset_type == AssetType.FOLDER
    assert assets["orders_delta"].format == "delta"
    assert assets["events"].format is None  # partitioned parquet, not Delta


def test_root_schema_lists_only_root_files(conn):
    assert [a.name for a in conn.list_assets("lake", ROOT_SCHEMA)] == ["readme.txt"]


def test_csv_columns_from_header_only(conn):
    cols = conn.get_columns("lake/raw/customers.csv")
    assert [c.name for c in cols] == ["customer_id", "email", "country"]  # BOM removed
    assert all(c.data_type == "string" for c in cols)


def test_delta_columns_from_log(conn):
    cols = conn.get_columns("lake/curated/orders_delta")
    assert [(c.name, c.data_type, c.nullable) for c in cols] == [
        ("order_id", "long", False), ("items", "array", True)]
    assert cols[0].description == "PK"


def test_parquet_file_and_partitioned_folder(conn):
    assert conn.get_columns("lake/raw/orders.parquet")[0].name == "from_parquet"
    assert conn.get_columns("lake/curated/events")[0].name == "from_parquet"  # falls back to first file


def test_unsupported_and_missing(conn):
    with pytest.raises(UnsupportedAssetError):
        conn.get_columns("lake/raw/data.json")
    with pytest.raises(NotFoundError):
        conn.list_schemas("no-such-container")
    with pytest.raises(NotFoundError):
        conn.get_columns("no-slash")


def test_missing_folder_is_not_found(conn):
    with pytest.raises(NotFoundError):
        conn.list_assets("lake", "nope")


def test_empty_folder_vs_similar_name(conn, monkeypatch):
    monkeypatch.setitem(STORAGE, "other", {
        "rawdata/file.csv": b"a,b\n",
        "empty_dir": b"",  # how ADLS Gen2 stores an empty directory
    })
    assert conn.list_assets("other", "empty_dir") == []  # exists, just empty
    with pytest.raises(NotFoundError):
        conn.list_assets("other", "raw")  # 'raw' must not match 'rawdata/'


def test_range_reader_downloads_only_what_is_read():
    """Proves the Parquet trick: reading the end of a file only downloads the end."""
    blob = FakeBlobClient(bytes(range(256)) * 4096)  # ~1 MB "file"
    reader = BlobRangeReader(blob, size=len(blob.data))
    reader.seek(-8, io.SEEK_END)
    assert reader.read(8) == blob.data[-8:]
    assert blob.downloaded == 8
    assert reader.read(10) == b""  # at end of file


def test_parse_delta_schema_handles_nested_types():
    cols = parse_delta_schema(DELTA_SCHEMA)
    assert cols[1].data_type == "array"
