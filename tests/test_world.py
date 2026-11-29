"""The student's world on the demo subject: tree, progress and locks."""

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import Artifact, Enrollment, Subject, Topic, User
from app.seed import seed, seed_demo_subject
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"
SUBJECT = "sub_demo"


def add_user(session: Session, user_id: str, role: str) -> None:
    session.add(User(id=user_id, name=user_id, role=role))
    session.commit()


def complete(client: TestClient, artifact_id: str):
    return client.post(f"/artifacts/{artifact_id}/complete")


def test_tree_for_student(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    tree = client.get(f"/subjects/{SUBJECT}/tree").json()
    assert tree["join_code"] is None
    assert tree["teacher_id"] == TEACHER
    assert [t["id"] for t in tree["topics"]] == ["top_demo1", "top_demo2", "top_demo3"]
    assert [t["position"] for t in tree["topics"]] == [1, 2, 3]
    first = tree["topics"][0]["artifacts"]
    assert [a["id"] for a in first] == ["art_demo11", "art_demo12", "art_demo13"]
    assert [a["position"] for a in first] == [1, 2, 3]
    assert first[0]["kind"] == "theory" and first[1]["kind"] == "practice"
    assert first[0]["title"] == first[0]["document"]["title"]
    assert first[2]["prerequisite_ids"] == ["art_demo11"]
    assert first[0]["prerequisite_ids"] == []
    assert all(len(t["artifacts"]) == 3 for t in tree["topics"])


def test_tree_for_teacher_and_outsiders(client: TestClient, demo: Session) -> None:
    assert client.get(f"/subjects/{SUBJECT}/tree").status_code == 401
    login_as(client, TEACHER)
    assert client.get(f"/subjects/{SUBJECT}/tree").json()["join_code"] == "PRG-4K7"
    assert client.get("/subjects/sub_nope/tree").status_code == 404

    add_user(demo, "usr_otherteacher", "teacher")
    add_user(demo, "usr_outsider", "student")
    for user_id in ("usr_otherteacher", "usr_outsider"):
        login_as(client, user_id)
        response = client.get(f"/subjects/{SUBJECT}/tree")
        assert (response.status_code, response.json()["detail"]) == (403, "not_a_member")
        assert client.get(f"/subjects/{SUBJECT}/progress").status_code == 403
        assert client.get("/artifacts/art_demo11").status_code == 403
        assert complete(client, "art_demo11").status_code == 403


def test_save_progress(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    assert client.get(f"/subjects/{SUBJECT}/progress").json() == []

    url = "/artifacts/art_demo11/progress"
    saved = client.put(url, json={"state": {"screen": 1, "step": 0}}).json()
    assert saved == {
        "artifact_id": "art_demo11",
        "status": "in_progress",
        "attempts": 1,
        "completed_at": None,
        "state": {"screen": 1, "step": 0},
    }
    assert client.put(url, json={"state": {"screen": 2, "step": 3}}).json()["attempts"] == 1
    again = client.put(url, json={"state": None, "new_attempt": True}).json()
    assert (again["attempts"], again["state"]) == (2, None)
    assert client.put(url, json={}).status_code == 422

    [progress] = client.get(f"/subjects/{SUBJECT}/progress").json()
    assert progress["artifact_id"] == "art_demo11"
    enrollment = demo.get(Enrollment, (STUDENT, SUBJECT))
    demo.refresh(enrollment)
    assert enrollment.last_artifact_id == "art_demo11"
    assert enrollment.last_seen_at is not None
    assert client.put("/artifacts/art_nope/progress", json={"state": None}).status_code == 404


def test_complete_with_locks(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    # Island 2 waits for island 1; art_demo13 waits for its prerequisite art_demo11.
    for artifact_id in ("art_demo21", "art_demo13"):
        response = complete(client, artifact_id)
        assert (response.status_code, response.json()["detail"]) == (409, "artifact_locked")
    assert client.put("/artifacts/art_demo21/progress", json={"state": None}).status_code == 409

    done = complete(client, "art_demo11")
    assert done.status_code == 200
    [first] = done.json()
    assert first["status"] == "completed" and first["completed_at"] is not None
    assert first["attempts"] == 1

    # Idempotent, and saving progress afterwards keeps it completed.
    assert complete(client, "art_demo11").json() == done.json()
    kept = client.put("/artifacts/art_demo11/progress", json={"state": {"screen": 0}}).json()
    assert kept["status"] == "completed"

    # Inside an island the order is free.
    assert complete(client, "art_demo13").status_code == 200
    assert complete(client, "art_demo21").status_code == 409
    progress = complete(client, "art_demo12").json()
    assert [p["artifact_id"] for p in progress] == ["art_demo11", "art_demo12", "art_demo13"]

    # Island 1 is complete: island 2 opens, island 3 stays locked.
    assert complete(client, "art_demo23").status_code == 200
    assert complete(client, "art_demo31").status_code == 409
    progress = client.get(f"/subjects/{SUBJECT}/progress").json()
    assert {p["status"] for p in progress} == {"completed"} and len(progress) == 4

    # Other students keep their own progress.
    login_as(client, "usr_demostudent2")
    assert client.get(f"/subjects/{SUBJECT}/progress").json() == []
    assert complete(client, "art_demo23").status_code == 409


def test_empty_topic_counts_as_complete(client: TestClient, demo: Session) -> None:
    login_as(client, TEACHER)
    empty = client.post(f"/subjects/{SUBJECT}/topics", json={"title": "Empty"}).json()
    ids = [empty["id"], "top_demo1", "top_demo2", "top_demo3"]
    assert client.put(f"/subjects/{SUBJECT}/topics/order", json={"ids": ids}).status_code == 200
    login_as(client, STUDENT)
    assert complete(client, "art_demo11").status_code == 200


def test_teacher_previews_without_locks(client: TestClient, demo: Session) -> None:
    login_as(client, TEACHER)
    [progress] = complete(client, "art_demo33").json()
    assert progress["artifact_id"] == "art_demo33"
    assert client.get("/artifacts/art_demo33").json()["title"] == "Simula: ordenación por burbuja"


def test_new_prerequisite_locks_completion(client: TestClient, demo: Session) -> None:
    login_as(client, TEACHER)
    a12 = client.get("/artifacts/art_demo12").json()
    body = {"document": a12["document"], "prerequisite_ids": ["art_demo13"]}
    assert client.put("/artifacts/art_demo12", json=body).status_code == 200
    login_as(client, STUDENT)
    assert client.get(f"/subjects/{SUBJECT}/tree").json()["topics"][0]["artifacts"][1][
        "prerequisite_ids"
    ] == ["art_demo13"]
    assert complete(client, "art_demo12").status_code == 409
    complete(client, "art_demo11")
    complete(client, "art_demo13")
    assert complete(client, "art_demo12").status_code == 200


def test_subject_summary_for_members(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    complete(client, "art_demo11")
    summary = client.get(f"/subjects/{SUBJECT}").json()
    assert summary["join_code"] is None
    assert (summary["topic_count"], summary["artifact_count"], summary["completed_count"]) == (
        3,
        9,
        1,
    )
    login_as(client, TEACHER)
    summary = client.get(f"/subjects/{SUBJECT}").json()
    assert (summary["join_code"], summary["completed_count"]) == ("PRG-4K7", None)
    assert client.get("/subjects/sub_nope").status_code == 404


def test_seed_is_idempotent(session: Session) -> None:
    assert seed(session) == (0, True)
    assert seed(session) == (0, False)
    assert seed_demo_subject(session) is False
    assert len(session.exec(select(Subject)).all()) == 1
    assert len(session.exec(select(Topic)).all()) == 3
    assert len(session.exec(select(Artifact)).all()) == 9
    assert len(session.exec(select(Enrollment)).all()) == 2
    assert session.get(Subject, SUBJECT).join_code == "PRG-4K7"
