"""The teacher's editor: topics (the islands of the map) and artifacts of their own subjects.

Positions are 1-based and without gaps: rows go last unless a `position` is given, and
moving or deleting compacts the rest. Students only read artifacts, never a locked one.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.deps import CurrentUser, SessionDep, Teacher
from app.models import Artifact, Progress, Topic
from app.world import (
    apply_document,
    check_member,
    check_owner,
    compact,
    empty_document,
    get_artifact,
    get_subject,
    get_topic,
    is_locked,
    place,
    prerequisite_ids,
    rename_artifact,
    set_prerequisites,
    subject_of_artifact,
    subject_topics,
    topic_artifacts,
)

router = APIRouter(tags=["content"])


class TopicIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    position: int | None = Field(default=None, ge=1)  # omitted: last


class TopicPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    position: int | None = Field(default=None, ge=1)


class ArtifactIn(BaseModel):
    """Without `document`, an empty one is made from `title` and `kind`."""

    document: dict[str, Any] | None = None
    title: str = Field(default="Untitled", min_length=1, max_length=200)
    kind: str = Field(default="theory", pattern="^(theory|practice)$")
    position: int | None = Field(default=None, ge=1)  # omitted: last


class DocumentIn(BaseModel):
    document: dict[str, Any]


class ArtifactPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    topic_id: str | None = None  # another topic of the same subject
    position: int | None = Field(default=None, ge=1)  # omitted: same place, or last if moved


class PrerequisitesIn(BaseModel):
    prerequisite_ids: list[str]


class TopicOut(BaseModel):
    id: str
    subject_id: str
    position: int
    title: str
    description: str


class ArtifactBase(BaseModel):
    id: str
    topic_id: str
    position: int
    title: str
    kind: str
    prerequisite_ids: list[str]


class ArtifactOut(ArtifactBase):
    document: dict[str, Any]


class ArtifactProgress(BaseModel):
    status: str
    attempts: int
    state: dict[str, Any] | None


class ArtifactDetail(ArtifactOut):
    progress: ArtifactProgress | None  # the user's own; null if not started


def topic_out(topic: Topic) -> TopicOut:
    return TopicOut.model_validate(topic, from_attributes=True)


def artifact_out(artifact: Artifact, prerequisites: list[str]) -> ArtifactOut:
    return ArtifactOut(
        **artifact.model_dump(include=set(ArtifactOut.model_fields) - {"prerequisite_ids"}),
        prerequisite_ids=prerequisites,
    )


def saved_topic(session: Session, topic: Topic) -> TopicOut:
    session.refresh(topic)
    return topic_out(topic)


def saved_artifact(session: Session, artifact: Artifact) -> ArtifactOut:
    session.refresh(artifact)
    return artifact_out(artifact, prerequisite_ids(session, artifact.id))


def own_topic(session: Session, user: Teacher, topic_id: str) -> Topic:
    topic = get_topic(session, topic_id)
    check_owner(user, get_subject(session, topic.subject_id))
    return topic


def own_artifact(session: Session, user: Teacher, artifact_id: str) -> Artifact:
    artifact = get_artifact(session, artifact_id)
    check_owner(user, subject_of_artifact(session, artifact))
    return artifact


# Topics


@router.post("/subjects/{subject_id}/topics", status_code=status.HTTP_201_CREATED)
def create_topic(subject_id: str, body: TopicIn, user: Teacher, session: SessionDep) -> TopicOut:
    check_owner(user, get_subject(session, subject_id))
    topic = Topic(
        subject_id=subject_id,
        position=0,
        title=body.title.strip(),
        description=body.description.strip(),
    )
    place(subject_topics(session, subject_id), topic, body.position)
    session.add(topic)
    session.commit()
    return saved_topic(session, topic)


@router.patch("/topics/{topic_id}")
def update_topic(topic_id: str, body: TopicPatch, user: Teacher, session: SessionDep) -> TopicOut:
    topic = own_topic(session, user, topic_id)
    if body.title is not None:
        topic.title = body.title.strip()
    if body.description is not None:
        topic.description = body.description.strip()
    if body.position is not None:
        place(subject_topics(session, topic.subject_id), topic, body.position)
    session.add(topic)
    session.commit()
    return saved_topic(session, topic)


@router.delete("/topics/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_topic(topic_id: str, user: Teacher, session: SessionDep) -> Response:
    """Deletes its artifacts too (and their progress and prerequisite links)."""
    topic = own_topic(session, user, topic_id)
    session.delete(topic)
    session.flush()
    compact(subject_topics(session, topic.subject_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Artifacts


@router.post("/topics/{topic_id}/artifacts", status_code=status.HTTP_201_CREATED)
def create_artifact(
    topic_id: str, body: ArtifactIn, user: Teacher, session: SessionDep
) -> ArtifactOut:
    own_topic(session, user, topic_id)
    artifact = Artifact(topic_id=topic_id, position=0)
    apply_document(artifact, body.document or empty_document(body.title.strip(), body.kind))
    place(topic_artifacts(session, topic_id), artifact, body.position)
    session.add(artifact)
    session.commit()
    return saved_artifact(session, artifact)


@router.get("/artifacts/{artifact_id}")
def read_artifact(artifact_id: str, user: CurrentUser, session: SessionDep) -> ArtifactDetail:
    """For the editor and the player: the subject's teacher or an enrolled student."""
    artifact = get_artifact(session, artifact_id)
    subject = subject_of_artifact(session, artifact)
    check_member(session, user, subject)
    if is_locked(session, user, subject, artifact):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "artifact_locked")
    progress = session.get(Progress, (user.id, artifact.id))
    return ArtifactDetail(
        **artifact_out(artifact, prerequisite_ids(session, artifact.id)).model_dump(),
        progress=None if progress is None else progress.model_dump(),
    )


