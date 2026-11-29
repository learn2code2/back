"""The questions a class fails most, from the `attempt` events. Pure functions, no database.

A question is an interactive object of a level (`choice`, `blank`, `find_bug`, `parsons`…) or one
card of a `deck`. For each one: how many students failed it on their first try, which wrong answers
they gave (in words, taken from the level's document) and which misconception is behind them.
"""

import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel


class WrongAnswer(BaseModel):
    answer: str
    misconception: str | None
    count: int


class StudentRef(BaseModel):
    id: str
    name: str


class QuestionStats(BaseModel):
    artifact_id: str
    artifact_title: str
    topic_id: str
    room_id: str
    object_id: str
    card_id: str | None
    object_type: str
    prompt: str
    students: int  # who answered it at least once
    failed_first: int  # wrong on their first try
    fail_rate: float  # failed_first / students
    still_failing: int  # never got it right
    attempts: int
    wrong_answers: list[WrongAnswer]
    misconceptions: list[str]
    failing_students: list[StudentRef]  # wrong on the first try, the ones to notify


def _objects(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        o["id"]: o for s in document.get("screens", []) for o in s.get("objects", []) if "id" in o
    }


def _card(obj: dict[str, Any], card_id: str | None) -> dict[str, Any] | None:
    return next((c for c in obj.get("cards", []) if c.get("id") == card_id), None)


def _prompt(obj: dict[str, Any] | None, card: dict[str, Any] | None) -> str:
    if card is not None:
        return str(card.get("front", ""))
    if obj is None:
        return ""
    return str(obj.get("prompt") or obj.get("label") or obj.get("type", ""))


def _option_text(options: list[dict[str, Any]], option_id: Any) -> str | None:
    return next((str(o.get("text")) for o in options if o.get("id") == option_id), None)


def answer_label(obj: dict[str, Any] | None, card: dict[str, Any] | None, answer: Any) -> str:
    """The student's answer in words: the option's text, the line, what they typed…"""
    if card is not None and isinstance(answer, dict):
        return _option_text(card.get("options", []), answer.get("option")) or "?"
    if obj is not None and obj.get("type") == "choice":
        ids = answer if isinstance(answer, list) else [answer]
        texts = [_option_text(obj.get("options", []), i) or str(i) for i in ids]
        return " + ".join(texts)
    if isinstance(answer, dict) and "line" in answer:
        return f"línea {answer['line']}"
    if isinstance(answer, dict) and "fix" in answer:
        return str(answer["fix"])
    if isinstance(answer, str):
        return answer
    if obj is not None and obj.get("type") == "parsons":
        return "orden incorrecto"
    text = json.dumps(answer, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + "…"


def most_failed(
    events: Iterable[dict[str, Any]],
    artifacts: dict[str, dict[str, Any]],
    names: dict[str, str],
    limit: int = 20,
) -> list[QuestionStats]:
    """`events`: attempts in chronological order. `artifacts`: id → {title, topic_id, room_id,
    document}. Questions nobody failed are left out; the most failed come first."""
    by_question: dict[tuple[str, str, str | None], dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for e in events:
        if e["type"] != "attempt" or e["artifact_id"] not in artifacts or not e.get("object_id"):
            continue
        answer = e.get("answer")
        card_id = answer.get("card") if isinstance(answer, dict) else None
        by_question[(e["artifact_id"], e["object_id"], card_id)][e["user_id"]].append(e)

    result = []
    for (artifact_id, object_id, card_id), per_student in by_question.items():
        artifact = artifacts[artifact_id]
        obj = _objects(artifact["document"]).get(object_id)
        card = _card(obj, card_id) if obj is not None and card_id else None
        failing = [uid for uid, tries in per_student.items() if tries[0].get("correct") is False]
        if not failing:
            continue
        wrong: Counter[tuple[str, str | None]] = Counter()
        for tries in per_student.values():
            for t in tries:
                if t.get("correct") is False:
                    wrong[(answer_label(obj, card, t.get("answer")), t.get("misconception"))] += 1
        misconceptions = Counter(m for (_, m), n in wrong.items() for _ in range(n) if m)
        result.append(
            QuestionStats(
                artifact_id=artifact_id,
                artifact_title=artifact["title"],
                topic_id=artifact["topic_id"],
                room_id=artifact["room_id"],
                object_id=object_id,
                card_id=card_id,
                object_type=str(obj.get("type", "")) if obj else "",
                prompt=_prompt(obj, card),
                students=len(per_student),
                failed_first=len(failing),
                fail_rate=round(len(failing) / len(per_student), 2),
                still_failing=sum(
                    1
                    for tries in per_student.values()
                    if not any(t.get("correct") is True for t in tries)
                ),
                attempts=sum(len(t) for t in per_student.values()),
                wrong_answers=[
                    WrongAnswer(answer=a, misconception=m, count=n)
                    for (a, m), n in wrong.most_common(5)
                ],
                misconceptions=[m for m, _ in misconceptions.most_common()],
                failing_students=sorted(
                    (StudentRef(id=uid, name=names.get(uid, uid)) for uid in failing),
                    key=lambda s: s.name,
                ),
            )
        )
    result.sort(key=lambda q: (-q.fail_rate, -q.failed_first, q.room_id, q.object_id))
    return result[:limit]
