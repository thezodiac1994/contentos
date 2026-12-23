"""Cloudflare R2 / S3-compatible ObjectStore using boto3 SigV4 presigned URLs."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from contentos.storage.base import StoredObjectMeta


def _clean_key(key: str) -> str:
    cleaned = key.lstrip("/").replace("\\", "/")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Invalid object key: {key!r}")
    return "/".join(parts)


class S3ObjectStore:
    """S3-compatible ObjectStore targeting Cloudflare R2 (or any local S3 server in tests)."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region_name: str = "auto",
        public_endpoint_url: str | None = None,
    ) -> None:
        self.bucket = bucket
        self.endpoint_url = endpoint_url.rstrip("/")
        # R2 and other S3 lookalikes do not take the checksum framing recent boto3 adds by default.
        cfg = Config(signature_version="s3v4", s3={"addressing_style": "path"},
                     request_checksum_calculation="when_required", response_checksum_validation="when_required")
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region_name,
            config=cfg,
        )
        # Optional public endpoint if internal container URL differs from browser-reachable URL.
        if public_endpoint_url and public_endpoint_url.rstrip("/") != self.endpoint_url:
            self._signer_client: Any = boto3.client(
                "s3",
                endpoint_url=public_endpoint_url.rstrip("/"),
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                region_name=region_name,
                config=cfg,
            )
        else:
            self._signer_client = self._client

    def put_bytes(
        self, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> str:
        clean = _clean_key(key)
        self._client.put_object(
            Bucket=self.bucket,
            Key=clean,
            Body=data,
            ContentType=content_type,
        )
        return clean

    def put_file(
        self, key: str, path: Path, *, content_type: str = "application/octet-stream"
    ) -> str:
        clean = _clean_key(key)
        with Path(path).open("rb") as fh:
            self._client.put_object(
                Bucket=self.bucket,
                Key=clean,
                Body=fh,
                ContentType=content_type,
            )
        return clean

    def get_bytes(self, key: str) -> bytes:
        clean = _clean_key(key)
        try:
            resp = self._client.get_object(Bucket=self.bucket, Key=clean)
            return resp["Body"].read()
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(clean) from exc
            raise

    def get_file(self, key: str, path: Path) -> None:
        clean = _clean_key(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".part")
        try:
            body = self._client.get_object(Bucket=self.bucket, Key=clean)["Body"]
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(clean) from exc
            raise
        with partial.open("wb") as out:
            for chunk in body.iter_chunks(1 << 20):
                out.write(chunk)
        os.replace(partial, path)

    def local_path(self, key: str, cache: Path) -> Path:
        """Downloaded once. Keys name their content (masters/<sha>.mp4), so a cached copy stays right."""
        target = cache / _clean_key(key)
        if not target.is_file():
            self.get_file(key, target)
        return target

    def stat(self, key: str) -> StoredObjectMeta:
        clean = _clean_key(key)
        try:
            resp = self._client.head_object(Bucket=self.bucket, Key=clean)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(clean) from exc
            raise
        return StoredObjectMeta(
            key=clean,
            size_bytes=int(resp.get("ContentLength", 0)),
            content_type=str(resp.get("ContentType", "application/octet-stream")),
        )

    def exists(self, key: str) -> bool:
        try:
            self.stat(key)
            return True
        except (FileNotFoundError, ValueError):
            return False

    def delete(self, key: str) -> None:
        clean = _clean_key(key)
        self._client.delete_object(Bucket=self.bucket, Key=clean)

    def signed_get_url(self, key: str, *, ttl_seconds: int = 300) -> str:
        clean = _clean_key(key)
        if ttl_seconds <= 0 or ttl_seconds > 3600:
            raise ValueError("ttl_seconds must be between 1 and 3600")
        return str(
            self._signer_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": clean},
                ExpiresIn=ttl_seconds,
            )
        )
