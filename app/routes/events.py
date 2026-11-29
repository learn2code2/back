"""Student activity inside the levels and the teacher's view of the most failed questions.

The game forwards the player's events (ARTIFACT_SPEC.md §6) in batches; teachers' own plays are
not stored. docs/ACTIVITY_AND_CHAT.md, table `events`.
"""

from typing import Any, Literal

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from app.deps import CurrentUser, SessionDep, Teacher
from app.models import Artifact, Enrollment, Event, Topic, User
from app.services.questions import QuestionStats, most_failed
from app.world import check_member, check_owner, get_artifact, get_subject, subject_of_artifact

router = APIRouter(tags=["events"])


class EventIn(BaseModel):
    type: Literal["attempt", "hint_request", "self_assessment"]
    object: str | None = Field(default=None, max_length=100)
    correct: bool | None = None
    answer: Any = None
    misconception: str | None = Field(default=None, max_length=100)
    data: dict[str, Any] | None = None


class EventsIn(BaseModel):
    events: list[EventIn] = Field(min_length=1, max_length=50)


@router.post("/artifacts/{artifact_id}/events", status_code=status.HTTP_204_NO_CONTENT)
def record_events(artifact_id: str, body: EventsIn, user: CurrentUser, session: SessionDep) -> None:
    artifact = get_artifact(session, artifact_id)
    subject = subject_of_artifact(session, artifact)
    check_member(session, user, subject)
    if user.id == subject.teacher_id:
        return  # the teacher trying out a level is not class data
    for e in body.events:
        session.add(
            Event(
                user_id=user.id,
                subject_id=subject.id,
                artifact_id=artifact.id,
                object_id=e.object,
                type=e.type,
                correct=e.correct,
                answer=e.answer,
                misconception=e.misconception,
                data=e.data,
            )
        )
    session.commit()


@router.get("/subjects/{subject_id}/questions")
def failed_questions(
    subject_id: str, user: Teacher, session: SessionDep, limit: int = 20
) -> list[QuestionStats]:
    """The questions the enrolled students fail most on their first try."""
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    artifacts: dict[str, dict[str, Any]] = {}
    topics = session.exec(
        select(Topic).where(Topic.subject_id == subject.id).order_by(col(Topic.position))
    )
    for t_index, topic in enumerate(topics, start=1):
        rows = session.exec(
            select(Artifact).where(Artifact.topic_id == topic.id).order_by(col(Artifact.position))
        )
        for a_index, artifact in enumerate(rows, start=1):
            artifacts[artifact.id] = {
                "title": artifact.title,
                "topic_id": topic.id,
                "room_id": f"{t_index}-{a_index}",
                "document": artifact.document,
            }
    names = {
        u.id: u.name
        for u in session.exec(
            select(User)
            .join(Enrollment, col(Enrollment.user_id) == col(User.id))
            .where(Enrollment.subject_id == subject.id)
        )
    }
    events = session.exec(
        select(Event)
        .where(
            Event.subject_id == subject.id,
            Event.type == "attempt",
            col(Event.user_id).in_(list(names)),
        )
        .order_by(col(Event.created_at), col(Event.id))
    )
    return most_failed(
        (e.model_dump() for e in events), artifacts, names, limit=max(1, min(limit, 50))
    )
