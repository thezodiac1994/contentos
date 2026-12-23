"""Object storage protocol behind a single interface for local disk and Cloudflare R2 / S3."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class StoredObjectMeta:
    key: str
    size_bytes: int
    content_type: str


@runtime_checkable
class ObjectStore(Protocol):
    def put_bytes(
        self, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> str: ...

    def put_file(
        self, key: str, path: Path, *, content_type: str = "application/octet-stream"
    ) -> str: ...

    def get_bytes(self, key: str) -> bytes: ...

    def get_file(self, key: str, path: Path) -> None: ...

    def local_path(self, key: str, cache: Path) -> Path:
        """A readable file for `key`, downloaded under `cache` if the store is remote."""
        ...

    def stat(self, key: str) -> StoredObjectMeta: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def signed_get_url(self, key: str, *, ttl_seconds: int = 300) -> str: ...
