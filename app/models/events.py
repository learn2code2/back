"""What students do inside a level, as the player reports it (ARTIFACT_SPEC.md §6). Append-only."""

from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import Timestamp, created_at_field, jsonb_field, one_of

EVENT_TYPES = ("attempt", "hint_request", "self_assessment")


class Event(SQLModel, table=True):
    __tablename__ = "events"
    __table_args__ = (
        sa.CheckConstraint(one_of("type", EVENT_TYPES), name="ck_events_type"),
        sa.Index("ix_events_subject_created", "subject_id", "created_at"),
        sa.Index("ix_events_user_artifact", "user_id", "artifact_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    user_id: str = Field(foreign_key="users.id", ondelete="CASCADE")
    # Denormalized: every dashboard query filters by subject.
    subject_id: str = Field(foreign_key="subjects.id", ondelete="CASCADE")
    artifact_id: str = Field(foreign_key="artifacts.id", ondelete="CASCADE")
    object_id: str | None = None
    type: str
    correct: bool | None = None
    answer: Any = jsonb_field()
    misconception: str | None = None
    data: dict[str, Any] | None = jsonb_field()
    created_at: Timestamp = created_at_field()
