"""Subjects → topics → artifacts.

The hierarchy and anything we sort, filter or join on are plain columns.
The artifact's content is one JSONB document (ARTIFACT_SPEC.md) that the player loads whole.
"""

from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import (
    Timestamp,
    created_at_field,
    id_field,
    jsonb_field,
    one_of,
    updated_at_field,
)

ARTIFACT_KINDS = ("theory", "practice")


def position_unique(parent: str, name: str) -> sa.UniqueConstraint:
    # Deferrable so positions can be swapped inside one transaction when reordering.
    return sa.UniqueConstraint(parent, "position", name=name, deferrable=True, initially="DEFERRED")


class Subject(SQLModel, table=True):
    __tablename__ = "subjects"

    id: str = id_field("sub")
    teacher_id: str = Field(foreign_key="users.id", ondelete="CASCADE", index=True)
    title: str
    description: str = Field(default="", sa_column_kwargs={"server_default": ""})
    join_code: str = Field(unique=True)
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()


class Topic(SQLModel, table=True):
    __tablename__ = "topics"
    __table_args__ = (position_unique("subject_id", "uq_topics_subject_position"),)

    id: str = id_field("top")
    subject_id: str = Field(foreign_key="subjects.id", ondelete="CASCADE")
    position: int
    title: str
    description: str = Field(default="", sa_column_kwargs={"server_default": ""})
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()


class Artifact(SQLModel, table=True):
    """`title` and `kind` are copied from `document` on every save: the document wins."""

    __tablename__ = "artifacts"
    __table_args__ = (
        position_unique("topic_id", "uq_artifacts_topic_position"),
        sa.CheckConstraint(one_of("kind", ARTIFACT_KINDS), name="ck_artifacts_kind"),
    )

    id: str = id_field("art")
    topic_id: str = Field(foreign_key="topics.id", ondelete="CASCADE")
    position: int
    title: str
    kind: str
    document: dict[str, Any] = jsonb_field(nullable=False)
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()


class ArtifactPrerequisite(SQLModel, table=True):
    """`artifact_id` stays locked for a student until they complete `prerequisite_id`.

    Both artifacts belong to the same subject (they may be in different topics) and the
    graph has no cycles: the API checks both on save. The API exposes these rows as a
    `prerequisite_ids` list on each artifact.
    """

    __tablename__ = "artifact_prerequisites"
    __table_args__ = (
        sa.CheckConstraint(
            "artifact_id <> prerequisite_id", name="ck_artifact_prerequisites_not_self"
        ),
    )

    artifact_id: str = Field(foreign_key="artifacts.id", primary_key=True, ondelete="CASCADE")
    # Indexed for "what does this artifact unlock".
    prerequisite_id: str = Field(
        foreign_key="artifacts.id", primary_key=True, ondelete="CASCADE", index=True
    )
    created_at: Timestamp = created_at_field()
