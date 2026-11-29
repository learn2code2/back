"""Events from the player and the most failed questions, on the demo subject."""

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import Event
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
ONE = "usr_demostudent1"
TWO = "usr_demostudent2"
SUBJECT = "sub_demo"


def attempt(client: TestClient, artifact: str, option: str, correct: bool, misc: str | None = None):
    event = {"type": "attempt", "object": "q1", "correct": correct, "answer": option}
    return client.post(
        f"/artifacts/{artifact}/events", json={"events": [{**event, "misconception": misc}]}
    )


def test_most_failed_questions(client: TestClient, demo: Session) -> None:
    login_as(client, ONE)
    assert attempt(client, "art_demo11", "b", False, "overwrites-accumulator").status_code == 204
    attempt(client, "art_demo11", "a", True)
    attempt(client, "art_demo12", "a", True)
    login_as(client, TWO)
    attempt(client, "art_demo11", "b", False, "overwrites-accumulator")
    attempt(client, "art_demo11", "c", False, "variable-does-not-change")
    attempt(client, "art_demo12", "b", False, "range-includes-end")
    attempt(client, "art_demo12", "a", True)
    client.post("/artifacts/art_demo11/events", json={"events": [{"type": "hint_request"}]})

    login_as(client, TEACHER)
    attempt(client, "art_demo11", "c", False)  # the teacher trying it out: not stored
    questions = client.get(f"/subjects/{SUBJECT}/questions").json()
    first, second = questions
    assert (first["artifact_id"], first["object_id"], first["room_id"]) == (
        "art_demo11",
        "q1",
        "1-1",
    )
    assert first["prompt"].startswith("¿Cuánto valdrá total")
    assert (first["students"], first["failed_first"], first["fail_rate"]) == (2, 2, 1.0)
    assert first["still_failing"] == 1 and first["attempts"] == 4
    assert first["wrong_answers"][0] == {
        "answer": "7",
        "misconception": "overwrites-accumulator",
        "count": 2,
    }
    assert first["misconceptions"] == ["overwrites-accumulator", "variable-does-not-change"]
    assert [s["id"] for s in first["failing_students"]] == [ONE, TWO]
    assert (second["artifact_id"], second["fail_rate"]) == ("art_demo12", 0.5)
    assert [s["id"] for s in second["failing_students"]] == [TWO]
    assert second["wrong_answers"][0]["answer"] == "1 2 3 4"
    assert len(demo.exec(select(Event)).all()) == 8  # 3 + 4 attempts and a hint; not the teacher


def test_events_access(client: TestClient, demo: Session) -> None:
    assert attempt(client, "art_demo11", "a", True).status_code == 401
    login_as(client, ONE)
    assert client.post("/artifacts/art_demo11/events", json={"events": []}).status_code == 422
    bad = {"events": [{"type": "delete_everything"}]}
    assert client.post("/artifacts/art_demo11/events", json=bad).status_code == 422
    assert attempt(client, "art_nope", "a", True).status_code == 404
    assert client.get(f"/subjects/{SUBJECT}/questions").status_code == 403
    login_as(client, TEACHER)
    assert client.get(f"/subjects/{SUBJECT}/questions").json() == []
