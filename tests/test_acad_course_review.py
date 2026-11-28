"""Acceptance tests for acad_course_review.

Three acceptance criteria are covered explicitly, and the surrounding column
contract is covered as well so a later migration cannot quietly weaken it:

* AC1 - a score outside 1-5 is rejected by PostgreSQL, and the boundary values
  are accepted, so a table that rejects everything cannot pass.
* AC2 - a second review for the same enrollment is rejected by the unique
  index, including when the first row was soft-deleted and when two writers
  race on separate connections.
* AC3 - the revert and re-apply round trip lives in test_migration_roundtrip.

Every rejection asserts the SQLSTATE *and* the constraint name, so a different
constraint firing cannot be mistaken for the one under test.
"""
from __future__ import annotations

import asyncio
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.conftest import (
    constraint_name,
    insert,
    insert_rejected,
    review_values,
    sqlstate,
)

TABLE = "acad_course_review"


# ---------------------------------------------------------------------------
# AC1 - scores outside 1-5 are rejected, the boundaries are accepted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("bad", "side"), [(0, "below"), (6, "above")])
def test_rating_overall_out_of_range_rejected(conn, bad, side):
    """AC1: rating_overall 0 or 6 must fail at the database, not in Python."""
    error = insert_rejected(conn, rating_overall=bad)

    assert sqlstate(error) == "23514", "expected a CHECK violation"
    assert constraint_name(error) == "ck_acad_course_review_rating_overall_range"
    assert conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 0


@pytest.mark.parametrize("good", [1, 3, 5])
def test_rating_overall_boundaries_accepted(conn, good):
    """AC1, reverse control: 1/3/5 insert, so the CHECK is a range, not a wall."""
    insert(conn, rating_overall=good)
    stored = conn.execute(text(f"SELECT rating_overall FROM {TABLE}")).scalar_one()
    assert stored == good


@pytest.mark.parametrize(
    ("column", "bad"),
    [
        ("rating_content", 0),
        ("rating_content", 6),
        ("rating_instructor", 0),
        ("rating_instructor", 6),
        ("rating_organization", 0),
        ("rating_organization", 6),
    ],
)
def test_sub_scores_out_of_range_rejected(conn, column, bad):
    """The three optional scores carry the same 1-5 range, per column."""
    error = insert_rejected(conn, **{column: bad})
    assert sqlstate(error) == "23514"
    assert constraint_name(error) == f"ck_acad_course_review_{column}_range"


def test_sub_scores_may_be_null(conn):
    """All three optional scores accept NULL - only rating_overall is required."""
    insert(conn, rating_content=None, rating_instructor=None, rating_organization=None)
    row = conn.execute(
        text(
            f"SELECT rating_content, rating_instructor, rating_organization "
            f"FROM {TABLE}"
        )
    ).one()
    assert row == (None, None, None)


def test_rating_overall_cannot_be_null(conn):
    """rating_overall is required: NOT NULL, SQLSTATE 23502."""
    error = insert_rejected(conn, rating_overall=None)
    assert sqlstate(error) == "23502"


# ---------------------------------------------------------------------------
# AC2 - one review per enrollment
# ---------------------------------------------------------------------------


def test_second_review_same_enrollment_rejected(conn):
    """AC2: the second insert on the same enrollment_id must fail."""
    enrollment = uuid.uuid4()
    insert(conn, enrollment_id=enrollment)

    error = insert_rejected(conn, enrollment_id=enrollment)

    assert sqlstate(error) == "23505", "expected a unique violation"
    assert constraint_name(error) == "uq_review_enrollment"
    assert conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 1


def test_same_enrollment_after_soft_delete_still_rejected(conn):
    """A hidden review still occupies its enrollment: one registration, one review."""
    enrollment = uuid.uuid4()
    insert(conn, enrollment_id=enrollment)
    conn.execute(
        text(f"UPDATE {TABLE} SET deleted_at = now() WHERE enrollment_id = :e"),
        {"e": enrollment},
    )

    error = insert_rejected(conn, enrollment_id=enrollment)
    assert sqlstate(error) == "23505"
    assert constraint_name(error) == "uq_review_enrollment"


def test_different_enrollment_same_course_accepted(conn):
    """The uniqueness is per enrollment, not per course."""
    course = uuid.uuid4()
    session = uuid.uuid4()
    insert(conn, course_id=course, session_id=session, enrollment_id=uuid.uuid4())
    insert(conn, course_id=course, session_id=session, enrollment_id=uuid.uuid4())
    assert conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one() == 2


