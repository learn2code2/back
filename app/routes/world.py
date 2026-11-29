"""The student's progress in the world (the subject's map is `GET /subjects/{id}`).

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
from app.world import (
    check_member,
    get_artifact,
    get_subject,
    is_locked,
    subject_of_artifact,
    subject_progress,
)

router = APIRouter(tags=["world"])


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
    if is_locked(session, user, subject, artifact):
        raise HTTPException(status.HTTP_409_CONFLICT, "artifact_locked")


def touch_enrollment(session: Session, user: User, subject: Subject, artifact: Artifact) -> None:
    enrollment = session.get(Enrollment, (user.id, subject.id))
    if enrollment is not None:
        enrollment.last_artifact_id = artifact.id
        enrollment.last_seen_at = datetime.now(UTC)
        session.add(enrollment)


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
