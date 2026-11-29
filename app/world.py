"""Rules shared by the content routes, the world routes and the seed.

Access (who can see or edit a subject), the minimal document check, prerequisites
(same subject, no cycles), positions (1-based, compact) and the lock rule of the world map.
"""

from collections import defaultdict
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import Session, select

from app.models import Artifact, ArtifactPrerequisite, Enrollment, Progress, Subject, Topic, User
from app.models.content import ARTIFACT_KINDS

DOCUMENT_FORMAT = "classroom-artifact/1"


# Access


def get_subject(session: Session, subject_id: str) -> Subject:
    subject = session.get(Subject, subject_id)
    if subject is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "subject_not_found")
    return subject


def get_topic(session: Session, topic_id: str) -> Topic:
    topic = session.get(Topic, topic_id)
    if topic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "topic_not_found")
    return topic


def get_artifact(session: Session, artifact_id: str) -> Artifact:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "artifact_not_found")
    return artifact


def subject_of_artifact(session: Session, artifact: Artifact) -> Subject:
    return get_subject(session, get_topic(session, artifact.topic_id).subject_id)


def is_enrolled(session: Session, user: User, subject: Subject) -> bool:
    return session.get(Enrollment, (user.id, subject.id)) is not None


def check_member(session: Session, user: User, subject: Subject) -> None:
    """The subject's teacher or an enrolled student."""
    if subject.teacher_id != user.id and not is_enrolled(session, user, subject):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not_a_member")


def check_owner(user: User, subject: Subject) -> None:
    if subject.teacher_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not_subject_teacher")


# Documents


def document_fields(document: dict[str, Any]) -> tuple[str, str]:
    """`title` and `kind` of a document after a minimal check (the editor does the full one)."""

    def invalid(message: str) -> HTTPException:
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"invalid_document: {message}")

    if document.get("format") != DOCUMENT_FORMAT:
        raise invalid(f'format must be "{DOCUMENT_FORMAT}"')
    title = document.get("title")
    if not isinstance(title, str) or not title.strip():
        raise invalid("title must be a non-empty string")
    if document.get("kind") not in ARTIFACT_KINDS:
        raise invalid("kind must be one of " + ", ".join(ARTIFACT_KINDS))
    return title.strip(), document["kind"]


def apply_document(artifact: Artifact, document: dict[str, Any]) -> None:
    artifact.title, artifact.kind = document_fields(document)
    artifact.document = document


def empty_document(title: str, kind: str) -> dict[str, Any]:
    """The smallest valid document, for artifacts created without one."""
    return {"format": DOCUMENT_FORMAT, "title": title, "kind": kind, "screens": []}


def rename_artifact(artifact: Artifact, title: str) -> None:
    """Keeps the column and the document's `title` in sync."""
    artifact.title = title
    artifact.document = {**artifact.document, "title": title}


# Prerequisites


def subject_prerequisites(session: Session, subject_id: str) -> dict[str, list[str]]:
    """artifact id → its prerequisite ids, for every artifact of the subject."""
    rows = session.exec(
        select(ArtifactPrerequisite.artifact_id, ArtifactPrerequisite.prerequisite_id)
        .join(Artifact, Artifact.id == ArtifactPrerequisite.artifact_id)
        .join(Topic, Topic.id == Artifact.topic_id)
        .where(Topic.subject_id == subject_id)
        .order_by(ArtifactPrerequisite.prerequisite_id)
    ).all()
    edges: dict[str, list[str]] = defaultdict(list)
    for artifact_id, prerequisite_id in rows:
        edges[artifact_id].append(prerequisite_id)
    return edges


