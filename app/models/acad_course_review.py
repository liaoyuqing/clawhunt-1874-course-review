"""acad_course_review - one row per course evaluation submitted by an enrolled
contact.

Design notes that matter for acceptance:

1. Every score constraint is declared per column, so a rejected write names the
   exact column that broke instead of a generic table-level rule.
2. `enrollment_id` carries a UNIQUE index rather than a model-level check, so
   two concurrent workers cannot both insert a review for one registration.
3. `tags` is JSONB and is capped at five phrases; the type is asserted as well
   as the length so a JSON object cannot slip past a length-only test.
4. `deleted_at` is deliberately left out of the unique index: a hidden review
   still occupies its enrollment, because the business rule is one review per
   registration, not one visible review per registration.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, SmallInteger, String, false, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import AuditColumnsMixin, Base, SoftDeleteMixin, TenantMixin, UUIDPrimaryKeyMixin

TABLE_NAME = "acad_course_review"

#: The three states a review can be in. `pending` is the state a fresh row
#: gets, because moderation happens before a review becomes public.
REVIEW_STATUSES: tuple[str, ...] = ("visible", "hidden", "pending")

#: Preset phrases a reviewer can pick from. The database enforces the count,
#: not the vocabulary - the vocabulary belongs to the submission endpoint.
MAX_TAGS = 5

#: Column length limits, kept as constants so the model and the migration
#: cannot drift apart.
COMMENT_MAX_LENGTH = 300
HIDDEN_REASON_MAX_LENGTH = 100
STAFF_REPLY_MAX_LENGTH = 300
STATUS_MAX_LENGTH = 16


def _score_between(column: str) -> str:
    """Build the CHECK expression for a required 1-5 score column."""
    return f"{column} BETWEEN 1 AND 5"


def _optional_score_between(column: str) -> str:
    """Build the CHECK expression for a nullable 1-5 score column."""
    return f"{column} IS NULL OR {column} BETWEEN 1 AND 5"


class AcadCourseReview(UUIDPrimaryKeyMixin, TenantMixin, AuditColumnsMixin, SoftDeleteMixin, Base):
    """A single course evaluation."""

    __tablename__ = TABLE_NAME

    course_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    # A session is one scheduled delivery of a course; a course can be reviewed
    # without naming a session, hence nullable.
    session_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    # One registration, one review. Enforced by the unique index below.
    enrollment_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)

    rating_overall: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rating_content: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    rating_instructor: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    rating_organization: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    comment: Mapped[str | None] = mapped_column(String(COMMENT_MAX_LENGTH), nullable=True)
    tags: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    # An anonymous review still stores contact_id: staff need it to handle a
    # complaint, while lecturers and other members must not see it. The
    # projection rule lives in the read layer, not here.
    is_anonymous: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )

    status: Mapped[str] = mapped_column(
        String(STATUS_MAX_LENGTH), nullable=False, server_default=text("'pending'")
    )
    hidden_reason: Mapped[str | None] = mapped_column(
        String(HIDDEN_REASON_MAX_LENGTH), nullable=True
    )

    staff_reply: Mapped[str | None] = mapped_column(
        String(STAFF_REPLY_MAX_LENGTH), nullable=True
    )
    replied_by: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        # --- score constraints, one per column -------------------------------
        CheckConstraint(
            _score_between("rating_overall"),
            name="ck_acad_course_review_rating_overall_range",
        ),
        CheckConstraint(
            _optional_score_between("rating_content"),
            name="ck_acad_course_review_rating_content_range",
        ),
        CheckConstraint(
            _optional_score_between("rating_instructor"),
            name="ck_acad_course_review_rating_instructor_range",
        ),
        CheckConstraint(
            _optional_score_between("rating_organization"),
            name="ck_acad_course_review_rating_organization_range",
        ),
        # --- tag cap: NULL passes, a JSON array of at most five passes --------
        CheckConstraint(
            "tags IS NULL OR (jsonb_typeof(tags) = 'array' AND jsonb_array_length(tags) <= 5)",
            name="ck_acad_course_review_tags_max",
        ),
        # --- status vocabulary -------------------------------------------------
        CheckConstraint(
            "status IN ('visible', 'hidden', 'pending')",
            name="ck_acad_course_review_status",
        ),
        # --- indexes -----------------------------------------------------------
        Index("uq_review_enrollment", "enrollment_id", unique=True),
        Index("ix_review_course_status", "course_id", "status"),
        Index("ix_review_session", "session_id"),
        Index("ix_acad_course_review_org_id", "org_id"),
        Index("ix_acad_course_review_site_id", "site_id"),
        Index("ix_acad_course_review_contact_id", "contact_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<AcadCourseReview id={self.id} course={self.course_id}"
            f" enrollment={self.enrollment_id} rating={self.rating_overall}"
            f" status={self.status}>"
        )
