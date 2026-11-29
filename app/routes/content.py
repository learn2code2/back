"""The teacher's editor: topics (the islands of the map) and artifacts of their own subjects.

Positions are 1-based and without gaps: new rows go last and deleting compacts the rest.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.deps import CurrentUser, SessionDep, Teacher
from app.models import Artifact, Topic
from app.world import (
    apply_document,
    check_member,
    check_owner,
    compact,
    get_artifact,
    get_subject,
    get_topic,
    next_position,
    prerequisite_ids,
    reorder,
    set_prerequisites,
    subject_of_artifact,
    subject_topics,
    topic_artifacts,
)

router = APIRouter(tags=["content"])


class TopicIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class TopicPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class OrderIn(BaseModel):
    ids: list[str]


class ArtifactIn(BaseModel):
    document: dict[str, Any]
    prerequisite_ids: list[str] | None = None  # omitted on update: keep the current ones


class ArtifactMove(BaseModel):
    topic_id: str
    position: int | None = Field(default=None, ge=1)  # omitted: last


class TopicOut(BaseModel):
    id: str
    subject_id: str
    position: int
    title: str
    description: str


class ArtifactOut(BaseModel):
    id: str
    topic_id: str
    position: int
    title: str
    kind: str
    document: dict[str, Any]
    prerequisite_ids: list[str]


def topic_out(topic: Topic) -> TopicOut:
    return TopicOut.model_validate(topic, from_attributes=True)


def artifact_out(artifact: Artifact, prerequisites: list[str]) -> ArtifactOut:
    return ArtifactOut(
        **artifact.model_dump(include=set(ArtifactOut.model_fields) - {"prerequisite_ids"}),
        prerequisite_ids=prerequisites,
    )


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
        position=next_position(session, Topic.position, Topic.subject_id, subject_id),
        title=body.title.strip(),
        description=body.description.strip(),
    )
    session.add(topic)
    session.commit()
    session.refresh(topic)
    return topic_out(topic)


@router.patch("/topics/{topic_id}")
def update_topic(topic_id: str, body: TopicPatch, user: Teacher, session: SessionDep) -> TopicOut:
    topic = own_topic(session, user, topic_id)
    if body.title is not None:
        topic.title = body.title.strip()
    if body.description is not None:
        topic.description = body.description.strip()
    session.add(topic)
    session.commit()
    session.refresh(topic)
    return topic_out(topic)


@router.delete("/topics/{topic_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_topic(topic_id: str, user: Teacher, session: SessionDep) -> Response:
    """Deletes its artifacts too (and their progress)."""
    topic = own_topic(session, user, topic_id)
    session.delete(topic)
    session.flush()
    compact(subject_topics(session, topic.subject_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/subjects/{subject_id}/topics/order")
def order_topics(
    subject_id: str, body: OrderIn, user: Teacher, session: SessionDep
) -> list[TopicOut]:
    check_owner(user, get_subject(session, subject_id))
    reorder(subject_topics(session, subject_id), body.ids)
    session.commit()
    return [topic_out(t) for t in subject_topics(session, subject_id)]


# Artifacts


@router.post("/topics/{topic_id}/artifacts", status_code=status.HTTP_201_CREATED)
def create_artifact(
    topic_id: str, body: ArtifactIn, user: Teacher, session: SessionDep
) -> ArtifactOut:
    topic = own_topic(session, user, topic_id)
    artifact = Artifact(
        topic_id=topic_id,
        position=next_position(session, Artifact.position, Artifact.topic_id, topic_id),
    )
    apply_document(artifact, body.document)
    session.add(artifact)
    session.flush()
    set_prerequisites(session, artifact, topic.subject_id, body.prerequisite_ids or [])
    session.commit()
    return saved_artifact(session, artifact)


@router.get("/artifacts/{artifact_id}")
def read_artifact(artifact_id: str, user: CurrentUser, session: SessionDep) -> ArtifactOut:
    """For the editor and the player: the subject's teacher or an enrolled student."""
    artifact = get_artifact(session, artifact_id)
    check_member(session, user, subject_of_artifact(session, artifact))
    return artifact_out(artifact, prerequisite_ids(session, artifact.id))


@router.put("/artifacts/{artifact_id}")
def save_artifact(
    artifact_id: str, body: ArtifactIn, user: Teacher, session: SessionDep
) -> ArtifactOut:
    artifact = own_artifact(session, user, artifact_id)
    apply_document(artifact, body.document)
    session.add(artifact)
    if body.prerequisite_ids is not None:
        subject_id = get_topic(session, artifact.topic_id).subject_id
        set_prerequisites(session, artifact, subject_id, body.prerequisite_ids)
    session.commit()
    return saved_artifact(session, artifact)


@router.patch("/artifacts/{artifact_id}")
def move_artifact(
    artifact_id: str, body: ArtifactMove, user: Teacher, session: SessionDep
) -> ArtifactOut:
    """Move to another topic of the same subject (or within its topic) at `position`."""
    artifact = own_artifact(session, user, artifact_id)
    source = get_topic(session, artifact.topic_id)
    target = get_topic(session, body.topic_id)
    if target.subject_id != source.subject_id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "topic_other_subject")

    siblings = [a for a in topic_artifacts(session, target.id) if a.id != artifact.id]
    position = min(body.position or len(siblings) + 1, len(siblings) + 1)
    siblings.insert(position - 1, artifact)
    if target.id != source.id:
        compact([a for a in topic_artifacts(session, source.id) if a.id != artifact.id])
        artifact.topic_id = target.id
    compact(siblings)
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


@router.put("/topics/{topic_id}/artifacts/order")
def order_artifacts(
    topic_id: str, body: OrderIn, user: Teacher, session: SessionDep
) -> list[ArtifactOut]:
    own_topic(session, user, topic_id)
    reorder(topic_artifacts(session, topic_id), body.ids)
    session.commit()
    return [
        artifact_out(a, prerequisite_ids(session, a.id)) for a in topic_artifacts(session, topic_id)
    ]
