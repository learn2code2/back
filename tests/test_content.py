"""The teacher's editor: subjects, topics, artifacts, positions, prerequisites and permissions."""

from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import User
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"


def doc(title: str, kind: str = "theory") -> dict[str, Any]:
    return {"format": "classroom-artifact/1", "title": title, "kind": kind, "screens": []}


def add_user(session: Session, user_id: str, role: str) -> None:
    session.add(User(id=user_id, name=user_id, role=role))
    session.commit()


def new_subject(client: TestClient, title: str = "Subject") -> str:
    return client.post("/subjects", json={"title": title}).json()["id"]


def new_topic(client: TestClient, subject_id: str, title: str, **extra: Any) -> dict[str, Any]:
    response = client.post(f"/subjects/{subject_id}/topics", json={"title": title, **extra})
    assert response.status_code == 201, response.json()
    return response.json()


def new_artifact(client: TestClient, topic_id: str, title: str, **extra: Any) -> dict[str, Any]:
    response = client.post(f"/topics/{topic_id}/artifacts", json={"document": doc(title), **extra})
    assert response.status_code == 201, response.json()
    return response.json()


def set_prerequisites(client: TestClient, artifact_id: str, prerequisite_ids: list[str]):
    body = {"prerequisite_ids": prerequisite_ids}
    return client.put(f"/artifacts/{artifact_id}/prerequisites", json=body)


def topic_titles(client: TestClient, subject_id: str) -> list[tuple[str, int]]:
    tree = client.get(f"/subjects/{subject_id}").json()
    return [(t["title"], t["position"]) for t in tree["topics"]]


def artifact_titles(client: TestClient, subject_id: str) -> dict[str, list[str]]:
    tree = client.get(f"/subjects/{subject_id}").json()
    for topic in tree["topics"]:
        assert [a["position"] for a in topic["artifacts"]] == list(
            range(1, len(topic["artifacts"]) + 1)
        )
    return {t["title"]: [a["title"] for a in t["artifacts"]] for t in tree["topics"]}


def test_subject_edit_and_delete(client: TestClient, session: Session) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    patched = client.patch(f"/subjects/{subject_id}", json={"description": " New "}).json()
    assert (patched["title"], patched["description"]) == ("Subject", "New")
    assert client.patch(f"/subjects/{subject_id}", json={"title": ""}).status_code == 422
    topic_id = new_topic(client, subject_id, "T")["id"]
    artifact_id = new_artifact(client, topic_id, "A")["id"]

    assert client.delete(f"/subjects/{subject_id}").status_code == 204
    assert client.get(f"/subjects/{subject_id}").status_code == 404
    assert client.get(f"/artifacts/{artifact_id}").status_code == 404
    assert client.patch(f"/topics/{topic_id}", json={"title": "x"}).status_code == 404
    assert client.get("/subjects").json() == []


