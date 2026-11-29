"""Subjects: the teacher's list, creation and edits, the student's list and joining by code.

`GET /subjects/{id}` is the whole map: topics and artifacts (without documents) and, for
each artifact, the user's progress and whether it is locked for them.
"""

import secrets

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import case, func, null
from sqlmodel import Session, select

from app.deps import CurrentUser, SessionDep, Student, Teacher
from app.models import Artifact, Enrollment, Progress, Subject, Topic
from app.routes.content import ArtifactBase, TopicOut, topic_out
from app.world import (
    check_member,
    check_owner,
    get_subject,
    locked_artifacts,
    subject_artifacts,
    subject_prerequisites,
    subject_progress,
    subject_topics,
)

router = APIRouter(tags=["subjects"])

CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_CHARS = CODE_LETTERS + "23456789"


class SubjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class SubjectPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)


class JoinIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)


class SubjectSummary(BaseModel):
    id: str
    title: str
    description: str
    join_code: str | None  # only for the subject's teacher
    topic_count: int
    artifact_count: int
    completed_count: int | None  # only for students


class ProgressSummary(BaseModel):
    status: str
    attempts: int


class ArtifactNode(ArtifactBase):
    progress: ProgressSummary | None  # the user's own; null if not started
    locked: bool  # a prerequisite is not completed; never for the subject's teacher


class TopicNode(TopicOut):
    artifacts: list[ArtifactNode]


class SubjectDetail(BaseModel):
    id: str
    teacher_id: str
    title: str
    description: str
    join_code: str | None  # only for the subject's teacher
    topics: list[TopicNode]


def new_join_code(session: Session) -> str:
    """Short, readable and unique, e.g. `KQT-4M7`."""
    while True:
        code = "".join(secrets.choice(CODE_LETTERS) for _ in range(3)) + "-"
        code += "".join(secrets.choice(CODE_CHARS) for _ in range(3))
        if session.exec(select(Subject.id).where(Subject.join_code == code)).first() is None:
            return code


def normalize_code(code: str) -> str:
    code = code.strip().upper().replace(" ", "")
    if len(code) == 6 and "-" not in code:
        code = f"{code[:3]}-{code[3:]}"
    return code


def summaries(
    session: Session, subject_ids: list[str], student_id: str | None
) -> list[SubjectSummary]:
    """Topic and artifact counts per subject, plus completed artifacts for a student."""
    if not subject_ids:
        return []
    completed = func.count(case((Progress.status == "completed", 1))) if student_id else null()
    query = (
        select(
            Subject,
            func.count(func.distinct(Topic.id)),
            func.count(func.distinct(Artifact.id)),
            completed,
        )
        .join(Topic, Topic.subject_id == Subject.id, isouter=True)
        .join(Artifact, Artifact.topic_id == Topic.id, isouter=True)
        .where(Subject.id.in_(subject_ids))
        .group_by(Subject.id)
        .order_by(Subject.created_at.desc())
    )
    if student_id:
        query = query.join(
            Progress,
            (Progress.artifact_id == Artifact.id) & (Progress.user_id == student_id),
            isouter=True,
        )
    rows = session.exec(query).all()
    return [
        SubjectSummary(
            id=subject.id,
            title=subject.title,
            description=subject.description,
            join_code=None if student_id else subject.join_code,
            topic_count=topics,
            artifact_count=artifacts,
            completed_count=done,
        )
        for subject, topics, artifacts, done in rows
    ]


@router.get("/subjects")
def list_subjects(user: CurrentUser, session: SessionDep) -> list[SubjectSummary]:
    if user.role == "teacher":
        ids = session.exec(select(Subject.id).where(Subject.teacher_id == user.id)).all()
        return summaries(session, list(ids), None)
    if user.role == "student":
        ids = session.exec(select(Enrollment.subject_id).where(Enrollment.user_id == user.id)).all()
        return summaries(session, list(ids), user.id)
    raise HTTPException(status.HTTP_403_FORBIDDEN, "role_required")


@router.post("/subjects", status_code=status.HTTP_201_CREATED)
def create_subject(body: SubjectIn, user: Teacher, session: SessionDep) -> SubjectSummary:
    subject = Subject(
        teacher_id=user.id,
        title=body.title.strip(),
        description=body.description.strip(),
        join_code=new_join_code(session),
    )
    session.add(subject)
    session.commit()
    return summaries(session, [subject.id], None)[0]


@router.post("/subjects/join")
def join_subject(
    body: JoinIn, user: Student, session: SessionDep, response: Response
) -> SubjectSummary:
    subject = session.exec(
        select(Subject).where(Subject.join_code == normalize_code(body.code))
    ).first()
    if subject is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "subject_not_found")
    if session.get(Enrollment, (user.id, subject.id)) is None:
        session.add(Enrollment(user_id=user.id, subject_id=subject.id))
        session.commit()
        response.status_code = status.HTTP_201_CREATED
    return summaries(session, [subject.id], user.id)[0]


@router.get("/subjects/{subject_id}")
def read_subject(subject_id: str, user: CurrentUser, session: SessionDep) -> SubjectDetail:
    """For the subject's teacher or an enrolled student. Topics and artifacts by position."""
    subject = get_subject(session, subject_id)
    check_member(session, user, subject)
    is_teacher = subject.teacher_id == user.id
    prerequisites = subject_prerequisites(session, subject_id)
    progress = {p.artifact_id: p for p in subject_progress(session, subject_id, user.id)}
    completed = {i for i, p in progress.items() if p.status == "completed"}
    locked = set() if is_teacher else locked_artifacts(prerequisites, completed)
    artifacts = subject_artifacts(session, subject_id)

    def node(artifact: Artifact) -> ArtifactNode:
        own = progress.get(artifact.id)
        return ArtifactNode(
            **artifact.model_dump(include=set(ArtifactBase.model_fields) - {"prerequisite_ids"}),
            prerequisite_ids=prerequisites.get(artifact.id, []),
            progress=None
            if own is None
            else ProgressSummary(status=own.status, attempts=own.attempts),
            locked=artifact.id in locked,
        )

    return SubjectDetail(
        id=subject.id,
        teacher_id=subject.teacher_id,
        title=subject.title,
        description=subject.description,
        join_code=subject.join_code if is_teacher else None,
        topics=[
            TopicNode(
                **topic_out(topic).model_dump(),
                artifacts=[node(a) for a in artifacts if a.topic_id == topic.id],
            )
            for topic in subject_topics(session, subject_id)
        ],
    )


@router.patch("/subjects/{subject_id}")
def update_subject(
    subject_id: str, body: SubjectPatch, user: Teacher, session: SessionDep
) -> SubjectSummary:
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    if body.title is not None:
        subject.title = body.title.strip()
    if body.description is not None:
        subject.description = body.description.strip()
    session.add(subject)
    session.commit()
    return summaries(session, [subject.id], None)[0]


@router.delete("/subjects/{subject_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_subject(subject_id: str, user: Teacher, session: SessionDep) -> Response:
    """Deletes its topics, artifacts, enrollments and progress too."""
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    session.delete(subject)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