def set_prerequisites(
    session: Session, artifact: Artifact, subject_id: str, prerequisite_ids: list[str]
) -> None:
    """Replace the artifact's prerequisites; all in the same subject and without cycles."""
    wanted = list(dict.fromkeys(prerequisite_ids))
    if artifact.id in wanted:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "prerequisite_cycle")
    subjects = dict(
        session.exec(
            select(Artifact.id, Topic.subject_id)
            .join(Topic, Topic.id == Artifact.topic_id)
            .where(Artifact.id.in_(wanted))
        ).all()
    )
    if len(subjects) != len(wanted):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "prerequisite_not_found")
    if any(s != subject_id for s in subjects.values()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "prerequisite_other_subject")

    edges = subject_prerequisites(session, subject_id)
    edges[artifact.id] = wanted
    seen: set[str] = set()
    pending = list(wanted)
    while pending:
        current = pending.pop()
        if current == artifact.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "prerequisite_cycle")
        if current not in seen:
            seen.add(current)
            pending.extend(edges.get(current, []))

    rows = session.exec(
        select(ArtifactPrerequisite).where(ArtifactPrerequisite.artifact_id == artifact.id)
    ).all()
    for row in rows:
        if row.prerequisite_id not in wanted:
            session.delete(row)
    existing = {row.prerequisite_id for row in rows}
    for prerequisite_id in wanted:
        if prerequisite_id not in existing:
            session.add(
                ArtifactPrerequisite(artifact_id=artifact.id, prerequisite_id=prerequisite_id)
            )


def prerequisite_ids(session: Session, artifact_id: str) -> list[str]:
    return list(
        session.exec(
            select(ArtifactPrerequisite.prerequisite_id)
            .where(ArtifactPrerequisite.artifact_id == artifact_id)
            .order_by(ArtifactPrerequisite.prerequisite_id)
        ).all()
    )


# Positions (1-based, no gaps; the unique constraints are deferred to the commit)


def subject_topics(session: Session, subject_id: str) -> list[Topic]:
    return list(
        session.exec(
            select(Topic).where(Topic.subject_id == subject_id).order_by(Topic.position)
        ).all()
    )


def topic_artifacts(session: Session, topic_id: str) -> list[Artifact]:
    return list(
        session.exec(
            select(Artifact).where(Artifact.topic_id == topic_id).order_by(Artifact.position)
        ).all()
    )


def compact(rows: list[Topic] | list[Artifact]) -> None:
    for position, row in enumerate(rows, 1):
        row.position = position


def place(rows: list[Topic] | list[Artifact], row: Topic | Artifact, position: int | None) -> None:
    """Put `row` at `position` among `rows` (clamped to 1..n; None: last) and compact them."""
    others = [r for r in rows if r.id != row.id]
    index = len(others) if position is None else min(max(position, 1), len(others) + 1) - 1
    others.insert(index, row)
    compact(others)


# World


def subject_artifacts(session: Session, subject_id: str) -> list[Artifact]:
    return list(
        session.exec(
            select(Artifact)
            .join(Topic, Topic.id == Artifact.topic_id)
            .where(Topic.subject_id == subject_id)
            .order_by(Topic.position, Artifact.position)
        ).all()
    )


def subject_progress(session: Session, subject_id: str, user_id: str) -> list[Progress]:
    return list(
        session.exec(
            select(Progress)
            .join(Artifact, Artifact.id == Progress.artifact_id)
            .join(Topic, Topic.id == Artifact.topic_id)
            .where(Topic.subject_id == subject_id, Progress.user_id == user_id)
            .order_by(Topic.position, Artifact.position)
        ).all()
    )


def completed_ids(session: Session, subject_id: str, user_id: str) -> set[str]:
    return {
        p.artifact_id
        for p in subject_progress(session, subject_id, user_id)
        if p.status == "completed"
    }


def locked_artifacts(prerequisites: dict[str, list[str]], completed: set[str]) -> set[str]:
    """Same rule as the front: locked while any prerequisite is not completed.

    Topics and positions never lock anything; the subject's teacher is never locked.
    """
    return {
        artifact_id
        for artifact_id, required in prerequisites.items()
        if any(p not in completed for p in required)
    }


def is_locked(session: Session, user: User, subject: Subject, artifact: Artifact) -> bool:
    if subject.teacher_id == user.id:
        return False
    completed = completed_ids(session, subject.id, user.id)
    return any(p not in completed for p in prerequisite_ids(session, artifact.id))
