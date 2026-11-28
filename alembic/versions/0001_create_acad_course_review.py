"""create acad_course_review

Revision ID: 0001_acad_course_review
Revises:
Create Date: 2026-11-28

The table is created with its CHECK constraints inline so a single
`alembic upgrade head` on an empty database produces the final shape. The
three indexes are created separately from the table and dropped explicitly in
`downgrade()`, which makes the reverse direction readable instead of relying on
an implicit cascade.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_acad_course_review"
down_revision = None
branch_labels = None
depends_on = None

TABLE_NAME = "acad_course_review"

# Three indexes the ticket names, plus three tenant/lookup indexes that every
# read path on this table needs.
INDEXES = (
    ("uq_review_enrollment", ("enrollment_id",), True),
    ("ix_review_course_status", ("course_id", "status"), False),
    ("ix_review_session", ("session_id",), False),
    ("ix_acad_course_review_org_id", ("org_id",), False),
    ("ix_acad_course_review_site_id", ("site_id",), False),
    ("ix_acad_course_review_contact_id", ("contact_id",), False),
)


def upgrade() -> None:
    op.create_table(
        TABLE_NAME,
        # --- identity and tenancy -------------------------------------------
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        # --- what is being reviewed ------------------------------------------
        sa.Column("course_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("enrollment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("contact_id", postgresql.UUID(as_uuid=True), nullable=False),
        # --- scores -----------------------------------------------------------
        sa.Column("rating_overall", sa.SmallInteger(), nullable=False),
        sa.Column("rating_content", sa.SmallInteger(), nullable=True),
        sa.Column("rating_instructor", sa.SmallInteger(), nullable=True),
        sa.Column("rating_organization", sa.SmallInteger(), nullable=True),
        # --- free text and tags -----------------------------------------------
        sa.Column("comment", sa.String(length=300), nullable=True),
        sa.Column("tags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "is_anonymous",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("hidden_reason", sa.String(length=100), nullable=True),
        # --- staff reply -------------------------------------------------------
        sa.Column("staff_reply", sa.String(length=300), nullable=True),
        sa.Column("replied_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        # --- audit and soft delete ---------------------------------------------
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        # --- score range, one constraint per column ----------------------------
        sa.CheckConstraint(
            "rating_overall BETWEEN 1 AND 5",
            name="ck_acad_course_review_rating_overall_range",
        ),
        sa.CheckConstraint(
            "rating_content IS NULL OR rating_content BETWEEN 1 AND 5",
            name="ck_acad_course_review_rating_content_range",
        ),
        sa.CheckConstraint(
            "rating_instructor IS NULL OR rating_instructor BETWEEN 1 AND 5",
            name="ck_acad_course_review_rating_instructor_range",
        ),
        sa.CheckConstraint(
            "rating_organization IS NULL OR rating_organization BETWEEN 1 AND 5",
            name="ck_acad_course_review_rating_organization_range",
        ),
        # --- tag cap and status vocabulary -------------------------------------
        sa.CheckConstraint(
            "tags IS NULL OR (jsonb_typeof(tags) = 'array' "
            "AND jsonb_array_length(tags) <= 5)",
            name="ck_acad_course_review_tags_max",
        ),
        sa.CheckConstraint(
            "status IN ('visible', 'hidden', 'pending')",
            name="ck_acad_course_review_status",
        ),
    )

    for name, columns, unique in INDEXES:
        op.create_index(name, TABLE_NAME, list(columns), unique=unique)


def downgrade() -> None:
    """Drop the indexes by name, then the table.

    The index drops are explicit rather than left to the table drop: a reader
    of this function can see that a downgrade removes exactly the six objects
    `upgrade()` created, and the acceptance query afterwards finds zero rows
    in both `pg_tables` and `pg_indexes`.
    """
    for name, _columns, _unique in INDEXES:
        op.drop_index(name, table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
