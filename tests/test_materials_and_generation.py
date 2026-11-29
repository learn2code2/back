import io
import json
from contextlib import nullcontext
from pathlib import Path

import httpx
import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.config import Settings, get_settings
from app.main import app
from app.models import Artifact, ArtifactPrerequisite, Topic
from app.routes import generation as generation_routes
from app.routes.ai import get_http
from app.services import generation
from app.services.generation import theory_only
from app.services.materials import extract_text
from app.services.openai_client import Completion
from tests.conftest import login_as

SEED = Path("app/seed_data")


def minimal_pdf(text: str) -> bytes:
    """A one-page PDF with a text layer, written by hand."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


def docx_bytes(text: str) -> bytes:
    document = DocxDocument()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# Extraction


def test_extracts_pdf_docx_and_text() -> None:
    assert "loops repeat" in extract_text("notes.pdf", minimal_pdf("loops repeat code"))
    assert "[page 1]" in extract_text("notes.pdf", minimal_pdf("loops repeat code"))
    assert extract_text("unit.docx", docx_bytes("A variable stores a value")) == (
        "A variable stores a value"
    )
    assert extract_text("ex.py", b"total = 0\n") == "total = 0"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("photo.png", b"\x89PNG", "unsupported_file_type"),
        ("broken.pdf", b"not a pdf", "unreadable_file"),
        ("empty.txt", b"   ", "empty_material"),
    ],
)
def test_extraction_errors(name: str, data: bytes, code: str) -> None:
    from app.services.materials import ExtractionError

    with pytest.raises(ExtractionError) as error:
        extract_text(name, data)
    assert error.value.code == code


# Materials API


def upload(client: TestClient, name: str, data: bytes, subject: str = "sub_demo"):
    return client.post(f"/subjects/{subject}/materials", files={"file": (name, data)})


def test_materials_crud_and_permissions(client: TestClient, demo: Session) -> None:
    login_as(client, "usr_demostudent1")
    assert upload(client, "a.txt", b"hello").status_code == 403

    login_as(client, "usr_demoteacher")
    created = upload(client, "unit3.pdf", minimal_pdf("recursion calls itself"))
    assert created.status_code == 201
    material = created.json()
    assert material["filename"] == "unit3.pdf" and material["chars"] > 0
    assert upload(client, "photo.png", b"\x89PNG").json()["detail"] == "unsupported_file_type"

    listed = client.get("/subjects/sub_demo/materials").json()
    assert [m["id"] for m in listed] == [material["id"]]
    assert "text" not in listed[0]

    assert client.delete(f"/materials/{material['id']}").status_code == 204
    assert client.get("/subjects/sub_demo/materials").json() == []
    assert client.delete(f"/materials/{material['id']}").status_code == 404


# Generation, with OpenAI replaced


def practice_doc() -> dict:
    return json.loads((SEED / "pregunta.json").read_text())


def theory_doc() -> dict:
    return theory_only(json.loads((SEED / "traza-acumulador.json").read_text()))


PLAN = {
    "summary": "Loops, explained and practiced.",
    "artifacts": [
        {
            "title": "What a loop does",
            "kind": "theory",
            "goal": "g",
            "template": "Animated trace",
            "prerequisites": [],
        },
        {
            "title": "Predict the total",
            "kind": "practice",
            "goal": "g",
            "template": "Multiple choice",
            "prerequisites": [0, 5, 1],
        },
    ],
}


class FakeOpenAI:
    """Answers the plan call and the artifact calls; the first practice answer is invalid."""

    def __init__(self) -> None:
        self.prompts: list[list[dict[str, str]]] = []
        self.broke_once = False

    async def __call__(self, http, settings, messages, *, schema=None, **_) -> Completion:
        self.prompts.append(messages)
        if schema is not None:
            return Completion(json.dumps(PLAN), 10, 10)
        if '"kind": "practice"' in messages[1]["content"]:
            if not self.broke_once:
                self.broke_once = True
                return Completion(json.dumps({"format": "x", "screens": []}), 10, 10)
            return Completion(json.dumps(practice_doc()), 10, 10)
        return Completion(json.dumps({"document": theory_doc()}), 10, 10)


@pytest.fixture
def fake_openai(monkeypatch: pytest.MonkeyPatch, session: Session):
    fake = FakeOpenAI()
    monkeypatch.setattr(generation, "complete", fake)

    async def no_http():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: None)) as client:
            yield client

    app.dependency_overrides[get_http] = no_http
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, openai_api_key="sk-test"
    )
    app.dependency_overrides[generation_routes.get_session_factory] = lambda: (
        lambda: nullcontext(session)
    )
    return fake


def test_plan_uses_material_and_cleans_prerequisites(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI
) -> None:
    login_as(client, "usr_demoteacher")
    material = upload(client, "notes.txt", b"Use the word iteration, never loop.").json()
    response = client.post(
        "/subjects/sub_demo/plan",
        json={
            "prompt": "Teach for loops",
            "topic_id": "top_demo1",
            "material_ids": [material["id"]],
            "locale": "en",
        },
    )
    assert response.status_code == 200
    plan = response.json()
    assert [a["prerequisites"] for a in plan["artifacts"]] == [[], [0]]
    sent = fake_openai.prompts[-1][1]["content"]
    assert "Use the word iteration" in sent and "Teach for loops" in sent
    assert "Other topics of the subject:" in sent


def test_plan_revision_sends_the_previous_plan(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI
) -> None:
    login_as(client, "usr_demoteacher")
    body = {"prompt": "remove the second one", "new_topic": {"title": "Loops"}}
    response = client.post("/subjects/sub_demo/plan", json=body | {"previous_plan": PLAN})
    assert response.status_code == 200
    sent = fake_openai.prompts[-1][1]["content"]
    assert "change to the current plan" in sent and "Predict the total" in sent


@pytest.mark.parametrize(
    ("where", "code", "detail"),
    [
        ({}, 422, "topic_or_new_topic_required"),
        (
            {"topic_id": "top_demo1", "new_topic": {"title": "X"}},
            422,
            "topic_or_new_topic_required",
        ),
        ({"topic_id": "top_nope"}, 404, "topic_not_found"),
    ],
)
def test_plan_needs_one_destination(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI, where: dict, code: int, detail: str
) -> None:
    login_as(client, "usr_demoteacher")
    response = client.post("/subjects/sub_demo/plan", json={"prompt": "x"} | where)
    assert (response.status_code, response.json()["detail"]) == (code, detail)


def test_generate_saves_valid_artifacts_with_prerequisites(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI
) -> None:
    login_as(client, "usr_demoteacher")
    before = len(demo.exec(select(Artifact).where(Artifact.topic_id == "top_demo1")).all())
    started = client.post(
        "/subjects/sub_demo/generate",
        json={
            "prompt": "Teach for loops",
            "topic_id": "top_demo1",
            "locale": "en",
            "artifacts": PLAN["artifacts"],
        },
    )
    assert started.status_code == 202
    job = client.get(f"/generation-jobs/{started.json()['id']}").json()
    assert job["status"] == "done" and job["topic_id"] == "top_demo1"
    assert [i["status"] for i in job["items"]] == ["saved", "saved"]
    assert fake_openai.broke_once  # the invalid answer was retried

    theory_id, practice_id = (i["artifact_id"] for i in job["items"])
    artifacts = demo.exec(
        select(Artifact).where(Artifact.topic_id == "top_demo1").order_by(Artifact.position)
    ).all()
    assert len(artifacts) == before + 2
    assert [a.id for a in artifacts[-2:]] == [theory_id, practice_id]
    saved = demo.get(Artifact, practice_id)
    assert saved.title == "Predict the total" and saved.document["locale"] == "en"
    links = demo.exec(select(ArtifactPrerequisite)).all()
    assert (practice_id, theory_id) in {(link.artifact_id, link.prerequisite_id) for link in links}


def test_generate_creates_the_new_topic_at_the_end(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI
) -> None:
    login_as(client, "usr_demoteacher")
    topics = demo.exec(select(Topic).where(Topic.subject_id == "sub_demo")).all()
    started = client.post(
        "/subjects/sub_demo/generate",
        json={
            "prompt": "Functions",
            "new_topic": {"title": "Functions", "description": "def and return"},
            "artifacts": PLAN["artifacts"][:1],
        },
    ).json()
    assert started["topic_id"] is None and started["topic_title"] == "Functions"
    job = client.get(f"/generation-jobs/{started['id']}").json()
    topic = demo.get(Topic, job["topic_id"])
    assert topic.title == "Functions" and topic.position == len(topics) + 1
    assert demo.get(Artifact, job["items"][0]["artifact_id"]).topic_id == topic.id


def test_no_new_topic_when_nothing_comes_out(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def always_broken(*_, **__) -> Completion:
        return Completion("not json", 1, 1)

    monkeypatch.setattr(generation, "complete", always_broken)
    login_as(client, "usr_demoteacher")
    before = len(demo.exec(select(Topic)).all())
    started = client.post(
        "/subjects/sub_demo/generate",
        json={"prompt": "x", "new_topic": {"title": "Empty"}, "artifacts": PLAN["artifacts"]},
    ).json()
    job = client.get(f"/generation-jobs/{started['id']}").json()
    assert job["status"] == "failed" and job["topic_id"] is None
    assert all(i["status"] == "failed" and i["errors"] for i in job["items"])
    assert len(demo.exec(select(Topic)).all()) == before


def test_generation_is_only_for_the_owner(
    client: TestClient, demo: Session, fake_openai: FakeOpenAI
) -> None:
    login_as(client, "usr_demostudent1")
    body = {"prompt": "x", "topic_id": "top_demo1", "artifacts": PLAN["artifacts"]}
    plan = {"prompt": "x", "topic_id": "top_demo1"}
    assert client.post("/subjects/sub_demo/plan", json=plan).status_code == 403
    assert client.post("/subjects/sub_demo/generate", json=body).status_code == 403
    login_as(client, "usr_demoteacher")
    job = client.post("/subjects/sub_demo/generate", json=body).json()
    login_as(client, "usr_demostudent1")
    assert client.get(f"/generation-jobs/{job['id']}").status_code == 403


def test_chat_adds_the_material(client: TestClient, demo: Session, fake_openai) -> None:
    sent: list[dict] = []

    async def capture(http, settings, messages, **_):
        sent.extend(messages)
        return Completion("{}", 1, 1)

    from app.routes import ai

    login_as(client, "usr_demoteacher")
    material = upload(client, "notes.txt", b"Arrays start at zero.").json()
    original = ai.complete
    ai.complete = capture
    try:
        response = client.post(
            "/ai/chat",
            json={
                "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
                "subject_id": "sub_demo",
                "material_ids": [material["id"]],
            },
        )
    finally:
        ai.complete = original
    assert response.status_code == 200
    assert [m["role"] for m in sent] == ["system", "system", "user"]
    assert "Arrays start at zero." in sent[1]["content"]
