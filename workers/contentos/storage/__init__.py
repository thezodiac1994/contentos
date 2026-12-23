"""Unified object storage facade selecting local disk or Cloudflare R2 / S3 from env."""

from __future__ import annotations

import os
from pathlib import Path

from contentos.db import ROOT
from contentos.storage.base import ObjectStore, StoredObjectMeta
from contentos.storage.local import LocalObjectStore
from contentos.storage.s3 import S3ObjectStore


def object_store_from_env() -> ObjectStore:
    endpoint = os.environ.get("CONTENTOS_S3_ENDPOINT", "").strip()
    bucket = os.environ.get("CONTENTOS_S3_BUCKET", "").strip()
    if endpoint and bucket:
        access_key = os.environ.get("CONTENTOS_S3_ACCESS_KEY_ID", "").strip()
        secret_key = os.environ.get("CONTENTOS_S3_SECRET_ACCESS_KEY", "").strip()
        if not access_key or not secret_key:
            raise ValueError(
                "CONTENTOS_S3_ACCESS_KEY_ID and CONTENTOS_S3_SECRET_ACCESS_KEY are required when CONTENTOS_S3_ENDPOINT is set"
            )
        return S3ObjectStore(
            endpoint_url=endpoint,
            bucket=bucket,
            access_key_id=access_key,
            secret_access_key=secret_key,
            region_name=os.environ.get("CONTENTOS_S3_REGION", "auto").strip() or "auto",
            public_endpoint_url=os.environ.get("CONTENTOS_S3_PUBLIC_ENDPOINT", "").strip() or None,
        )
    root = Path(os.environ.get("CONTENTOS_OBJECT_DIR", "") or (ROOT / "data" / "objects"))
    return LocalObjectStore(root)


__all__ = [
    "LocalObjectStore",
    "ObjectStore",
    "S3ObjectStore",
    "StoredObjectMeta",
    "object_store_from_env",
]