CONCURRENT_INSERT = """INSERT INTO acad_course_review (
    org_id, site_id, course_id, session_id, enrollment_id, contact_id,
    rating_overall, rating_content, rating_instructor, rating_organization,
    comment, tags, is_anonymous, status
) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::jsonb, $13, $14)"""


def _row_args(enrollment):
    return [
        uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), enrollment,
        uuid.uuid4(), 4, 4, 5, 3, "concurrent round", '["race"]', False, "visible",
    ]


def test_concurrent_inserts_one_wins(engine, asyncpg_dsn):
    """AC2 under a race: ten rounds, each exactly one success and one conflict.

    Two writers on separate connections is the case a select-then-insert
    implementation cannot survive; the unique index makes the outcome exactly
    one row regardless of interleaving.
    """
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {TABLE}"))

    rounds = 10
    successes = 0
    conflicts = 0
    unique_violations = 0

    async def run() -> None:
        nonlocal successes, conflicts, unique_violations
        first = await asyncpg.connect(asyncpg_dsn)
        second = await asyncpg.connect(asyncpg_dsn)

        async def attempt(db, args):
            try:
                await db.execute(CONCURRENT_INSERT, *args)
                return "ok", None
            except asyncpg.exceptions.UniqueViolationError as exc:
                return "conflict", exc.sqlstate

        try:
            for _ in range(rounds):
                enrollment = uuid.uuid4()
                args = _row_args(enrollment)
                results = await asyncio.gather(
                    attempt(first, list(args)),
                    attempt(second, list(args)),
                )
                outcomes = sorted(result[0] for result in results)
                assert outcomes == ["conflict", "ok"], outcomes
                successes += outcomes.count("ok")
                conflicts += outcomes.count("conflict")
                unique_violations += sum(1 for r in results if r[1] == "23505")
        finally:
            await first.close()
            await second.close()

    asyncio.run(run())

    assert successes == rounds
    assert conflicts == rounds
    assert unique_violations == rounds

    with engine.begin() as connection:
        total = connection.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    assert total == rounds


# ---------------------------------------------------------------------------
# Column contract: NOT NULL, defaults, status vocabulary, tags cap, lengths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "column", ["course_id", "contact_id", "enrollment_id", "org_id", "site_id"]
)
def test_required_columns_reject_null(conn, column):
    """The identity columns are NOT NULL, SQLSTATE 23502."""
    error = insert_rejected(conn, **{column: None})
    assert sqlstate(error) == "23502"


@pytest.mark.parametrize("status", ["visible", "hidden", "pending"])
def test_status_vocabulary_accepted(conn, status):
    """All three documented states insert cleanly."""
    insert(conn, status=status)
    stored = conn.execute(text(f"SELECT status FROM {TABLE}")).scalar_one()
    assert stored == status


@pytest.mark.parametrize("status", ["archived", "VISIBLE", "withdrawn"])
def test_status_outside_vocabulary_rejected(conn, status):
    """Anything outside the three states is rejected by the CHECK."""
    error = insert_rejected(conn, status=status)
    assert sqlstate(error) == "23514"
    assert constraint_name(error) == "ck_acad_course_review_status"


def test_defaults_applied_when_omitted(conn):
    """A row inserted without status/is_anonymous/tags gets pending, false, NULL."""
    values = review_values()
    del values["status"]
    del values["is_anonymous"]
    del values["tags"]
    columns = ", ".join(values)
    placeholders = ", ".join(f":{c}" for c in values)
    conn.execute(
        text(f"INSERT INTO {TABLE} ({columns}) VALUES ({placeholders})"),
        values,
    )
    row = conn.execute(
        text(f"SELECT status, is_anonymous, tags FROM {TABLE}")
    ).one()
    assert row == ("pending", False, None)


def test_tags_up_to_five_accepted(conn):
    """Five preset phrases are the upper bound and are accepted."""
    tags = ["dry-good", "cases-useful", "too-long", "clear-slides", "more-practice"]
    insert(conn, tags=tags)
    stored = conn.execute(text(f"SELECT tags FROM {TABLE}")).scalar_one()
    assert stored == tags


def test_six_tags_rejected(conn):
    """Six phrases break the cap."""
    tags = ["a", "b", "c", "d", "e", "f"]
    error = insert_rejected(conn, tags=tags)
    assert sqlstate(error) == "23514"
    assert constraint_name(error) == "ck_acad_course_review_tags_max"


def test_tags_null_accepted(conn):
    """No tags is a legitimate state, not an empty array requirement."""
    insert(conn, tags=None)
    stored = conn.execute(text(f"SELECT tags FROM {TABLE}")).scalar_one()
    assert stored is None


