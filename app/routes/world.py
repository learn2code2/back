"""The student's world: the subject's map with its content, and their progress.

`attempts` counts how many times the user started an artifact: 1 when the first progress
is saved, +1 each time the player sends `new_attempt` (it restarts the artifact). Saving
progress or completing never moves an artifact back from `completed`.

The subject's teacher can use these routes too (to preview their world) and is never locked.
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlmodel import Session

from app.deps import CurrentUser, SessionDep
from app.models import Artifact, Enrollment, Progress, Subject, User
from app.routes.content import ArtifactOut, TopicOut, artifact_out, topic_out
from app.world import (
    check_member,
    get_artifact,
    get_subject,
    locked_artifacts,
    subject_artifacts,
    subject_of_artifact,
    subject_prerequisites,
    subject_progress,
    subject_topics,
)

router = APIRouter(tags=["world"])


class TopicTree(TopicOut):
    artifacts: list[ArtifactOut]


class SubjectTree(BaseModel):
    id: str
    teacher_id: str
    title: str
    description: str
    join_code: str | None  # only for the subject's teacher
    topics: list[TopicTree]


class ProgressIn(BaseModel):
    state: dict[str, Any] | None  # where the student left off, e.g. {"screen": 2, "step": 1}
    new_attempt: bool = False


class ProgressOut(BaseModel):
    artifact_id: str
    status: str
    attempts: int
    completed_at: datetime | None
    state: dict[str, Any] | None


def progress_list(session: Session, subject_id: str, user: User) -> list[ProgressOut]:
    rows = subject_progress(session, subject_id, user.id)
    return [ProgressOut.model_validate(p, from_attributes=True) for p in rows]


def check_unlocked(session: Session, user: User, subject: Subject, artifact: Artifact) -> None:
    if subject.teacher_id == user.id:
        return
    completed = {
        p.artifact_id
        for p in subject_progress(session, subject.id, user.id)
        if p.status == "completed"
    }
    if artifact.id in locked_artifacts(session, subject.id, completed):
        raise HTTPException(status.HTTP_409_CONFLICT, "artifact_locked")


def touch_enrollment(session: Session, user: User, subject: Subject, artifact: Artifact) -> None:
    enrollment = session.get(Enrollment, (user.id, subject.id))
    if enrollment is not None:
        enrollment.last_artifact_id = artifact.id
        enrollment.last_seen_at = datetime.now(UTC)
        session.add(enrollment)


@router.get("/subjects/{subject_id}/tree")
def subject_tree(subject_id: str, user: CurrentUser, session: SessionDep) -> SubjectTree:
    subject = get_subject(session, subject_id)
    check_member(session, user, subject)
    prerequisites = subject_prerequisites(session, subject_id)
    artifacts = subject_artifacts(session, subject_id)
    return SubjectTree(
        id=subject.id,
        teacher_id=subject.teacher_id,
        title=subject.title,
        description=subject.description,
        join_code=subject.join_code if subject.teacher_id == user.id else None,
        topics=[
            TopicTree(
                **topic_out(topic).model_dump(),
                artifacts=[
                    artifact_out(a, prerequisites.get(a.id, []))
                    for a in artifacts
                    if a.topic_id == topic.id
                ],
            )
            for topic in subject_topics(session, subject_id)
        ],
    )


@router.get("/subjects/{subject_id}/progress")
def my_progress(subject_id: str, user: CurrentUser, session: SessionDep) -> list[ProgressOut]:
    subject = get_subject(session, subject_id)
    check_member(session, user, subject)
    return progress_list(session, subject_id, user)


@router.put("/artifacts/{artifact_id}/progress")
def save_progress(
    artifact_id: str, body: ProgressIn, user: CurrentUser, session: SessionDep
) -> ProgressOut:
    """Where the user left off. Starting an artifact (no progress yet) checks the locks."""
    artifact = get_artifact(session, artifact_id)
    subject = subject_of_artifact(session, artifact)
    check_member(session, user, subject)
    progress = session.get(Progress, (user.id, artifact.id))
    if progress is None:
        check_unlocked(session, user, subject, artifact)
        progress = Progress(user_id=user.id, artifact_id=artifact.id, attempts=1)
    elif body.new_attempt:
        progress.attempts += 1
    progress.state = body.state
    session.add(progress)
    touch_enrollment(session, user, subject, artifact)
    session.commit()
    session.refresh(progress)
    return ProgressOut.model_validate(progress, from_attributes=True)


@router.post("/artifacts/{artifact_id}/complete")
def complete_artifact(
    artifact_id: str, user: CurrentUser, session: SessionDep
) -> list[ProgressOut]:
    """Idempotent. Returns the user's progress in the whole subject (it may unlock more)."""
    artifact = get_artifact(session, artifact_id)
    subject = subject_of_artifact(session, artifact)
    check_member(session, user, subject)
    progress = session.get(Progress, (user.id, artifact.id))
    if progress is None or progress.status != "completed":
        check_unlocked(session, user, subject, artifact)
        if progress is None:
            progress = Progress(user_id=user.id, artifact_id=artifact.id, attempts=1)
        progress.status = "completed"
        progress.completed_at = datetime.now(UTC)
        session.add(progress)
        touch_enrollment(session, user, subject, artifact)
        session.commit()
    return progress_list(session, subject.id, user)
