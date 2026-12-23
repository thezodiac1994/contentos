"""Local-disk ObjectStore with path-traversal protection and short-lived HMAC signed URLs."""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import shutil
import time
from pathlib import Path
from urllib.parse import urlencode

from contentos.signing import signing_secret as secret_bytes
from contentos.storage.base import StoredObjectMeta


def _clean_key(key: str) -> str:
    cleaned = key.lstrip("/").replace("\\", "/")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        raise ValueError(f"Invalid object key: {key!r}")
    return "/".join(parts)


class LocalObjectStore:
    """Stores objects under a local directory and signs short-lived `/api/v1/media/signed` links."""

    def __init__(
        self,
        root_dir: Path,
        *,
        signing_secret: str | None = None,
        signed_url_base: str = "/api/v1/media/signed",
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        # Read only when a link is made or checked: the worker stores files and never signs.
        self._secret = signing_secret
        self._signed_url_base = signed_url_base.rstrip("/")

    def resolve_path(self, key: str) -> Path:
        clean = _clean_key(key)
        target = (self.root_dir / clean).resolve()
        if target != self.root_dir and self.root_dir not in target.parents:
            raise ValueError(f"Object key escapes storage root: {key!r}")
        return target

    def put_bytes(
        self, key: str, data: bytes, *, content_type: str = "application/octet-stream"
    ) -> str:
        _ = content_type
        clean = _clean_key(key)
        target = self.resolve_path(clean)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        return clean

    def put_file(
        self, key: str, path: Path, *, content_type: str = "application/octet-stream"
    ) -> str:
        _ = content_type
        clean = _clean_key(key)
        target = self.resolve_path(clean)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        shutil.copyfile(path, tmp)
        tmp.replace(target)
        return clean

    def get_bytes(self, key: str) -> bytes:
        target = self.resolve_path(key)
        if not target.is_file():
            raise FileNotFoundError(key)
        return target.read_bytes()

    def get_file(self, key: str, path: Path) -> None:
        source = self.resolve_path(key)
        if not source.is_file():
            raise FileNotFoundError(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)

    def local_path(self, key: str, cache: Path) -> Path:
        """A readable file for `key`. Local storage already is one."""
        return self.resolve_path(key)

    def stat(self, key: str) -> StoredObjectMeta:
        clean = _clean_key(key)
        target = self.resolve_path(clean)
        if not target.is_file():
            raise FileNotFoundError(clean)
        ctype, _ = mimetypes.guess_type(target.name)
        return StoredObjectMeta(
            key=clean,
            size_bytes=target.stat().st_size,
            content_type=ctype or "application/octet-stream",
        )

    def exists(self, key: str) -> bool:
        try:
            return self.resolve_path(key).is_file()
        except ValueError:
            return False

    def delete(self, key: str) -> None:
        target = self.resolve_path(key)
        if target.is_file():
            target.unlink()

    def _sign(self, clean_key: str, exp: int) -> str:
        msg = f"media:{clean_key}:{exp}".encode("utf-8")
        return hmac.new(secret_bytes(self._secret), msg, hashlib.sha256).hexdigest()

    def signed_get_url(
        self, key: str, *, ttl_seconds: int = 300, now_ts: int | None = None
    ) -> str:
        clean = _clean_key(key)
        if ttl_seconds <= 0 or ttl_seconds > 3600:
            raise ValueError("ttl_seconds must be between 1 and 3600")
        exp = int(now_ts if now_ts is not None else time.time()) + ttl_seconds
        sig = self._sign(clean, exp)
        query = urlencode({"key": clean, "exp": str(exp), "sig": sig})
        return f"{self._signed_url_base}?{query}"

    def verify_signed_params(
        self, *, key: str, exp: int, sig: str, now_ts: int | None = None
    ) -> Path:
        clean = _clean_key(key)
        current = int(now_ts if now_ts is not None else time.time())
        if exp < current:
            raise PermissionError("Signed media link expired")
        expected = self._sign(clean, exp)
        if not hmac.compare_digest(expected.encode(), sig.encode()):
            raise PermissionError("Invalid media signature")
        target = self.resolve_path(clean)
        if not target.is_file():
            raise FileNotFoundError(clean)
        return target
