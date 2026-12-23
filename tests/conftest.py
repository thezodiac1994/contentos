import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from contentos import db


def _admin(url):
    return psycopg.connect(url, autocommit=True)


@pytest.fixture(scope="session")
def template_db():
    base = db.database_url()
    name = f"template_{uuid.uuid4().hex[:8]}"
    with _admin(base) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    db.migrate(make_conninfo(base, dbname=name))
    yield name
    with _admin(base) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def db_url(template_db):
    base = db.database_url()
    name = f"test_{uuid.uuid4().hex[:8]}"
    with _admin(base) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template_db)))
    yield make_conninfo(base, dbname=name)
    with _admin(base) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def conn(db_url):
    with db.connect(db_url) as c:
        yield c


def pytest_sessionfinish(session):
    """A skipped upload test means uploads are untested, so it fails the run."""
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter and any(r.nodeid.startswith("tests/youtube") for r in reporter.stats.get("skipped", [])):
        reporter.write_line("tests/youtube were skipped", red=True)
        session.exitstatus = 1
