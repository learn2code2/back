"""How the class is doing, from the students' events. Pure functions, no AI and no database.

Today they run on the simulated class; once the `events` table exists, `GET /subjects/:id/results`
feeds them the subject's rows (or replaces the hot paths with SQL aggregates with the same output).
The output shape is `ClassResults` in `docs/ACTIVITY_AND_CHAT.md`.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

StudentStatus = Literal["on_track", "struggling", "inactive"]

INACTIVE_AFTER = timedelta(days=3)
STUCK_AFTER_WRONG = 3  # wrong attempts on an artifact they haven't completed
REPEATED_MISCONCEPTION = 3  # same misconception this many times → struggling


class MisconceptionCount(BaseModel):
    id: str
    count: int


class StudentResults(BaseModel):
    id: str
    name: str
    status: StudentStatus
    completed: int
    attempts: int
    wrong: int
    hints: int
    last_activity: datetime | None
    misconceptions: list[MisconceptionCount]
    stuck_on: list[str]


class ArtifactMisconception(BaseModel):
    id: str
    students: int
    count: int


class ArtifactResults(BaseModel):
    id: str
    title: str
    room_id: str | None = None
    started: int
    completed: int
    completion_rate: float
    avg_attempts: float | None
    hints: int
    misconceptions: list[ArtifactMisconception]


class ClassMisconception(BaseModel):
    id: str
    students: int
    share: float
    artifacts: list[str]


class ClassResults(BaseModel):
    subject_id: str
    generated_at: datetime
    students: list[StudentResults]
    artifacts: list[ArtifactResults]
    misconceptions: list[ClassMisconception]


def _when(event: dict[str, Any]) -> datetime:
    value = event["created_at"]
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def compute(
    subject_id: str,
    students: Iterable[dict[str, Any]],
    artifacts: Iterable[dict[str, Any]],
    events: Iterable[dict[str, Any]],
    now: datetime,
) -> ClassResults:
    students = list(students)
    artifacts = list(artifacts)
    by_student: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_student[event["user_id"]].append(event)

    # (student, artifact) → what happened
    started: set[tuple[str, str]] = set()
    completed: set[tuple[str, str]] = set()
    attempts: Counter[tuple[str, str]] = Counter()
    wrong: Counter[tuple[str, str]] = Counter()
    hints: Counter[tuple[str, str]] = Counter()
    misconceptions: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for user_id, user_events in by_student.items():
        for e in user_events:
            key = (user_id, e["artifact_id"])
            started.add(key)
            if e["type"] == "complete":
                completed.add(key)
            elif e["type"] == "attempt":
                attempts[key] += 1
                if e.get("correct") is False:
                    wrong[key] += 1
                    if e.get("misconception"):
                        misconceptions[key][e["misconception"]] += 1
            elif e["type"] == "hint_request":
                hints[key] += 1

    def student_results(student: dict[str, Any]) -> StudentResults:
        sid = student["id"]
        mine = by_student.get(sid, [])
        keys = [k for k in started if k[0] == sid]
        total_attempts = sum(attempts[k] for k in keys)
        total_wrong = sum(wrong[k] for k in keys)
        errors: Counter[str] = Counter()
        for k in keys:
            errors.update(misconceptions[k])
        stuck = sorted(k[1] for k in keys if k not in completed and wrong[k] >= STUCK_AFTER_WRONG)
        last = max((_when(e) for e in mine), default=None)
        if last is None or now - last > INACTIVE_AFTER:
            status: StudentStatus = "inactive"
        elif (
            stuck
            or any(n >= REPEATED_MISCONCEPTION for n in errors.values())
            or (total_attempts >= 4 and total_wrong / total_attempts >= 0.5)
        ):
            status = "struggling"
        else:
            status = "on_track"
        return StudentResults(
            id=sid,
            name=student["name"],
            status=status,
            completed=sum(1 for k in keys if k in completed),
            attempts=total_attempts,
            wrong=total_wrong,
            hints=sum(hints[k] for k in keys),
            last_activity=last,
            misconceptions=[MisconceptionCount(id=m, count=n) for m, n in errors.most_common()],
            stuck_on=stuck,
        )

    def artifact_results(artifact: dict[str, Any]) -> ArtifactResults:
        aid = artifact["id"]
        keys = [k for k in started if k[1] == aid]
        done = [k for k in keys if k in completed]
        per_misconception: dict[str, list[int]] = defaultdict(list)
        for k in keys:
            for m, n in misconceptions[k].items():
                per_misconception[m].append(n)
        return ArtifactResults(
            id=aid,
            title=artifact["title"],
            room_id=artifact.get("room_id"),
            started=len(keys),
            completed=len(done),
            completion_rate=round(len(done) / len(keys), 2) if keys else 0.0,
            avg_attempts=round(sum(attempts[k] for k in done) / len(done), 2) if done else None,
            hints=sum(hints[k] for k in keys),
            misconceptions=sorted(
                (
                    ArtifactMisconception(id=m, students=len(ns), count=sum(ns))
                    for m, ns in per_misconception.items()
                ),
                key=lambda x: (-x.students, -x.count, x.id),
            ),
        )

    class_wide: dict[str, set[str]] = defaultdict(set)
    where: dict[str, set[str]] = defaultdict(set)
    for (user_id, artifact_id), counter in misconceptions.items():
        for m in counter:
            class_wide[m].add(user_id)
            where[m].add(artifact_id)
    order = {a["id"]: i for i, a in enumerate(artifacts)}
    return ClassResults(
        subject_id=subject_id,
        generated_at=now,
        students=[student_results(s) for s in students],
        artifacts=[artifact_results(a) for a in artifacts],
        misconceptions=sorted(
            (
                ClassMisconception(
                    id=m,
                    students=len(us),
                    share=round(len(us) / len(students), 2) if students else 0.0,
                    artifacts=sorted(where[m], key=lambda a: order.get(a, 99)),
                )
                for m, us in class_wide.items()
            ),
            key=lambda x: (-x.students, x.id),
        ),
    )
