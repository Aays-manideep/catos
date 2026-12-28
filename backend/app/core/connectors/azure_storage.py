"""
Azure Storage connector: works for BOTH
  - ADLS Gen2 (storage account with "hierarchical namespace" enabled)
  - regular Blob Storage v2 accounts
because both speak the Blob API. One connector covers "Azure Data Lake" and "Azure Storage v2".

Mapping to our common shape:
    storage container        -> Container
    top-level folder         -> Schema      (files at the root go under "_root_")
    file or folder inside it -> Asset       (id = "container/path")
    columns read from the file's own schema -> Column

Library: azure-storage-blob + azure-identity, pyarrow for Parquet
Auth:    connection string (dev), or account name + DefaultAzureCredential
         (your `az login`, a managed identity, or a service principal; needs the
         "Storage Blob Data Reader" role)

THE KEY DIFFERENCE FROM DATABASES: files don't have a catalog of columns.
We work out the columns from the file itself, while reading as little as possible:
  - Parquet: read only the FOOTER (schema lives at the end of the file), via ranged reads
  - Delta:   read the schema from the _delta_log/*.json files
  - CSV:     read only the first 64 KB and take the header row (types unknown -> "string")

Batching: blob listings are paged (results_per_page=page_size).
"""

import csv
import io
import json
from contextlib import contextmanager
from typing import Any, Callable, Optional

from app.core.connectors.models import Asset, AssetType, Column, ConnectionStatus, Container, Schema
from app.core.connectors.base import (
    DEFAULT_PAGE_SIZE, BaseConnector, ConnectorError, NotConfiguredError, NotFoundError,
    UnsupportedAssetError,
)

try:
    from azure.core.exceptions import AzureError, ClientAuthenticationError, ResourceNotFoundError
except ImportError:  # pragma: no cover - only when the SDK isn't installed
    class AzureError(Exception):
        pass

    class ResourceNotFoundError(AzureError):
        pass

    class ClientAuthenticationError(AzureError):
        pass


ROOT_SCHEMA = "_root_"
CSV_SAMPLE_BYTES = 64 * 1024
MAX_DELTA_LOG_FILES = 20

_FORMATS = {".parquet": "parquet", ".csv": "csv", ".json": "json", ".avro": "avro", ".orc": "orc"}


def _file_format(path: str) -> Optional[str]:
    lowered = path.lower()
    for ext, fmt in _FORMATS.items():
        if lowered.endswith(ext):
            return fmt
    return None


def _is_hidden(name: str) -> bool:
    """Skip Spark/Delta housekeeping files like _SUCCESS, _delta_log, .crc"""
    base = name.rstrip("/").rsplit("/", 1)[-1]
    return base.startswith("_") or base.startswith(".")


class BlobRangeReader(io.RawIOBase):
    """
    A read-only, seekable 'file' over a blob that downloads ONLY the byte
    ranges actually read. pyarrow seeks to the end of a Parquet file to read
    the footer, so it downloads a few KB instead of the whole (maybe 5 GB) file.
    """

    def __init__(self, blob_client: Any, size: int):
        self._blob = blob_client
        self._size = size
        self._pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            self._pos = offset
        elif whence == io.SEEK_CUR:
            self._pos += offset
        elif whence == io.SEEK_END:
            self._pos = self._size + offset
        self._pos = max(0, min(self._pos, self._size))
        return self._pos

    def read(self, n: int = -1) -> bytes:
        if self._pos >= self._size:
            return b""
        if n is None or n < 0:
            n = self._size - self._pos
        n = min(n, self._size - self._pos)
        data = self._blob.download_blob(offset=self._pos, length=n).readall()
        self._pos += len(data)
        return data

    def readinto(self, buffer) -> int:
        data = self.read(len(buffer))
        buffer[: len(data)] = data
        return len(data)


def read_parquet_columns(blob_client: Any, size: int) -> list[Column]:
    """Read a Parquet file's schema from its footer only."""
    import pyarrow.parquet as pq  # imported here so the app runs without pyarrow

    schema = pq.read_schema(BlobRangeReader(blob_client, size))
    return [
        Column(name=field.name, data_type=str(field.type), nullable=field.nullable, position=i)
        for i, field in enumerate(schema)
    ]


def parse_delta_schema(schema_string: str) -> list[Column]:
    """Delta stores its schema as a Spark JSON string inside the log's metaData action."""
    fields = json.loads(schema_string).get("fields", [])
    columns = []
    for i, f in enumerate(fields):
        f_type = f.get("type")
        data_type = f_type if isinstance(f_type, str) else f_type.get("type", "complex")
        columns.append(Column(
            name=f["name"], data_type=data_type, nullable=f.get("nullable", True), position=i,
            description=(f.get("metadata") or {}).get("comment"),
        ))
    return columns


