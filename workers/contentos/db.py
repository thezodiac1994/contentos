"""Connections and the migration runner: `python -m contentos.db migrate`."""
import os
import re
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = Path(os.environ.get("CONTENTOS_MIGRATIONS", ROOT / "db" / "migrations"))


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    return url


def connect(url: str | None = None, **kw) -> psycopg.Connection:
    """Autocommit connection; group writes with `with conn.transaction():`."""
    return psycopg.connect(url or database_url(), autocommit=True, row_factory=dict_row, **kw)


def migrate(url: str | None = None) -> list[str]:
    applied: list[str] = []
    with connect(url) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('contentos.migrate'))")
        # Outside `public`: every public table must have row-level security.
        conn.execute("CREATE SCHEMA IF NOT EXISTS contentos_meta")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS contentos_meta.migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["name"] for r in conn.execute("SELECT name FROM contentos_meta.migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name in done:
                continue
            # The runner owns the transaction so a migration and its record commit together.
            body = re.sub(r"(?m)^(BEGIN|COMMIT);\s*$", "", path.read_text())
            with conn.transaction():
                conn.execute(body)
                conn.execute("INSERT INTO contentos_meta.migrations (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied


if __name__ == "__main__":
    if sys.argv[1:] != ["migrate"]:
        raise SystemExit("usage: python -m contentos.db migrate")
    names = migrate()
    print("applied: " + ", ".join(names) if names else "nothing to apply")
