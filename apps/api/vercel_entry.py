"""Entry point for the API on Vercel's Python runtime (`tool.vercel.entrypoint` in pyproject.toml)."""
import os
import sys
from pathlib import Path

# Run from the source tree: db.py finds policies/ and packages/ relative to itself.
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "workers"), str(ROOT / "apps" / "api")]

REQUIRED = ("DATABASE_URL", "CONTENTOS_RP_ID", "CONTENTOS_RP_ORIGIN", "CONTENTOS_SIGNING_SECRET")
missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
if missing:
    raise RuntimeError("Set these environment variables on the API project: " + ", ".join(missing))

os.environ.setdefault("CONTENTOS_DB_SCHEMA", "contentos")
# Only /tmp is writable. Videos need the CONTENTOS_S3_* store that the worker also writes to.
os.environ.setdefault("CONTENTOS_OBJECT_DIR", "/tmp/contentos-objects")

from contentos_api.app import app  # noqa: E402

__all__ = ["app"]
