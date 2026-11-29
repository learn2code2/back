"""The teacher's editor: subjects, topics, artifacts, positions and prerequisites."""

from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.models import User
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"


def doc(title: str, kind: str = "theory") -> dict[str, Any]:
    return {"format": "classroom-artifact/1", "title": title, "kind": kind, "screens": []}


def ids(rows: list[dict[str, Any]]) -> list[str]:
    return [r["id"] for r in rows]


def new_subject(client: TestClient, title: str = "Subject") -> str:
    return client.post("/subjects", json={"title": title}).json()["id"]


def new_topic(client: TestClient, subject_id: str, title: str) -> dict[str, Any]:
    response = client.post(f"/subjects/{subject_id}/topics", json={"title": title})
    assert response.status_code == 201
    return response.json()


def new_artifact(client: TestClient, topic_id: str, title: str, **extra: Any) -> dict[str, Any]:
    response = client.post(f"/topics/{topic_id}/artifacts", json={"document": doc(title), **extra})
    assert response.status_code == 201, response.json()
    return response.json()


def topic_artifacts(client: TestClient, subject_id: str) -> dict[str, list[str]]:
    tree = client.get(f"/subjects/{subject_id}/tree").json()
    return {t["title"]: [a["title"] for a in t["artifacts"]] for t in tree["topics"]}


def test_subject_edit_and_delete(client: TestClient, session: Session) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    patched = client.patch(f"/subjects/{subject_id}", json={"description": " New "}).json()
    assert (patched["title"], patched["description"]) == ("Subject", "New")
    assert client.patch(f"/subjects/{subject_id}", json={"title": ""}).status_code == 422
    new_artifact(client, new_topic(client, subject_id, "T")["id"], "A")

    login_as(client, STUDENT)
    response = client.patch(f"/subjects/{subject_id}", json={"title": "Mine"})
    assert (response.status_code, response.json()["detail"]) == (403, "teacher_only")
    session.add(User(id="usr_other", name="Other", role="teacher"))
    session.commit()
    login_as(client, "usr_other")
    response = client.delete(f"/subjects/{subject_id}")
    assert (response.status_code, response.json()["detail"]) == (403, "not_subject_teacher")

    login_as(client, TEACHER)
    assert client.delete(f"/subjects/{subject_id}").status_code == 204
    assert client.get(f"/subjects/{subject_id}").status_code == 404
    assert client.get("/subjects").json() == []


