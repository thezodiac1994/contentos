"""Connections and the migration runner: `python -m contentos.db migrate`."""
import os
import re
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = Path(os.environ.get("CONTENTOS_MIGRATIONS", ROOT / "db" / "migrations"))


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set")
    return url


def db_schema() -> str | None:
    """The schema that holds ContentOS in a database shared with other apps (Supabase). Unset: `public`."""
    name = os.environ.get("CONTENTOS_DB_SCHEMA", "").strip()
    if not name:
        return None
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise SystemExit("CONTENTOS_DB_SCHEMA must be a lowercase SQL identifier")
    return name


def _use_schema(conn: psycopg.Connection, schema: str) -> None:
    # The second entry is wherever pgvector lives, so the `vector` type resolves. `public` is otherwise
    # left out: an unqualified name must never reach another app's table.
    conn.execute(
        "SELECT set_config('search_path', concat_ws(', ', quote_ident(%s::text), "
        "(SELECT quote_ident(n.nspname) FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
        "WHERE e.extname = 'vector')), false)",
        (schema,),
    )


def connect(url: str | None = None, **kw) -> psycopg.Connection:
    """Autocommit connection; group writes with `with conn.transaction():`."""
    conn = psycopg.connect(url or database_url(), autocommit=True, row_factory=dict_row, **kw)
    schema = db_schema()
    if schema:
        # A transaction pooler hands the next statement to another session, which loses the search path
        # and the session advisory locks.
        if conn.info.port == 6543:
            conn.close()
            raise SystemExit("Use the session pooler or a direct connection (port 5432), not port 6543")
        _use_schema(conn, schema)
    return conn


def _prepare_schema(conn: psycopg.Connection, schema: str) -> None:
    conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
    # Supabase keeps extensions in `extensions`. A no-op if pgvector is already installed anywhere.
    home = "extensions" if conn.execute("SELECT to_regnamespace('extensions') IS NOT NULL AS ok").fetchone()["ok"] else "public"
    conn.execute(sql.SQL("CREATE EXTENSION IF NOT EXISTS vector SCHEMA {}").format(sql.Identifier(home)))
    _use_schema(conn, schema)


def _refuse_wrong_schema(conn: psycopg.Connection, done: set[str]) -> None:
    row = conn.execute(
        "SELECT current_schema() AS name, "
        "to_regclass(quote_ident(current_schema()) || '.videos') IS NOT NULL AS ours, "
        "EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = current_schema()) AS occupied"
    ).fetchone()
    if done and not row["ours"]:
        raise SystemExit(f"Migrations were applied to another schema than {row['name']!r}; set CONTENTOS_DB_SCHEMA")
    if not done and row["occupied"]:
        raise SystemExit(f"Schema {row['name']!r} already holds tables ContentOS did not create; "
                         "set CONTENTOS_DB_SCHEMA=contentos")


def migrate(url: str | None = None) -> list[str]:
    applied: list[str] = []
    with connect(url) as conn:
        conn.execute("SELECT pg_advisory_lock(hashtext('contentos.migrate'))")
        schema = db_schema()
        if schema:
            _prepare_schema(conn, schema)
        # Outside `public`: every public table must have row-level security.
        conn.execute("CREATE SCHEMA IF NOT EXISTS contentos_meta")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS contentos_meta.migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r["name"] for r in conn.execute("SELECT name FROM contentos_meta.migrations")}
        _refuse_wrong_schema(conn, done)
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