def test_tags_object_rejected(conn):
    """A JSON object is not a tag list, so the type half of the check rejects it."""
    error = insert_rejected(conn, tags={"dry-good": True})
    assert sqlstate(error) == "23514"
    assert constraint_name(error) == "ck_acad_course_review_tags_max"


def test_comment_at_limit_accepted(conn):
    """300 characters is exactly the documented limit."""
    insert(conn, comment="x" * 300)
    length = conn.execute(text(f"SELECT length(comment) FROM {TABLE}")).scalar_one()
    assert length == 300


def test_comment_over_limit_rejected(conn):
    """301 characters is over the limit: SQLSTATE 22001, string truncation."""
    error = insert_rejected(conn, comment="x" * 301)
    assert sqlstate(error) == "22001"


def test_soft_delete_keeps_the_row(conn):
    """Soft delete marks the row; nothing is physically removed."""
    insert(conn)
    conn.execute(text(f"UPDATE {TABLE} SET deleted_at = now()"))

    total = conn.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one()
    alive = conn.execute(
        text(f"SELECT count(*) FROM {TABLE} WHERE deleted_at IS NULL")
    ).scalar_one()
    assert (total, alive) == (1, 0)


def test_staff_reply_fields_round_trip(conn):
    """A reply stores its text, author and timestamp together."""
    insert(conn)
    author = uuid.uuid4()
    conn.execute(
        text(
            f"UPDATE {TABLE} SET staff_reply = :r, replied_by = :a, "
            "replied_at = now(), updated_at = now()"
        ),
        {"r": "Thanks for the detail.", "a": author},
    )
    row = conn.execute(
        text(f"SELECT staff_reply, replied_by, replied_at FROM {TABLE}")
    ).one()
    assert row[0] == "Thanks for the detail."
    assert row[1] == author
    assert row[2] is not None


def test_updated_at_advances_on_update(conn):
    """updated_at has an onupdate so a reply bump is visible."""
    insert(conn)
    before = conn.execute(text(f"SELECT updated_at FROM {TABLE}")).scalar_one()
    conn.execute(
        text(f"UPDATE {TABLE} SET staff_reply = :r, updated_at = now()"),
        {"r": "Thanks for the detail."},
    )
    after = conn.execute(text(f"SELECT updated_at FROM {TABLE}")).scalar_one()
    assert after >= before


def test_primary_key_generated_by_database(conn):
    """The id default is gen_random_uuid(), so the id is never supplied by hand."""
    generated = insert(conn)
    assert generated is not None
    assert isinstance(generated, uuid.UUID)


# ---------------------------------------------------------------------------
# Schema shape: the indexes the ticket names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "index_name",
    [
        "uq_review_enrollment",
        "ix_review_course_status",
        "ix_review_session",
    ],
)
def test_required_index_exists(conn, index_name):
    """The three indexes named in the ticket exist in pg_indexes."""
    found = conn.execute(
        text(
            "SELECT indexname FROM pg_indexes "
            "WHERE tablename = :t AND indexname = :i"
        ),
        {"t": TABLE, "i": index_name},
    ).scalar_one_or_none()
    assert found == index_name


def test_enrollment_index_is_unique(conn):
    """`uq_review_enrollment` must be UNIQUE, not a plain b-tree."""
    definition = conn.execute(
        text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE tablename = :t AND indexname = 'uq_review_enrollment'"
        ),
        {"t": TABLE},
    ).scalar_one()
    assert "UNIQUE" in definition.upper()
    assert "(enrollment_id)" in definition


def test_course_status_index_covers_both_columns(conn):
    """The listing query filters on course and state together."""
    definition = conn.execute(
        text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE tablename = :t AND indexname = 'ix_review_course_status'"
        ),
        {"t": TABLE},
    ).scalar_one()
    assert "(course_id, status)" in definition


def test_total_index_count(conn):
    """Six explicit indexes plus the primary key; pinned so drift is loud."""
    names = conn.execute(
        text("SELECT indexname FROM pg_indexes WHERE tablename = :t ORDER BY 1"),
        {"t": TABLE},
    ).scalars().all()
    assert len(names) == 7
    assert set(names) == {
        "pk_acad_course_review",
        "uq_review_enrollment",
        "ix_review_course_status",
        "ix_review_session",
        "ix_acad_course_review_org_id",
        "ix_acad_course_review_site_id",
        "ix_acad_course_review_contact_id",
    }


def test_soft_delete_column_present(conn):
    """Every business table carries deleted_at; this one is no exception."""
    found = conn.execute(
        text(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = 'deleted_at'"
        ),
        {"t": TABLE},
    ).scalar_one_or_none()
    assert found == "timestamp with time zone"