def test_topics_crud_and_order(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    t1, t2, t3 = (new_topic(client, subject_id, title) for title in ("One", "Two", "Three"))
    assert [t["position"] for t in (t1, t2, t3)] == [1, 2, 3]
    assert t1["subject_id"] == subject_id

    patched = client.patch(f"/topics/{t2['id']}", json={"title": "Dos", "description": "d"})
    assert (patched.json()["title"], patched.json()["description"]) == ("Dos", "d")

    url = f"/subjects/{subject_id}/topics/order"
    ordered = client.put(url, json={"ids": [t3["id"], t1["id"], t2["id"]]}).json()
    assert ids(ordered) == [t3["id"], t1["id"], t2["id"]]
    assert [t["position"] for t in ordered] == [1, 2, 3]
    for bad in ([t1["id"], t2["id"]], [t1["id"], t1["id"], t2["id"]], [t1["id"], t2["id"], "x"]):
        response = client.put(url, json={"ids": bad})
        assert (response.status_code, response.json()["detail"]) == (422, "ids_mismatch")

    assert client.delete(f"/topics/{t1['id']}").status_code == 204
    tree = client.get(f"/subjects/{subject_id}/tree").json()
    assert [(t["id"], t["position"]) for t in tree["topics"]] == [(t3["id"], 1), (t2["id"], 2)]
    assert new_topic(client, subject_id, "Four")["position"] == 3
    assert client.patch("/topics/top_nope", json={"title": "x"}).status_code == 404


def test_artifacts_crud_order_and_move(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    left = new_topic(client, subject_id, "Left")["id"]
    right = new_topic(client, subject_id, "Right")["id"]
    a, b, c = (new_artifact(client, left, title) for title in "ABC")
    assert [x["position"] for x in (a, b, c)] == [1, 2, 3]
    assert (a["topic_id"], a["kind"], a["prerequisite_ids"]) == (left, "theory", [])

    url = f"/topics/{left}/artifacts/order"
    ordered = client.put(url, json={"ids": [c["id"], a["id"], b["id"]]}).json()
    assert [(x["title"], x["position"]) for x in ordered] == [("C", 1), ("A", 2), ("B", 3)]
    assert client.put(url, json={"ids": [a["id"]]}).status_code == 422

    d = new_artifact(client, right, "D")
    moved = client.patch(f"/artifacts/{a['id']}", json={"topic_id": right, "position": 1}).json()
    assert (moved["topic_id"], moved["position"]) == (right, 1)
    assert topic_artifacts(client, subject_id) == {"Left": ["C", "B"], "Right": ["A", "D"]}

    # No position: last. A big position is clamped. Moving inside its own topic works too.
    client.patch(f"/artifacts/{c['id']}", json={"topic_id": right})
    client.patch(f"/artifacts/{d['id']}", json={"topic_id": right, "position": 99})
    assert topic_artifacts(client, subject_id) == {"Left": ["B"], "Right": ["A", "C", "D"]}
    client.patch(f"/artifacts/{d['id']}", json={"topic_id": right, "position": 1})
    assert topic_artifacts(client, subject_id) == {"Left": ["B"], "Right": ["D", "A", "C"]}

    other = new_topic(client, new_subject(client, "Other"), "Elsewhere")["id"]
    response = client.patch(f"/artifacts/{d['id']}", json={"topic_id": other})
    assert (response.status_code, response.json()["detail"]) == (422, "topic_other_subject")

    saved = client.put(f"/artifacts/{d['id']}", json={"document": doc("D2", "practice")}).json()
    assert (saved["title"], saved["kind"], saved["document"]["title"]) == ("D2", "practice", "D2")
    assert client.get(f"/artifacts/{d['id']}").json() == saved

    assert client.delete(f"/artifacts/{d['id']}").status_code == 204
    assert client.get(f"/artifacts/{d['id']}").status_code == 404
    tree = client.get(f"/subjects/{subject_id}/tree").json()
    assert [(x["title"], x["position"]) for x in tree["topics"][1]["artifacts"]] == [
        ("A", 1),
        ("C", 2),
    ]

    login_as(client, STUDENT)
    assert client.post(f"/topics/{left}/artifacts", json={"document": doc("X")}).status_code == 403
    assert client.delete(f"/artifacts/{a['id']}").status_code == 403


def test_document_validation(client: TestClient) -> None:
    login_as(client, TEACHER)
    topic_id = new_topic(client, new_subject(client), "T")["id"]
    url = f"/topics/{topic_id}/artifacts"
    cases = {
        "format": {**doc("A"), "format": "other/1"},
        "title": {**doc("A"), "title": "  "},
        "kind": {**doc("A"), "kind": "quiz"},
        "screens": {**doc("A"), "screens": {}},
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
    assert client.get(f"/artifacts/{artifact['id']}").json()["kind"] == "theory"


def test_prerequisites(client: TestClient) -> None:
    login_as(client, TEACHER)
    subject_id = new_subject(client)
    t1 = new_topic(client, subject_id, "One")["id"]
    t2 = new_topic(client, subject_id, "Two")["id"]
    a = new_artifact(client, t1, "A")["id"]
    b = new_artifact(client, t1, "B", prerequisite_ids=[a])
    assert b["prerequisite_ids"] == [a]
    b = b["id"]
    # Prerequisites may be in another topic of the same subject.
    c = new_artifact(client, t2, "C", prerequisite_ids=[b, a, b])
    assert sorted(c["prerequisite_ids"]) == sorted([a, b])
    c = c["id"]

    def save(artifact_id: str, prerequisites: list[str]):
        body = {"document": doc("X"), "prerequisite_ids": prerequisites}
        return client.put(f"/artifacts/{artifact_id}", json=body)

    for artifact_id, prerequisites in ((a, [a]), (a, [b]), (a, [c]), (b, [c])):
        response = save(artifact_id, prerequisites)
        assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_cycle")

    elsewhere = new_artifact(client, new_topic(client, new_subject(client), "T")["id"], "E")["id"]
    response = save(a, [elsewhere])
    assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_other_subject")
    body = {"document": doc("Y"), "prerequisite_ids": ["art_nope"]}
    response = client.post(f"/topics/{t1}/artifacts", json=body)
    assert (response.status_code, response.json()["detail"]) == (422, "prerequisite_not_found")

    # Omitted keeps them; an empty list clears them; replacing works.
    assert client.put(f"/artifacts/{c}", json={"document": doc("C")}).json()[
        "prerequisite_ids"
    ] == sorted([a, b])
    assert save(c, [b]).json()["prerequisite_ids"] == [b]
    assert save(c, []).json()["prerequisite_ids"] == []
    # Without c → b, b may now depend on c.
    assert save(b, [c]).status_code == 200
