from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import Artifact, Progress, Topic, User
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"


def test_me_requires_login(client: TestClient) -> None:
    assert client.get("/auth/me").status_code == 401


def test_demo_users_and_login(client: TestClient) -> None:
    users = client.get("/users").json()
    assert {u["id"] for u in users} == {TEACHER, STUDENT, "usr_demostudent2"}
    login_as(client, TEACHER)
    assert client.get("/auth/me").json()["role"] == "teacher"


def test_auth0_users_cannot_use_demo_login(client: TestClient, session: Session) -> None:
    session.add(User(id="usr_new", name="New", oauth_provider="auth0", oauth_subject="x"))
    session.commit()
    assert client.post("/auth/demo", json={"user_id": "usr_new"}).status_code == 404
    assert "usr_new" not in {u["id"] for u in client.get("/users").json()}


def test_role_endpoint(client: TestClient, session: Session) -> None:
    session.add(User(id="usr_norole", name="No role"))
    session.commit()
    login_as(client, "usr_norole")
    assert client.get("/subjects").status_code == 403
    assert client.post("/auth/role", json={"role": "admin"}).status_code == 422
    assert client.post("/auth/role", json={"role": "student"}).json()["role"] == "student"
    assert client.post("/auth/role", json={"role": "teacher"}).status_code == 409


def test_teacher_creates_subject_and_student_joins(client: TestClient, session: Session) -> None:
    login_as(client, TEACHER)
    created = client.post("/subjects", json={"title": "Intro to programming"})
    assert created.status_code == 201
    subject = created.json()
    code = subject["join_code"]
    assert len(code) == 7 and code[3] == "-"
    assert [s["id"] for s in client.get("/subjects").json()] == [subject["id"]]

    # Content and progress, to check the student's counts.
    topic = Topic(subject_id=subject["id"], position=1, title="Loops")
    session.add(topic)
    session.flush()
    doc = {"format": "classroom-artifact/1"}
    a1 = Artifact(topic_id=topic.id, position=1, title="A", kind="theory", document=doc)
    a2 = Artifact(topic_id=topic.id, position=2, title="B", kind="practice", document=doc)
    session.add_all([a1, a2])
    session.flush()
    session.add(Progress(user_id=STUDENT, artifact_id=a1.id, status="completed"))
    session.commit()

    login_as(client, STUDENT)
    assert client.post("/subjects", json={"title": "Nope"}).status_code == 403
    assert client.post("/subjects/join", json={"code": "ZZZ-999"}).status_code == 404
    joined = client.post("/subjects/join", json={"code": code.replace("-", "").lower()})
    assert joined.status_code == 201
    assert client.post("/subjects/join", json={"code": code}).status_code == 200

    [mine] = client.get("/subjects").json()
    assert mine["join_code"] is None
    assert (mine["topic_count"], mine["artifact_count"], mine["completed_count"]) == (1, 2, 1)


def test_logout_clears_session(client: TestClient) -> None:
    login_as(client, STUDENT)
    client.get("/auth/logout", follow_redirects=False)
    assert client.get("/auth/me").status_code == 401