def test_subject_tree(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    topic = new_topic(client, subject_id, "T")
    a = new_artifact(client, topic["id"], "A")
    b = new_artifact(client, topic["id"], "B")
    assert set_prerequisites(client, b["id"], [a["id"]]).status_code == 200

    tree = client.get(f"/subjects/{subject_id}").json()
    assert tree["join_code"] is not None and tree["teacher_id"] == TEACHER
    [node] = tree["topics"]
    assert node == {**topic, "artifacts": node["artifacts"]}
    assert node["artifacts"] == [
        {
            "id": a["id"],
            "topic_id": topic["id"],
            "position": 1,
            "title": "A",
            "kind": "theory",
            "prerequisite_ids": [],
            "progress": None,
            "locked": False,
        },
        {
            "id": b["id"],
            "topic_id": topic["id"],
            "position": 2,
            "title": "B",
            "kind": "theory",
            "prerequisite_ids": [a["id"]],
            "progress": None,
            "locked": False,  # the teacher is never locked
        },
    ]


def test_topics_positions(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    t1, t2, t3 = (new_topic(client, subject_id, title) for title in ("One", "Two", "Three"))
    assert [t["position"] for t in (t1, t2, t3)] == [1, 2, 3]
    assert t1["subject_id"] == subject_id

    # Created at a position (clamped to the end) shifts the rest.
    assert new_topic(client, subject_id, "Zero", position=1)["position"] == 1
    assert new_topic(client, subject_id, "Last", position=99)["position"] == 5
    assert topic_titles(client, subject_id) == [
        ("Zero", 1),
        ("One", 2),
        ("Two", 3),
        ("Three", 4),
        ("Last", 5),
    ]
    response = client.post(f"/subjects/{subject_id}/topics", json={"title": "x", "position": 0})
    assert response.status_code == 422

    patched = client.patch(f"/topics/{t2['id']}", json={"title": "Dos", "description": "d"}).json()
    assert (patched["title"], patched["description"], patched["position"]) == ("Dos", "d", 3)

    # Move up, down and past the end.
    assert client.patch(f"/topics/{t3['id']}", json={"position": 1}).json()["position"] == 1
    assert client.patch(f"/topics/{t1['id']}", json={"position": 4}).json()["position"] == 4
    assert client.patch(f"/topics/{t2['id']}", json={"position": 50}).json()["position"] == 5
    assert topic_titles(client, subject_id) == [
        ("Three", 1),
        ("Zero", 2),
        ("One", 3),
        ("Last", 4),
        ("Dos", 5),
    ]

    assert client.delete(f"/topics/{t3['id']}").status_code == 204
    assert topic_titles(client, subject_id) == [("Zero", 1), ("One", 2), ("Last", 3), ("Dos", 4)]
    assert new_topic(client, subject_id, "Four")["position"] == 5
    assert client.patch("/topics/top_nope", json={"title": "x"}).status_code == 404


def test_artifacts_crud_and_positions(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    left = new_topic(client, subject_id, "Left")["id"]
    right = new_topic(client, subject_id, "Right")["id"]
    a, b, c = (new_artifact(client, left, title) for title in "ABC")
    assert [x["position"] for x in (a, b, c)] == [1, 2, 3]
    assert (a["topic_id"], a["kind"], a["prerequisite_ids"]) == (left, "theory", [])

    # Without a document: an empty valid one. With a position: inserted there.
    empty = client.post(f"/topics/{right}/artifacts", json={}).json()
    assert (empty["title"], empty["kind"], empty["position"]) == ("Untitled", "theory", 1)
    assert empty["document"] == doc("Untitled")
    body = {"title": "Quiz", "kind": "practice", "position": 1}
    quiz = client.post(f"/topics/{right}/artifacts", json=body).json()
    assert (quiz["document"]["kind"], quiz["position"]) == ("practice", 1)
    assert client.post(f"/topics/{right}/artifacts", json={"kind": "quiz"}).status_code == 422
    assert artifact_titles(client, subject_id) == {
        "Left": ["A", "B", "C"],
        "Right": ["Quiz", "Untitled"],
    }

    # Rename keeps the document's title in sync.
    renamed = client.patch(f"/artifacts/{empty['id']}", json={"title": " D "}).json()
    assert (renamed["title"], renamed["document"]["title"], renamed["position"]) == ("D", "D", 2)

    # Reorder inside its topic.
    assert client.patch(f"/artifacts/{c['id']}", json={"position": 1}).json()["position"] == 1
    assert artifact_titles(client, subject_id) == {"Left": ["C", "A", "B"], "Right": ["Quiz", "D"]}

    # Move to another topic: at a position, or last when omitted (clamped too).
    moved = client.patch(f"/artifacts/{a['id']}", json={"topic_id": right, "position": 1}).json()
    assert (moved["topic_id"], moved["position"]) == (right, 1)
    client.patch(f"/artifacts/{b['id']}", json={"topic_id": right})
    client.patch(f"/artifacts/{quiz['id']}", json={"topic_id": left, "position": 99})
    assert artifact_titles(client, subject_id) == {
        "Left": ["C", "Quiz"],
        "Right": ["A", "D", "B"],
    }

    other = new_topic(client, new_subject(client, "Other"), "Elsewhere")["id"]
    response = client.patch(f"/artifacts/{a['id']}", json={"topic_id": other})
    assert (response.status_code, response.json()["detail"]) == (422, "topic_other_subject")
    assert client.patch(f"/artifacts/{a['id']}", json={"topic_id": "top_nope"}).status_code == 404

    # PUT saves the whole document; title and kind follow it.
    saved = client.put(f"/artifacts/{a['id']}", json={"document": doc("A2", "practice")}).json()
    assert (saved["title"], saved["kind"], saved["document"]["title"]) == ("A2", "practice", "A2")
    read = client.get(f"/artifacts/{a['id']}").json()
    assert read == {**saved, "progress": None}

    assert client.delete(f"/artifacts/{a['id']}").status_code == 204
    assert client.get(f"/artifacts/{a['id']}").status_code == 404
    assert artifact_titles(client, subject_id) == {"Left": ["C", "Quiz"], "Right": ["D", "B"]}


def test_document_validation(client: TestClient) -> None:
    login_as(client, TEACHER)
    topic_id = new_topic(client, new_subject(client), "T")["id"]
    url = f"/topics/{topic_id}/artifacts"
    cases = {
        "format": {**doc("A"), "format": "other/1"},
        "title": {**doc("A"), "title": "  "},
        "kind": {**doc("A"), "kind": "quiz"},
    }
    for field, document in cases.items():
        response = client.post(url, json={"document": document})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail.startswith("invalid_document: ") and field in detail
    no_title = {k: v for k, v in doc("A").items() if k != "title"}
    assert client.post(url, json={"document": no_title}).status_code == 422
    assert client.post(url, json={"document": "nope"}).status_code == 422

    artifact = new_artifact(client, topic_id, " Trimmed ")
    assert artifact["title"] == "Trimmed"
    response = client.put(f"/artifacts/{artifact['id']}", json={"document": cases["kind"]})
    assert response.status_code == 422
    assert client.put(f"/artifacts/{artifact['id']}", json={}).status_code == 422
    assert client.get(f"/artifacts/{artifact['id']}").json()["kind"] == "theory"


def test_prerequisites(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    t1 = new_topic(client, subject_id, "One")["id"]
    t2 = new_topic(client, subject_id, "Two")["id"]
    a = new_artifact(client, t1, "A")["id"]
    b = new_artifact(client, t1, "B")["id"]
    # Prerequisites may be in another topic of the same subject; duplicates are dropped.
    c = new_artifact(client, t2, "C")["id"]
    assert set_prerequisites(client, b, [a]).json()["prerequisite_ids"] == [a]
    assert sorted(set_prerequisites(client, c, [b, a, b]).json()["prerequisite_ids"]) == sorted(
        [a, b]
    )

    # Itself, direct (a → b → a) and indirect (a → c → b → a) cycles.
    for artifact_id, prerequisites in ((a, [a]), (a, [b]), (a, [c]), (b, [c])):
        response = set_prerequisites(client, artifact_id, prerequisites)
        assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_cycle")
    assert client.get(f"/artifacts/{a}").json()["prerequisite_ids"] == []

    elsewhere = new_artifact(client, new_topic(client, new_subject(client), "T")["id"], "E")["id"]
    response = set_prerequisites(client, a, [elsewhere])
    assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_other_subject")
    response = set_prerequisites(client, a, ["art_nope"])
    assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_not_found")
    assert client.put(f"/artifacts/{a}/prerequisites", json={}).status_code == 422

    # Saving the document never touches them; replacing and clearing work.
    assert client.put(f"/artifacts/{c}", json={"document": doc("C")}).json()[
        "prerequisite_ids"
    ] == sorted([a, b])
    assert set_prerequisites(client, c, [b]).json()["prerequisite_ids"] == [b]
    assert set_prerequisites(client, c, []).json()["prerequisite_ids"] == []
    # Without c → b, b may now depend on c.
    assert set_prerequisites(client, b, [c]).status_code == 200

    # Deleting an artifact drops the links to it.
    assert client.delete(f"/artifacts/{c}").status_code == 204
    assert client.get(f"/artifacts/{b}").json()["prerequisite_ids"] == []


def test_permissions(client: TestClient, session: Session) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    topic_id = new_topic(client, subject_id, "T")["id"]
    artifact_id = new_artifact(client, topic_id, "A")["id"]
    other_id = new_artifact(client, topic_id, "B")["id"]
    owner_only = [
        ("patch", f"/subjects/{subject_id}", {"title": "Mine"}),
        ("delete", f"/subjects/{subject_id}", None),
        ("post", f"/subjects/{subject_id}/topics", {"title": "Mine"}),
        ("patch", f"/topics/{topic_id}", {"title": "Mine"}),
        ("delete", f"/topics/{topic_id}", None),
        ("post", f"/topics/{topic_id}/artifacts", {}),
        ("put", f"/artifacts/{artifact_id}", {"document": doc("Mine")}),
        ("patch", f"/artifacts/{artifact_id}", {"title": "Mine"}),
        ("delete", f"/artifacts/{artifact_id}", None),
        ("put", f"/artifacts/{artifact_id}/prerequisites", {"prerequisite_ids": [other_id]}),
    ]

    def call(method: str, url: str, body: Any):
        return client.request(method, url, json=body)

    client.cookies.clear()
    assert all(call(*route).status_code == 401 for route in owner_only)

    # Another teacher: neither edits nor reads.
    add_user(session, "usr_otherteacher", "teacher")
    login_as(client, "usr_otherteacher")
    for route in owner_only:
        response = call(*route)
        assert (response.status_code, response.json()["detail"]) == (403, "not_subject_teacher")
    for url in (f"/subjects/{subject_id}", f"/artifacts/{artifact_id}"):
        response = client.get(url)
        assert (response.status_code, response.json()["detail"]) == (403, "not_a_member")

    # A student who is not enrolled: neither reads nor edits.
    login_as(client, STUDENT)
    for url in (f"/subjects/{subject_id}", f"/artifacts/{artifact_id}"):
        response = client.get(url)
        assert (response.status_code, response.json()["detail"]) == (403, "not_a_member")
    for route in owner_only:
        response = call(*route)
        assert (response.status_code, response.json()["detail"]) == (403, "teacher_only")

    # Enrolled, the student reads but still cannot edit.
    login_as(client, TEACHER)
    code = client.get(f"/subjects/{subject_id}").json()["join_code"]
    login_as(client, STUDENT)
    assert client.post("/subjects/join", json={"code": code}).status_code == 201
    assert client.get(f"/subjects/{subject_id}").status_code == 200
    assert client.get(f"/artifacts/{artifact_id}").status_code == 200
    assert all(call(*route).status_code == 403 for route in owner_only)

    # Nothing changed.
    login_as(client, TEACHER)
    assert artifact_titles(client, subject_id) == {"T": ["A", "B"]}
    assert client.get(f"/subjects/{subject_id}").json()["title"] == "Subject"
