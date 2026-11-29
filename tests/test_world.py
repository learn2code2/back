"""The student's world on the demo subject: the map, progress and locks."""

from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.models import Artifact, ArtifactPrerequisite, Enrollment, Subject, Topic, User
from app.seed import seed, seed_demo_subject
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"
SUBJECT = "sub_demo"
# Seeded prerequisites: 13 ← 11, 21 ← 13, 31 ← 23.


def complete(client: TestClient, artifact_id: str):
    return client.post(f"/artifacts/{artifact_id}/complete")


def nodes(client: TestClient) -> dict[str, dict[str, Any]]:
    tree = client.get(f"/subjects/{SUBJECT}").json()
    return {a["id"]: a for t in tree["topics"] for a in t["artifacts"]}


def locked(client: TestClient) -> set[str]:
    return {i for i, a in nodes(client).items() if a["locked"]}


def test_tree_for_student(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    tree = client.get(f"/subjects/{SUBJECT}").json()
    assert tree["join_code"] is None
    assert tree["teacher_id"] == TEACHER
    assert [t["id"] for t in tree["topics"]] == ["top_demo1", "top_demo2", "top_demo3"]
    assert [t["position"] for t in tree["topics"]] == [1, 2, 3]
    first = tree["topics"][0]["artifacts"]
    assert [a["id"] for a in first] == ["art_demo11", "art_demo12", "art_demo13"]
    assert [a["position"] for a in first] == [1, 2, 3]
    assert first[0]["kind"] == "theory" and first[1]["kind"] == "practice"
    assert all("document" not in a for t in tree["topics"] for a in t["artifacts"])
    assert first[2]["prerequisite_ids"] == ["art_demo11"]
    assert first[0]["prerequisite_ids"] == []
    assert all(len(t["artifacts"]) == 3 for t in tree["topics"])
    assert all(a["progress"] is None for a in nodes(client).values())
    assert locked(client) == {"art_demo13", "art_demo21", "art_demo31"}


def test_tree_for_teacher_and_outsiders(client: TestClient, demo: Session) -> None:
    assert client.get(f"/subjects/{SUBJECT}").status_code == 401
    login_as(client, TEACHER)
    assert client.get(f"/subjects/{SUBJECT}").json()["join_code"] == "PRG-4K7"
    assert locked(client) == set()
    assert client.get("/subjects/sub_nope").status_code == 404

    demo.add(User(id="usr_otherteacher", name="Other", role="teacher"))
    demo.add(User(id="usr_outsider", name="Outsider", role="student"))
    demo.commit()
    for user_id in ("usr_otherteacher", "usr_outsider"):
        login_as(client, user_id)
        response = client.get(f"/subjects/{SUBJECT}")
        assert (response.status_code, response.json()["detail"]) == (403, "not_a_member")
        assert client.get(f"/subjects/{SUBJECT}/progress").status_code == 403
        assert client.get("/artifacts/art_demo11").status_code == 403
        assert client.put("/artifacts/art_demo11/progress", json={"state": None}).status_code == 403
        assert complete(client, "art_demo11").status_code == 403


def test_progress_and_locked_in_tree(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    client.put("/artifacts/art_demo12/progress", json={"state": {"screen": 1}})
    complete(client, "art_demo11")
    tree = nodes(client)
    assert tree["art_demo11"]["progress"] == {"status": "completed", "attempts": 1}
    assert tree["art_demo12"]["progress"] == {"status": "in_progress", "attempts": 1}
    assert tree["art_demo13"]["progress"] is None
    # art_demo13 opens; island 2's first artifact still waits for it.
    assert locked(client) == {"art_demo21", "art_demo31"}

    # Other students keep their own progress and locks.
    login_as(client, "usr_demostudent2")
    assert locked(client) == {"art_demo13", "art_demo21", "art_demo31"}


def test_read_locked_artifact(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    response = client.get("/artifacts/art_demo13")
    assert (response.status_code, response.json()["detail"]) == (403, "artifact_locked")

    # Topic order never locks: island 2's free artifacts are readable from the start.
    read = client.get("/artifacts/art_demo22").json()
    assert read["document"]["title"] == read["title"]
    assert (read["prerequisite_ids"], read["progress"]) == ([], None)

    client.put("/artifacts/art_demo11/progress", json={"state": {"screen": 2, "step": 1}})
    read = client.get("/artifacts/art_demo11").json()
    assert read["progress"] == {
        "status": "in_progress",
        "attempts": 1,
        "state": {"screen": 2, "step": 1},
    }
    assert client.get("/artifacts/art_demo13").status_code == 403
    complete(client, "art_demo11")
    read = client.get("/artifacts/art_demo13").json()
    assert (read["prerequisite_ids"], read["progress"]) == (["art_demo11"], None)

    # The teacher is never locked.
    login_as(client, TEACHER)
    assert client.get("/artifacts/art_demo31").status_code == 200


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
    for artifact_id in ("art_demo13", "art_demo21"):
        response = complete(client, artifact_id)
        assert (response.status_code, response.json()["detail"]) == (409, "artifact_locked")
    assert client.put("/artifacts/art_demo13/progress", json={"state": None}).status_code == 409

    done = complete(client, "art_demo11")
    assert done.status_code == 200
    [first] = done.json()
    assert first["status"] == "completed" and first["completed_at"] is not None
    assert first["attempts"] == 1

    # Idempotent, and saving progress afterwards keeps it completed.
    assert complete(client, "art_demo11").json() == done.json()
    kept = client.put("/artifacts/art_demo11/progress", json={"state": {"screen": 0}}).json()
    assert kept["status"] == "completed"

    # Only prerequisites lock: later islands are open where nothing is required.
    assert complete(client, "art_demo23").status_code == 200
    assert complete(client, "art_demo31").status_code == 200
    assert complete(client, "art_demo21").status_code == 409
    assert complete(client, "art_demo13").status_code == 200
    progress = complete(client, "art_demo21").json()
    assert [p["artifact_id"] for p in progress] == [
        "art_demo11",
        "art_demo13",
        "art_demo21",
        "art_demo23",
        "art_demo31",
    ]

    login_as(client, "usr_demostudent2")
    assert client.get(f"/subjects/{SUBJECT}/progress").json() == []
    assert complete(client, "art_demo13").status_code == 409


def test_teacher_previews_without_locks(client: TestClient, demo: Session) -> None:
    login_as(client, TEACHER)
    [progress] = complete(client, "art_demo21").json()
    assert progress["artifact_id"] == "art_demo21"
    assert client.get("/artifacts/art_demo33").json()["title"] == "Simula: ordenación por burbuja"


def test_new_prerequisite_locks(client: TestClient, demo: Session) -> None:
    login_as(client, STUDENT)
    assert client.get("/artifacts/art_demo12").status_code == 200
    login_as(client, TEACHER)
    body = {"prerequisite_ids": ["art_demo13"]}
    assert client.put("/artifacts/art_demo12/prerequisites", json=body).status_code == 200
    login_as(client, STUDENT)
    assert nodes(client)["art_demo12"]["prerequisite_ids"] == ["art_demo13"]
    assert client.get("/artifacts/art_demo12").status_code == 403
    assert complete(client, "art_demo12").status_code == 409
    complete(client, "art_demo11")
    complete(client, "art_demo13")
    assert complete(client, "art_demo12").status_code == 200
    assert "art_demo12" not in locked(client)


def test_seed_is_idempotent(session: Session) -> None:
    assert seed(session) == (0, True)
    assert seed(session) == (0, False)
    assert seed_demo_subject(session) is False
    assert len(session.exec(select(Subject)).all()) == 1
    assert len(session.exec(select(Topic)).all()) == 3
    assert len(session.exec(select(Artifact)).all()) == 9
    assert len(session.exec(select(ArtifactPrerequisite)).all()) == 3
    assert len(session.exec(select(Enrollment)).all()) == 2
    assert session.get(Subject, SUBJECT).join_code == "PRG-4K7"
