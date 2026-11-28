"""ORM models of the academic module."""

from app.models.acad_course_review import (
    MAX_TAGS,
    REVIEW_STATUSES,
    AcadCourseReview,
)

__all__ = ["AcadCourseReview", "MAX_TAGS", "REVIEW_STATUSES"]
