"""Example files on local disk and the good/bad labels in `gold_examples`."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import psycopg

from contentos.db import ROOT

KINDS = {
    "naturalness": ("Script openings: AI spam", "Does this read like a person wrote it?", (".txt",)),
    "grip": ("Script openings: grip", "Would you keep watching?", (".txt",)),
    "uniqueness": ("Angles: uniqueness", "Is this angle fresh, not already everywhere?", (".txt",)),
    "voice": ("Voice clips", "Does this voice sound natural?", (".wav", ".mp3", ".m4a")),
    "packaging": ("Thumbnail and title pairs", "Would this make you tap?", (".png", ".jpg", ".jpeg", ".webp")),
}


def gold_dir() -> Path:
    return Path(os.environ.get("CONTENTOS_GOLD_DIR", ROOT / "gold"))


@dataclass(frozen=True)
class Example:
    kind: str
    path: Path
    meta: dict

    @property
    def object_key(self) -> str:
        return f"examples/{self.kind}/{self.path.name}"

    @property
    def synthetic(self) -> bool:
        return bool(self.meta.get("synthetic", False))

    def sha256(self) -> str:
        # Title and transcript are part of what was judged.
        return hashlib.sha256(self.path.read_bytes() + json.dumps(self.meta, sort_keys=True).encode()).hexdigest()


def _meta(path: Path) -> dict:
    sidecar = path.with_suffix(".json")
    return json.loads(sidecar.read_text()) if sidecar.exists() else {}


def examples(kind: str, root: Path | None = None) -> list[Example]:
    folder = (root or gold_dir()) / "examples" / kind
    if not folder.is_dir():
        return []
    return [Example(kind, p, _meta(p)) for p in sorted(folder.iterdir()) if p.suffix.lower() in KINDS[kind][2]]


def add(kind: str, source: Path, meta: dict, root: Path | None = None) -> Path:
    """Copy a file into the example set under a content-derived name, so it never overwrites another."""
    if source.suffix.lower() not in KINDS[kind][2]:
        raise ValueError(f"{source.name}: {kind} examples must be one of {', '.join(KINDS[kind][2])}")
    folder = (root or gold_dir()) / "examples" / kind
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(source.read_bytes()).hexdigest()[:12]
    target = folder / f"{name}{source.suffix.lower()}"
    shutil.copyfile(source, target)
    if meta:
        target.with_suffix(".json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    return target


def save_label(conn: psycopg.Connection, example: Example, is_good: bool, labelled_by: str,
               reason: str | None = None) -> None:
    """Insert or correct a label. Every third example of each label is held out of prompts for good."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('contentos.gold'))")
        seen = conn.execute(
            "SELECT count(*) AS n FROM gold_examples WHERE kind = %s AND is_good = %s AND is_synthetic = %s "
            "AND object_key <> %s", (example.kind, is_good, example.synthetic, example.object_key)).fetchone()["n"]
        conn.execute(
            "INSERT INTO gold_examples (kind, object_key, is_good, is_holdout, labelled_by, reason, is_synthetic, "
            "content_sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (kind, object_key) DO UPDATE SET "
            "is_good = EXCLUDED.is_good, labelled_by = EXCLUDED.labelled_by, reason = EXCLUDED.reason, "
            "content_sha256 = EXCLUDED.content_sha256",
            (example.kind, example.object_key, is_good, seen % 3 == 2, labelled_by, reason or None,
             example.synthetic, example.sha256()))


def labels(conn: psycopg.Connection, kind: str) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM gold_examples WHERE kind = %s ORDER BY created_at, object_key", (kind,))
    return {r["object_key"]: r for r in rows}
