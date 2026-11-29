"""Teacher ↔ student chat and the real class results on the demo subject."""

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import User
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"
OTHER = "usr_demostudent2"
SUBJECT = "sub_demo"


def url(student: str = STUDENT, what: str = "messages") -> str:
    return f"/subjects/{SUBJECT}/students/{student}/{what}"


def test_student_and_teacher_talk(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    assert client.get(url()).json()["messages"] == []
    sent = client.post(
        url(), json={"body": " ¿Me ayudas? ", "context": {"artifact_id": "art_demo11"}}
    )
    assert sent.status_code == 201
    assert sent.json()["author"] == "student" and sent.json()["body"] == "¿Me ayudas?"
    # A student can't pretend to be the teacher.
    assert client.post(url(), json={"body": "x", "origin": "teacher"}).json()["origin"] == "student"

    login_as(client, TEACHER)
    inbox = client.get(f"/subjects/{SUBJECT}/conversations").json()
    assert [(c["student_id"], c["unread_by_teacher"]) for c in inbox] == [(STUDENT, 2)]
    thread = client.get(url()).json()
    assert [m["author"] for m in thread["messages"]] == ["student", "student"]
    assert thread["messages"][0]["context"] == {"artifact_id": "art_demo11"}
    first = thread["messages"][0]["created_at"]
    assert len(client.get(url(), params={"after": first}).json()["messages"]) == 1
    assert client.post(url(what="read")).status_code == 204
    assert client.get(f"/subjects/{SUBJECT}/conversations").json()[0]["unread_by_teacher"] == 0
    reply = client.post(url(), json={"body": "Claro", "origin": "ai_draft"}).json()
    assert reply["author"] == "teacher" and reply["origin"] == "ai_draft"

    login_as(client, STUDENT)
    thread = client.get(url()).json()
    assert thread["unread_by_student"] == 1 and thread["messages"][-1]["body"] == "Claro"
    client.post(url(what="read"))
    assert client.get(url()).json()["unread_by_student"] == 0


def test_chat_access(client: TestClient, demo: Session) -> None:
    assert client.get(url()).status_code == 401
    login_as(client, OTHER)
    assert client.get(url()).status_code == 403
    assert client.post(url(), json={"body": "hola"}).status_code == 403
    assert client.get(f"/subjects/{SUBJECT}/conversations").status_code == 403
    login_as(client, TEACHER)
    assert client.get(url("usr_nobody")).status_code == 404
    assert client.post(url(), json={"body": "   "}).status_code == 422
    demo.add(User(id="usr_otherteacher", name="Other", role="teacher"))
    demo.commit()
    login_as(client, "usr_otherteacher")
    assert client.get(url()).status_code == 403
    assert client.get(f"/subjects/{SUBJECT}/results").status_code == 403


def test_results_only_real_enrolled_students(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    client.post("/artifacts/art_demo11/complete")
    for _ in range(3):
        client.put("/artifacts/art_demo12/progress", json={"state": None, "new_attempt": True})

    login_as(client, TEACHER)
    results = client.get(f"/subjects/{SUBJECT}/results").json()
    students = {s["id"]: s for s in results["students"]}
    assert set(students) == {STUDENT, OTHER}
    assert students[STUDENT]["completed"] == 1
    assert students[STUDENT]["stuck_on"] == ["art_demo12"]
    assert students[STUDENT]["status"] == "struggling"
    assert students[OTHER]["status"] == "inactive"
    rooms = {a["id"]: a for a in results["artifacts"]}
    assert rooms["art_demo11"]["room_id"] == "1-1" and rooms["art_demo11"]["completed"] == 1
    assert rooms["art_demo23"]["room_id"] == "2-3"
