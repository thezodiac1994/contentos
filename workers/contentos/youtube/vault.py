"""AES-256-GCM for refresh tokens and upload session URLs. The key never enters the database."""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Vault:
    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("the token key must be 32 bytes")
        self._aead = AESGCM(key)
        self.key_id = hashlib.sha256(key).hexdigest()[:12]

    def __repr__(self) -> str:
        return f"Vault({self.key_id})"

    @classmethod
    def from_env(cls) -> "Vault":
        encoded = os.environ.get("CONTENTOS_TOKEN_KEY")
        if not encoded and (path := os.environ.get("CONTENTOS_TOKEN_KEY_FILE")):
            encoded = Path(path).read_text()
        if not encoded:
            raise SystemExit("set CONTENTOS_TOKEN_KEY or CONTENTOS_TOKEN_KEY_FILE (see docs/youtube-setup.md)")
        return cls(base64.urlsafe_b64decode(encoded.strip()))

    def seal(self, secret: str, context: str) -> bytes:
        """`context` binds the ciphertext to its row, so a value copied to another channel will not open."""
        nonce = os.urandom(12)
        return nonce + self._aead.encrypt(nonce, secret.encode(), context.encode())

    def open(self, blob: bytes, context: str) -> str:
        return self._aead.decrypt(bytes(blob[:12]), bytes(blob[12:]), context.encode()).decode()
