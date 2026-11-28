"""Test fixtures.

Each test session creates a throw-away PostgreSQL database, runs the real
migration against it, and drops it afterwards. No SQLite: the acceptance
criteria are about PostgreSQL CHECK constraints, a unique index and the
`pg_tables` / `pg_indexes` catalogues, none of which SQLite reproduces.

The administrative connection string is read from ADMIN_DATABASE_URL, which
defaults to the local acceptance instance. Nothing secret is stored here.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection, Engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# The administrative URL is supplied by the caller; there is no built-in
# default, so no host or credential is baked into the repository.
ADMIN_URL = os.environ.get("ADMIN_DATABASE_URL", "")

# A fresh UUID per test run, so two runs cannot collide and a crashed run
# never leaves a name that the next run refuses to reuse.
DB_NAME = "review_test_" + uuid.uuid4().hex[:8]


def alembic_config(url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def admin_url() -> str:
    """The administrative URL, or a clear error explaining how to set it."""
    if not ADMIN_URL:
        raise pytest.UsageError(
            "ADMIN_DATABASE_URL is not set. Point it at an existing database on "
            "the server the tests may create scratch databases on, for example "
            "postgresql+psycopg://postgres:<password>@<host>:<port>/postgres"
        )
    return ADMIN_URL


def database_url_for(name: str) -> str:
    """Same server, different database - used by the round-trip test."""
    base = admin_url().rsplit("/", 1)[0]
    return base + "/" + name


@pytest.fixture(scope="session")
def database_url() -> str:
    """Create the test database and migrate it to head once per session."""
    admin = create_engine(admin_url(), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{DB_NAME}"'))

    url = database_url_for(DB_NAME)

    # env.py reads DATABASE_URL; the migration itself is the one under test.
    os.environ["DATABASE_URL"] = url
    command.upgrade(alembic_config(url), "head")

    try:
        yield url
    finally:
        with admin.connect() as connection:
            connection.execute(
                text(f'DROP DATABASE IF EXISTS "{DB_NAME}" WITH (FORCE)')
            )
        admin.dispose()


@pytest.fixture(scope="session")
def engine(database_url: str) -> Engine:
    engine = create_engine(database_url, future=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def conn(engine: Engine) -> Connection:
    """A connection whose table starts empty for every test."""
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE TABLE acad_course_review"))
        yield connection
        connection.rollback()


@pytest.fixture()
def asyncpg_dsn(database_url: str) -> str:
    """The same database in asyncpg dialect, for the concurrency test."""
    return database_url.replace("postgresql+psycopg://", "postgresql://")


def review_values(**overrides: Any) -> dict[str, Any]:
    """A valid row. Tests override the single field they care about."""
    values: dict[str, Any] = {
        "org_id": uuid.uuid4(),
        "site_id": uuid.uuid4(),
        "course_id": uuid.uuid4(),
        "session_id": uuid.uuid4(),
        "enrollment_id": uuid.uuid4(),
        "contact_id": uuid.uuid4(),
        "rating_overall": 4,
        "rating_content": 4,
        "rating_instructor": 5,
        "rating_organization": 3,
        "comment": "The case studies were the useful part.",
        "tags": ["dry-good"],
        "is_anonymous": False,
        "status": "visible",
    }
    values.update(overrides)
    return values


INSERT_SQL = text(
    """
    INSERT INTO acad_course_review (
        org_id, site_id, course_id, session_id, enrollment_id, contact_id,
        rating_overall, rating_content, rating_instructor, rating_organization,
        comment, tags, is_anonymous, status
    ) VALUES (
        :org_id, :site_id, :course_id, :session_id, :enrollment_id, :contact_id,
        :rating_overall, :rating_content, :rating_instructor, :rating_organization,
        :comment, :tags, :is_anonymous, :status
    )
    RETURNING id
    """
).bindparams(
    # A plain text() bind would send the Python list as a literal and the JSON
    # parser would reject it; the JSONB type serialises it the way the column
    # expects, which is also how the ORM path behaves.
    bindparam("tags", type_=JSONB(none_as_null=True)),
)


def sqlstate(exc: BaseException) -> str | None:
    """The SQLSTATE of a wrapped driver error.

    psycopg 3 exposes it as `sqlstate`; psycopg 2 calls it `pgcode`. Reading
    both keeps the assertion honest under either driver.
    """
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def constraint_name(exc: BaseException) -> str | None:
    """The constraint that fired, from the driver diagnostic."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def insert(conn: Connection, **overrides: Any):
    """Insert one valid row and return its id."""
    return conn.execute(INSERT_SQL, review_values(**overrides)).scalar_one()


def insert_rejected(conn: Connection, **overrides: Any) -> BaseException:
    """Attempt an insert that must fail, and leave the connection usable.

    PostgreSQL aborts the whole transaction on the first failed statement, so
    each expected rejection runs inside its own SAVEPOINT: the savepoint is
    rolled back and the surrounding transaction continues, which lets one test
    assert both the rejection and the row count afterwards.
    """
    import pytest  # local import keeps the module import light
    from sqlalchemy.exc import DBAPIError

    nested = conn.begin_nested()
    try:
        with pytest.raises(DBAPIError) as caught:
            conn.execute(INSERT_SQL, review_values(**overrides))
    finally:
        if nested.is_active:
            nested.rollback()
    return caught.value
