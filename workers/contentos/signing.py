"""Secrets that sign things. There is no built-in value to fall back on."""
from __future__ import annotations

import os

MIN_SECRET_LENGTH = 16
_PLACEHOLDERS = ("replace-with", "change-me", "changeme", "dev-local")


def usable(value: str) -> bool:
    return len(value) >= MIN_SECRET_LENGTH and not value.lower().startswith(_PLACEHOLDERS)


def signing_secret(explicit: str | None = None) -> bytes:
    value = (explicit or os.environ.get("CONTENTOS_SIGNING_SECRET") or "").strip()
    if not usable(value):
        raise RuntimeError(f"CONTENTOS_SIGNING_SECRET must be set to a random value of at least "
                           f"{MIN_SECRET_LENGTH} characters (try `openssl rand -hex 32`)")
    return value.encode("utf-8")
