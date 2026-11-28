"""AC3 - the migration reverts cleanly and re-applies to the same shape.

This test owns its own database so the downgrade cannot disturb the session
database the other tests share. It walks the exact sequence a reviewer would
type by hand: upgrade, inspect, downgrade, inspect, upgrade, inspect.
"""
from __future__ import annotations

import os
import uuid

import pytest
from alembic import command
from sqlalchemy import create_engine, text

from tests.conftest import ADMIN_URL, alembic_config, database_url_for

TABLE = "acad_course_review"

EXPECTED_INDEXES = {
    "pk_acad_course_review",
    "uq_review_enrollment",
    "ix_review_course_status",
    "ix_review_session",
    "ix_acad_course_review_org_id",
    "ix_acad_course_review_site_id",
    "ix_acad_course_review_contact_id",
}


def _tables(conn) -> list[str]:
    return conn.execute(
        text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename = :t"
        ),
        {"t": TABLE},
    ).scalars().all()


def _indexes(conn) -> list[str]:
    return conn.execute(
        text("SELECT indexname FROM pg_indexes WHERE tablename = :t"),
        {"t": TABLE},
    ).scalars().all()


@pytest.fixture()
def isolated_database():
    """A database of its own, created and dropped around one test."""
    name = "review_roundtrip_" + uuid.uuid4().hex[:8]
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = database_url_for(name)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        yield url
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def test_downgrade_removes_table_and_indexes(isolated_database):
    """AC3: after downgrade the table and all six indexes are gone."""
    engine = create_engine(isolated_database, future=True)
    config = alembic_config(isolated_database)

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert _tables(connection) == [TABLE]
        assert set(_indexes(connection)) == EXPECTED_INDEXES

    command.downgrade(config, "base")
    with engine.connect() as connection:
        assert _tables(connection) == []
        assert _indexes(connection) == []

        # A direct \\d equivalent: the catalogue knows nothing about the table.
        described = connection.execute(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = :t"
            ),
            {"t": TABLE},
        ).scalar_one()
        assert described == 0

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert _tables(connection) == [TABLE]
        assert set(_indexes(connection)) == EXPECTED_INDEXES

        # The re-applied table still enforces the score range.
        with pytest.raises(Exception) as caught:
            connection.execute(
                text(
                    "INSERT INTO acad_course_review (org_id, site_id, course_id,"
                    " enrollment_id, contact_id, rating_overall)"
                    " VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(),"
                    " gen_random_uuid(), gen_random_uuid(), 6)"
                )
            )
        assert "ck_acad_course_review_rating_overall_range" in str(caught.value)
    engine.dispose()
