import json
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from app.routes.ai import demo_results, get_http
from app.services.insights import CLASS_SUMMARY_SCHEMA, DRAFT_SCHEMA, pseudonymize

sent: list[dict[str, Any]] = []


def fake_openai(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    sent.append(body)
    name = body["response_format"]["json_schema"]["name"]
    if name == "class_summary":
        content = {
            "headline": "La mitad sobrescribe el acumulador.",
            "patterns": [
                {
                    "title": "Acumulador",
                    "detail": "Usan = en vez de +=.",
                    "misconception": "overwrites-accumulator",
                    "artifact_ids": ["art_traza_acumulador"],
                    "student_ids": ["alumno-13", "alumno-99"],
                }
            ],
            "students_to_review": [
                {
                    "student_id": "alumno-14",
                    "reason": "Atascado en 1-1",
                    "suggestion": "Escribirle",
                },
                {"student_id": "alumno-77", "reason": "inventado", "suggestion": "-"},
            ],
            "actions": [
                {
                    "kind": "reinforcement",
                    "description": "Refuerzo sobre +=",
                    "student_ids": ["alumno-13"],
                }
            ],
        }
    else:
        content = {
            "message": "¡Hola, {nombre}! Vas bien. Revisa qué hace = frente a +=. "
            "Pregúntame si lo necesitas."
        }
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(content)}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 120},
        },
    )


async def fake_http():
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_openai)) as client:
        yield client


@pytest.fixture
def client():
    sent.clear()
    app.dependency_overrides[get_http] = fake_http
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, openai_api_key="sk-test"
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def all_strict(schema: dict[str, Any]) -> bool:
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False or set(schema["required"]) != set(
            schema["properties"]
        ):
            return False
        return all(all_strict(s) for s in schema["properties"].values())
    if schema.get("type") == "array":
        return all_strict(schema["items"])
    return True


def test_schemas_are_strict() -> None:
    assert all_strict(CLASS_SUMMARY_SCHEMA) and all_strict(DRAFT_SCHEMA)


def test_pseudonymize_removes_names_and_ids() -> None:
    results = demo_results()
    payload, mapping = pseudonymize(results)
    text = json.dumps(payload, ensure_ascii=False)
    for student in results.students:
        assert student.name not in text and student.id not in text
    assert mapping["alumno-1"] == results.students[0].id


def test_class_summary_sends_no_names_and_maps_ids_back(client: TestClient) -> None:
    results = demo_results()
    response = client.post("/ai/class-summary", json={"results": results.model_dump(mode="json")})
    assert response.status_code == 200
    request = sent[-1]
    assert request["response_format"]["json_schema"]["strict"] is True
    sent_text = json.dumps(request, ensure_ascii=False)
    assert not any(s.name in sent_text for s in results.students)
    data = response.json()
    summary = data["summary"]
    real = {s.id for s in results.students}
    assert summary["patterns"][0]["student_ids"] == [
        results.students[12].id
    ]  # alumno-99 was invented
    assert [s["student_id"] for s in summary["students_to_review"]] == [results.students[13].id]
    assert set(summary["actions"][0]["student_ids"]) <= real
    assert (data["input_tokens"], data["output_tokens"]) == (900, 120)


def test_feedback_draft_puts_the_name_back(client: TestClient) -> None:
    student = next(s for s in demo_results().students if s.stuck_on)
    response = client.post(
        "/ai/feedback-draft",
        json={
            "student": student.model_dump(mode="json"),
            "artifacts": [{"id": "art_traza_acumulador", "title": "Cómo funciona un acumulador"}],
            "note": "Anímale, está cerca.",
        },
    )
    assert response.status_code == 200
    message = response.json()["message"]
    assert message.startswith(f"¡Hola, {student.name.split()[0]}!") and "{nombre}" not in message
    request_text = json.dumps(sent[-1], ensure_ascii=False)
    assert student.name not in request_text and student.id not in request_text
    assert "Cómo funciona un acumulador" in request_text and "Anímale" in request_text


def test_missing_key(client: TestClient) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None)
    response = client.post(
        "/ai/class-summary", json={"results": demo_results().model_dump(mode="json")}
    )
    assert response.status_code == 503 and "OPENAI_API_KEY" in response.json()["detail"]
    assert sent == []