@router.put("/artifacts/{artifact_id}")
def save_artifact(
    artifact_id: str, body: DocumentIn, user: Teacher, session: SessionDep
) -> ArtifactOut:
    """The whole document; `title` and `kind` are copied from it."""
    artifact = own_artifact(session, user, artifact_id)
    apply_document(artifact, body.document)
    session.add(artifact)
    session.commit()
    return saved_artifact(session, artifact)


@router.patch("/artifacts/{artifact_id}")
def update_artifact(
    artifact_id: str, body: ArtifactPatch, user: Teacher, session: SessionDep
) -> ArtifactOut:
    """Rename (the document's title too) or move within its topic or to another one."""
    artifact = own_artifact(session, user, artifact_id)
    if body.title is not None:
        rename_artifact(artifact, body.title.strip())
    source = get_topic(session, artifact.topic_id)
    target = source if body.topic_id is None else get_topic(session, body.topic_id)
    if target.subject_id != source.subject_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "topic_other_subject")
    if target.id != source.id:
        siblings = topic_artifacts(session, target.id)
        compact([a for a in topic_artifacts(session, source.id) if a.id != artifact.id])
        artifact.topic_id = target.id
        place(siblings, artifact, body.position)
    elif body.position is not None:
        place(topic_artifacts(session, source.id), artifact, body.position)
    session.add(artifact)
    session.commit()
    return saved_artifact(session, artifact)


@router.delete("/artifacts/{artifact_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_artifact(artifact_id: str, user: Teacher, session: SessionDep) -> Response:
    """Deletes its progress and prerequisite links too."""
    artifact = own_artifact(session, user, artifact_id)
    session.delete(artifact)
    session.flush()
    compact(topic_artifacts(session, artifact.topic_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/artifacts/{artifact_id}/prerequisites")
def save_prerequisites(
    artifact_id: str, body: PrerequisitesIn, user: Teacher, session: SessionDep
) -> ArtifactOut:
    """Replaces the whole list: same subject (any topic), no cycles."""
    artifact = own_artifact(session, user, artifact_id)
    subject_id = get_topic(session, artifact.topic_id).subject_id
    set_prerequisites(session, artifact, subject_id, body.prerequisite_ids)
    session.commit()
    return saved_artifact(session, artifact)
