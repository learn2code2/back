"""Who studies what, and how far each student got.

Progress is one row per student and artifact; subject-level data lives in `enrollments`.
Topic and subject progress is calculated (completed artifacts / total), never stored.
"""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import Timestamp, created_at_field, jsonb_field, one_of, updated_at_field

PROGRESS_STATUSES = ("in_progress", "completed")


class Enrollment(SQLModel, table=True):
    __tablename__ = "enrollments"

    user_id: str = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    subject_id: str = Field(
        foreign_key="subjects.id", primary_key=True, ondelete="CASCADE", index=True
    )
    last_artifact_id: str | None = Field(
        default=None, foreign_key="artifacts.id", ondelete="SET NULL"
    )
    last_seen_at: datetime | None = Field(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()


class Progress(SQLModel, table=True):
    """No row = not started. `state` is where the student left off: {"screen", "step"}."""

    __tablename__ = "progress"
    __table_args__ = (
        sa.CheckConstraint(one_of("status", PROGRESS_STATUSES), name="ck_progress_status"),
    )

    user_id: str = Field(foreign_key="users.id", primary_key=True, ondelete="CASCADE")
    # Indexed for the teacher's dashboard ("who finished this artifact").
    artifact_id: str = Field(
        foreign_key="artifacts.id", primary_key=True, ondelete="CASCADE", index=True
    )
    status: str = Field(default="in_progress", sa_column_kwargs={"server_default": "in_progress"})
    attempts: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    state: dict[str, Any] | None = jsonb_field()
    completed_at: datetime | None = Field(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()
