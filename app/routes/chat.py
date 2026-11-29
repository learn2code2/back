"""Teacher ↔ student chat and the class results, on real data (docs/ACTIVITY_AND_CHAT.md).

A conversation is addressed by (subject, student): the subject's teacher sees every student's,
a student only their own. Clients poll `GET …/messages?after=` every few seconds.
"""

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from app.deps import CurrentUser, SessionDep, Teacher
from app.models import Artifact, Conversation, Enrollment, Message, Progress, Subject, Topic, User
from app.services.class_results import ClassResults, from_progress
from app.world import check_owner, get_subject

router = APIRouter(tags=["chat"])


class MessageOut(BaseModel):
    id: str
    author: Literal["teacher", "student"]
    origin: str
    body: str
    context: dict[str, Any] | None
    created_at: datetime


class ThreadOut(BaseModel):
    student_id: str
    student_name: str
    unread_by_teacher: int
    unread_by_student: int
    messages: list[MessageOut]


class ConversationSummary(BaseModel):
    student_id: str
    student_name: str
    last_message_at: datetime | None
    last_message: str | None
    unread_by_teacher: int


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    origin: Literal["teacher", "student", "ai_draft"] | None = None
    context: dict[str, Any] | None = None


def students_of(session: Session, subject: Subject) -> list[User]:
    """The subject's enrolled students, by name."""
    return list(
        session.exec(
            select(User)
            .join(Enrollment, col(Enrollment.user_id) == col(User.id))
            .where(Enrollment.subject_id == subject.id, User.role == "student")
            .order_by(col(User.name))
        )
    )


def access(session: Session, user: User, subject_id: str, student_id: str) -> tuple[Subject, User]:
    """The subject's teacher, or the student themselves; the student must be enrolled."""
    subject = get_subject(session, subject_id)
    if user.id != subject.teacher_id and user.id != student_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not_your_conversation")
    student = session.get(User, student_id)
    if student is None or session.get(Enrollment, (student_id, subject.id)) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "student_not_found")
    return subject, student


def conversation(session: Session, subject: Subject, student: User) -> Conversation | None:
    return session.exec(
        select(Conversation).where(
            Conversation.subject_id == subject.id, Conversation.student_id == student.id
        )
    ).first()


def as_out(message: Message, student_id: str) -> MessageOut:
    return MessageOut(
        id=message.id,
        author="student" if message.author_id == student_id else "teacher",
        origin=message.origin,
        body=message.body,
        context=message.context,
        created_at=message.created_at,  # type: ignore[arg-type]
    )


@router.get("/subjects/{subject_id}/conversations")
def list_conversations(
    subject_id: str, user: Teacher, session: SessionDep
) -> list[ConversationSummary]:
    """The teacher's inbox: conversations with messages, most recent first."""
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    rows = session.exec(
        select(Conversation, User)
        .join(User, col(User.id) == col(Conversation.student_id))
        .where(
            Conversation.subject_id == subject.id, col(Conversation.last_message_at).is_not(None)
        )
        .order_by(col(Conversation.last_message_at).desc())
    ).all()
    result = []
    for conv, student in rows:
        last = session.exec(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(col(Message.created_at).desc())
        ).first()
        result.append(
            ConversationSummary(
                student_id=student.id,
                student_name=student.name,
                last_message_at=conv.last_message_at,
                last_message=last.body if last else None,
                unread_by_teacher=conv.unread_by_teacher,
            )
        )
    return result


@router.get("/subjects/{subject_id}/students/{student_id}/messages")
def read_messages(
    subject_id: str,
    student_id: str,
    user: CurrentUser,
    session: SessionDep,
    after: datetime | None = None,
) -> ThreadOut:
    subject, student = access(session, user, subject_id, student_id)
    conv = conversation(session, subject, student)
    messages: list[Message] = []
    if conv is not None:
        query = select(Message).where(Message.conversation_id == conv.id)
        if after is not None:
            query = query.where(col(Message.created_at) > after)
        messages = list(session.exec(query.order_by(col(Message.created_at))))
    return ThreadOut(
        student_id=student.id,
        student_name=student.name,
        unread_by_teacher=conv.unread_by_teacher if conv else 0,
        unread_by_student=conv.unread_by_student if conv else 0,
        messages=[as_out(m, student.id) for m in messages],
    )


@router.post("/subjects/{subject_id}/students/{student_id}/messages", status_code=201)
def send_message(
    subject_id: str, student_id: str, body: MessageIn, user: CurrentUser, session: SessionDep
) -> MessageOut:
    subject, student = access(session, user, subject_id, student_id)
    text = body.body.strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "empty_message")
    from_student = user.id == student.id
    origin = "student" if from_student else ("ai_draft" if body.origin == "ai_draft" else "teacher")
    conv = conversation(session, subject, student)
    if conv is None:
        conv = Conversation(subject_id=subject.id, student_id=student.id)
        session.add(conv)
        session.flush()
    message = Message(
        conversation_id=conv.id, author_id=user.id, origin=origin, body=text, context=body.context
    )
    session.add(message)
    conv.last_message_at = datetime.now(UTC)
    if from_student:
        conv.unread_by_teacher += 1
    else:
        conv.unread_by_student += 1
    session.add(conv)
    session.commit()
    session.refresh(message)
    return as_out(message, student.id)


@router.post("/subjects/{subject_id}/students/{student_id}/read", status_code=204)
def mark_read(subject_id: str, student_id: str, user: CurrentUser, session: SessionDep) -> None:
    subject, student = access(session, user, subject_id, student_id)
    conv = conversation(session, subject, student)
    if conv is None:
        return
    if user.id == student.id:
        conv.unread_by_student = 0
    else:
        conv.unread_by_teacher = 0
    session.add(conv)
    session.commit()


@router.get("/subjects/{subject_id}/results")
def class_results(subject_id: str, user: Teacher, session: SessionDep) -> ClassResults:
    """How the real class is doing, from enrollments and progress (no AI)."""
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    topics = list(
        session.exec(
            select(Topic).where(Topic.subject_id == subject.id).order_by(col(Topic.position))
        )
    )
    artifacts: list[dict[str, Any]] = []
    for t_index, topic in enumerate(topics, start=1):
        rows = session.exec(
            select(Artifact).where(Artifact.topic_id == topic.id).order_by(col(Artifact.position))
        )
        for a_index, artifact in enumerate(rows, start=1):
            artifacts.append(
                {"id": artifact.id, "title": artifact.title, "room_id": f"{t_index}-{a_index}"}
            )
    students = students_of(session, subject)
    ids = [s.id for s in students]
    progress = (
        list(
            session.exec(
                select(Progress).where(
                    col(Progress.user_id).in_(ids),
                    col(Progress.artifact_id).in_([a["id"] for a in artifacts]),
                )
            )
        )
        if ids and artifacts
        else []
    )
    last_seen = {
        e.user_id: e.last_seen_at
        for e in session.exec(select(Enrollment).where(Enrollment.subject_id == subject.id))
    }
    return from_progress(
        subject.id,
        [{"id": s.id, "name": s.name} for s in students],
        artifacts,
        progress,
        last_seen,
        datetime.now(UTC),
    )