class AzureStorageConnector(BaseConnector):
    source_name = "adls"

    def __init__(
        self,
        service_client: Any,
        page_size: int = DEFAULT_PAGE_SIZE,
        parquet_reader: Callable[[Any, int], list[Column]] = read_parquet_columns,
    ):
        # `service_client` is an azure.storage.blob.BlobServiceClient (or a fake in tests).
        self.client = service_client
        self.page_size = page_size
        self._read_parquet = parquet_reader

    @classmethod
    def from_settings(cls, settings) -> "AzureStorageConnector":
        if settings.azure_storage_connection_string:
            from azure.storage.blob import BlobServiceClient
            client = BlobServiceClient.from_connection_string(settings.azure_storage_connection_string)
        elif settings.azure_storage_account:
            from azure.identity import DefaultAzureCredential
            from azure.storage.blob import BlobServiceClient
            client = BlobServiceClient(
                account_url=f"https://{settings.azure_storage_account}.blob.core.windows.net",
                credential=DefaultAzureCredential(),
            )
        else:
            raise NotConfiguredError(
                "Azure Storage is not configured: set AZURE_STORAGE_ACCOUNT (the storage account name) "
                "in .env. It signs in with az login, so no key is needed"
            )
        return cls(client, page_size=settings.page_size)

    # ---- the 5 contract methods ----

    def test_connection(self) -> ConnectionStatus:
        with self._errors("connect to Azure Storage"):
            first = next(iter(self.client.list_containers(results_per_page=1)), None)
        msg = "Connected" + (f" (first container: {first.name})" if first else " (no containers visible)")
        return ConnectionStatus(source=self.source_name, ok=True, message=msg)

    def list_containers(self) -> list[Container]:
        with self._errors("list containers"):
            containers = list(self.client.list_containers(results_per_page=self.page_size))
        return [Container(name=c.name, source=self.source_name) for c in containers]

    def list_schemas(self, container: str) -> list[Schema]:
        items = self._walk(container, prefix="", action=f"list folders in '{container}'")
        folders = [i.name.rstrip("/") for i in items if i.name.endswith("/") and not _is_hidden(i.name)]
        has_root_files = any(not i.name.endswith("/") and not _is_hidden(i.name) for i in items)
        schemas = [Schema(name=f, container=container) for f in folders]
        if has_root_files:
            schemas.append(Schema(name=ROOT_SCHEMA, container=container,
                                  description="Files stored directly in the container root"))
        return schemas

    def list_assets(self, container: str, schema: str) -> list[Asset]:
        prefix = "" if schema == ROOT_SCHEMA else f"{schema.rstrip('/')}/"
        items = self._walk(container, prefix=prefix, action=f"list files in '{container}/{schema}'")
        # Nothing listed could mean "empty folder" OR "folder doesn't exist / typo".
        if not items and schema != ROOT_SCHEMA and not self._folder_exists(container, schema.rstrip("/")):
            raise NotFoundError(f"Folder '{container}/{schema}' not found")
        assets = []
        for item in items:
            if _is_hidden(item.name):
                continue
            if schema == ROOT_SCHEMA and item.name.endswith("/"):
                continue  # at the root, folders are already listed as schemas
            path = item.name.rstrip("/")
            name = path.rsplit("/", 1)[-1]
            if item.name.endswith("/"):  # a "folder": maybe a Delta table or partitioned data
                is_delta = self._is_delta_folder(container, path)
                assets.append(Asset(
                    id=f"{container}/{path}", name=name, asset_type=AssetType.FOLDER,
                    container=container, schema_name=schema,
                    format="delta" if is_delta else None, location=f"{container}/{path}",
                ))
            else:
                assets.append(Asset(
                    id=f"{container}/{path}", name=name, asset_type=AssetType.FILE,
                    container=container, schema_name=schema, format=_file_format(path),
                    location=f"{container}/{path}",
                    size_bytes=getattr(item, "size", None), updated_at=getattr(item, "last_modified", None),
                ))
        return assets

    def get_columns(self, asset_id: str) -> list[Column]:
        if "/" not in asset_id:
            raise NotFoundError(f"Storage asset id must be 'container/path', got '{asset_id}'")
        container, path = asset_id.split("/", 1)
        path = path.rstrip("/")
        fmt = _file_format(path)

        if fmt == "parquet":
            return self._parquet_columns(container, path)
        if fmt == "csv":
            return self._csv_columns(container, path)
        if fmt is not None:
            raise UnsupportedAssetError(f"Reading columns from {fmt} files is not supported yet")

        # No file extension -> treat it as a folder (Delta table or partitioned Parquet)
        if self._is_delta_folder(container, path):
            columns = self._delta_columns(container, path)
            if columns:
                return columns
        first_parquet = self._first_parquet_in(container, path)
        if first_parquet:
            return self._parquet_columns(container, first_parquet)
        raise UnsupportedAssetError(f"Could not find a readable schema in '{asset_id}'")

    # ---- schema readers ----

    def _parquet_columns(self, container: str, path: str) -> list[Column]:
        blob = self.client.get_blob_client(container=container, blob=path)
        with self._errors(f"read Parquet schema of '{container}/{path}'"):
            size = blob.get_blob_properties().size
            return self._read_parquet(blob, size)

    def _csv_columns(self, container: str, path: str) -> list[Column]:
        blob = self.client.get_blob_client(container=container, blob=path)
        with self._errors(f"read CSV header of '{container}/{path}'"):
            raw = blob.download_blob(offset=0, length=CSV_SAMPLE_BYTES).readall()
        text = raw.decode("utf-8-sig", errors="replace")
        header = next(csv.reader(io.StringIO(text)), [])
        if not header:
            raise UnsupportedAssetError(f"CSV '{container}/{path}' has no header row")
        return [Column(name=h.strip(), data_type="string", nullable=True, position=i)
                for i, h in enumerate(header)]

    def _delta_columns(self, container: str, folder: str) -> list[Column]:
        """Walk the newest _delta_log JSON files until we find the schema (metaData action)."""
        container_client = self.client.get_container_client(container)
        with self._errors(f"read Delta log of '{container}/{folder}'"):
            log_files = sorted(
                (b.name for b in container_client.list_blobs(
                    name_starts_with=f"{folder}/_delta_log/", results_per_page=self.page_size)
                 if b.name.endswith(".json")),
                reverse=True,
            )[:MAX_DELTA_LOG_FILES]
            for log_file in log_files:
                content = container_client.get_blob_client(log_file).download_blob().readall()
                for line in content.decode("utf-8").splitlines():
                    if '"metaData"' in line:
                        meta = json.loads(line)["metaData"]
                        return parse_delta_schema(meta["schemaString"])
        return []  # schema only in a checkpoint file -> caller falls back to a Parquet file

    # ---- helpers ----

    def _walk(self, container: str, prefix: str, action: str) -> list:
        """List one 'level' of a container: blobs + virtual folders (names ending with '/')."""
        with self._errors(action):
            container_client = self.client.get_container_client(container)
            return list(container_client.walk_blobs(
                name_starts_with=prefix, delimiter="/", results_per_page=self.page_size,
            ))

    def _folder_exists(self, container: str, folder: str) -> bool:
        """
        A folder exists if a blob IS the folder (ADLS Gen2 stores empty directories
        as a marker blob with the folder's name) or a blob lives inside it.
        We check names exactly, so 'raw' doesn't match 'raw_backup/...'.
        """
        container_client = self.client.get_container_client(container)
        with self._errors(f"check folder '{container}/{folder}'"):
            for blob in container_client.list_blobs(name_starts_with=folder, results_per_page=self.page_size):
                if blob.name == folder or blob.name.startswith(folder + "/"):
                    return True
        return False

    def _is_delta_folder(self, container: str, folder: str) -> bool:
        container_client = self.client.get_container_client(container)
        with self._errors(f"check Delta log in '{container}/{folder}'"):
            hits = container_client.list_blobs(name_starts_with=f"{folder}/_delta_log/", results_per_page=1)
            return next(iter(hits), None) is not None

    def _first_parquet_in(self, container: str, folder: str) -> Optional[str]:
        container_client = self.client.get_container_client(container)
        with self._errors(f"search Parquet files in '{container}/{folder}'"):
            for blob in container_client.list_blobs(name_starts_with=f"{folder}/", results_per_page=self.page_size):
                if blob.name.lower().endswith(".parquet") and "/_delta_log/" not in blob.name:
                    return blob.name
        return None

    @contextmanager
    def _errors(self, action: str):
        try:
            yield
        except ResourceNotFoundError as exc:
            raise NotFoundError(f"Could not {action}: not found") from exc
        except ClientAuthenticationError as exc:
            raise ConnectorError(f"Could not {action}: authentication failed") from exc
        except AzureError as exc:
            raise ConnectorError(f"Could not {action}: {exc}") from exc
