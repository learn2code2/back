"""Teacher ↔ student chat: one conversation per student and subject (docs/ACTIVITY_AND_CHAT.md)."""

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import Timestamp, created_at_field, id_field, jsonb_field, one_of

MESSAGE_ORIGINS = ("teacher", "student", "ai_draft")


class Conversation(SQLModel, table=True):
    __tablename__ = "conversations"
    __table_args__ = (
        sa.UniqueConstraint("subject_id", "student_id", name="uq_conversations_subject_student"),
    )

    id: str = id_field("cnv")
    subject_id: str = Field(foreign_key="subjects.id", ondelete="CASCADE", index=True)
    student_id: str = Field(foreign_key="users.id", ondelete="CASCADE")
    last_message_at: datetime | None = Field(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    unread_by_student: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    unread_by_teacher: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    created_at: Timestamp = created_at_field()


class Message(SQLModel, table=True):
    """`origin` ai_draft: written by the AI, reviewed and sent by the teacher."""

    __tablename__ = "messages"
    __table_args__ = (
        sa.CheckConstraint(one_of("origin", MESSAGE_ORIGINS), name="ck_messages_origin"),
    )

    id: str = id_field("msg")
    conversation_id: str = Field(foreign_key="conversations.id", ondelete="CASCADE", index=True)
    author_id: str = Field(foreign_key="users.id", ondelete="CASCADE")
    origin: str
    body: str
    # {"artifact_id", "title"}: "About this level…"
    context: dict[str, Any] | None = jsonb_field()
    created_at: Timestamp = created_at_field()
