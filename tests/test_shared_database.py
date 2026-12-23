"""ContentOS inside a database that another app already uses, as on Supabase."""
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from contentos import db


@pytest.fixture
def shared_db(monkeypatch):
    base = db.database_url()
    name = f"shared_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        for role in ("anon", "authenticated"):
            if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                admin.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    url = make_conninfo(base, dbname=name)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA extensions")
        conn.execute("CREATE TABLE public.channels (note text)")
        conn.execute("INSERT INTO public.channels VALUES ('theirs')")
    monkeypatch.delenv("CONTENTOS_DB_SCHEMA", raising=False)
    yield url
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def as_postgres_user(url):
    """Supabase connects as `postgres`, whose default search path reaches `public`. A local user named
    `contentos` would reach the `contentos` schema through "$user" instead."""
    return make_conninfo(url, options="-c search_path=public")


def snapshot(url):
    with psycopg.connect(url) as conn:
        return (
            conn.execute("SELECT tablename, rowsecurity FROM pg_tables WHERE schemaname = 'public'").fetchall(),
            conn.execute("SELECT * FROM public.channels").fetchall(),
            conn.execute("SELECT typname FROM pg_type WHERE typnamespace = 'public'::regnamespace "
                         "ORDER BY 1").fetchall(),
        )


def test_refuses_to_migrate_into_an_occupied_schema(shared_db):
    before = snapshot(shared_db)
    with pytest.raises(SystemExit, match="CONTENTOS_DB_SCHEMA"):
        db.migrate(as_postgres_user(shared_db))
    assert snapshot(shared_db) == before


def test_own_schema_leaves_the_other_app_alone_and_denies_by_default(shared_db, monkeypatch):
    before = snapshot(shared_db)
    monkeypatch.setenv("CONTENTOS_DB_SCHEMA", "contentos")
    assert db.migrate(shared_db)
    assert db.migrate(shared_db) == []
    assert snapshot(shared_db) == before

    with db.connect(shared_db) as conn:
        assert conn.execute("SELECT count(*) AS n FROM channels").fetchone()["n"] == 0
        tables = conn.execute("SELECT schemaname, tablename, rowsecurity FROM pg_tables "
                              "WHERE schemaname IN ('contentos', 'contentos_meta')").fetchall()
        assert len(tables) > 40 and all(t["rowsecurity"] for t in tables)
        assert conn.execute("SELECT count(*) AS n FROM pg_policies").fetchone()["n"] == 0
        for role in ("anon", "authenticated"):
            usage = conn.execute("SELECT has_schema_privilege(%s, 'contentos', 'USAGE') AS ok", (role,))
            assert not usage.fetchone()["ok"]
        unpinned = conn.execute("SELECT proname FROM pg_proc WHERE pronamespace = 'contentos'::regnamespace "
                                "AND proconfig IS NULL").fetchall()
        assert unpinned == []
        home = conn.execute("SELECT extnamespace::regnamespace::text AS s FROM pg_extension "
                            "WHERE extname = 'vector'").fetchone()
        assert home["s"] == "extensions"

    # A session that never set the search path, such as a dashboard, still hits our tables from a trigger.
    with psycopg.connect(shared_db, autocommit=True) as outsider:
        outsider.execute("INSERT INTO contentos.phone_slot_groups (label, phone_last4) VALUES ('x', '0000')")
        outsider.execute("SELECT contentos.assert_no_incident()")

    monkeypatch.delenv("CONTENTOS_DB_SCHEMA")
    with pytest.raises(SystemExit, match="another schema"):
        db.migrate(as_postgres_user(shared_db))
    assert snapshot(shared_db) == before
