import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.main import app
from app.routes.ai import get_http
from tests.conftest import login_as

TEACHER = "usr_demoteacher"
STUDENT = "usr_demostudent1"

calls: list[httpx.Request] = []


def fake_upstream(request: httpx.Request) -> httpx.Response:
    calls.append(request)
    if "openai" in request.url.host:
        body = json.loads(request.content)
        reply = {"mensaje": "hola", "accion": "responder", "eco": body["messages"][-1]}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5},
            },
        )
    if "elevenlabs" in request.url.host:
        if request.url.path.endswith("/mala"):
            return httpx.Response(401, json={"detail": {"status": "invalid_api_key"}})
        return httpx.Response(200, content=b"ID3-audio", headers={"Content-Type": "audio/mpeg"})
    return httpx.Response(404)


async def fake_http():
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake_upstream)) as client:
        yield client


def settings(**keys: str) -> Settings:
    return Settings(_env_file=None, **keys)


@pytest.fixture
def client(session: Session):
    calls.clear()
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_http] = fake_http
    app.dependency_overrides[get_settings] = lambda: settings(
        openai_api_key="sk-test", eleven_labs_key="xi-test"
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_status_does_not_leak_keys(client: TestClient) -> None:
    data = client.get("/ai/status").json()
    assert data["openai"] is True and data["elevenlabs"] is True
    assert data["speech_model"] == "eleven_multilingual_v2"
    assert "sk-test" not in json.dumps(data) and "xi-test" not in json.dumps(data)


def test_chat_forwards_messages_with_server_key(client: TestClient) -> None:
    messages = [{"role": "user", "content": "¿qué le falta?"}]
    response = client.post("/ai/chat", json={"messages": messages})
    assert response.status_code == 200
    data = response.json()
    assert json.loads(data["text"])["mensaje"] == "hola"
    assert (data["input_tokens"], data["output_tokens"]) == (12, 5)
    sent = calls[-1]
    assert sent.headers["authorization"] == "Bearer sk-test"
    assert json.loads(sent.content)["response_format"] == {"type": "json_object"}
    assert json.loads(sent.content)["model"] == "gpt-5-mini"


def test_speech_returns_audio(client: TestClient) -> None:
    login_as(client, TEACHER)
    response = client.post("/ai/speech", json={"text": "total empieza valiendo 0"})
    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"ID3-audio"
    sent = calls[-1]
    assert sent.headers["xi-api-key"] == "xi-test"
    assert sent.url.path == "/v1/text-to-speech/21m00Tcm4TlvDq8ikWAM"
    assert json.loads(sent.content)["model_id"] == "eleven_multilingual_v2"


def test_speech_reports_upstream_errors(client: TestClient) -> None:
    login_as(client, TEACHER)
    response = client.post("/ai/speech", json={"text": "hola", "voice_id": "mala"})
    assert response.status_code == 502
    assert "invalid_api_key" in response.json()["detail"]


def test_missing_keys_give_clear_errors(client: TestClient) -> None:
    app.dependency_overrides[get_settings] = lambda: settings()
    chat = client.post("/ai/chat", json={"messages": [{"role": "user", "content": "x"}]})
    login_as(client, TEACHER)
    speech = client.post("/ai/speech", json={"text": "x"})
    assert chat.status_code == 503 and "OPENAI_API_KEY" in chat.json()["detail"]
    assert speech.status_code == 503 and "ELEVEN_LABS_KEY" in speech.json()["detail"]
    assert calls == []


def test_rejects_oversized_speech(client: TestClient) -> None:
    login_as(client, TEACHER)
    response = client.post("/ai/speech", json={"text": "a" * 2_501})
    assert response.status_code == 422


def test_speech_is_stored_once_and_shared_with_students(client: TestClient) -> None:
    text = "total empieza valiendo 0"
    key = hashlib.sha256(text.encode()).hexdigest()
    assert client.post("/ai/speech", json={"text": text}).status_code == 401
    login_as(client, STUDENT)
    assert client.post("/ai/speech", json={"text": text}).status_code == 403
    assert client.get(f"/ai/speech/{key}").status_code == 404

    login_as(client, TEACHER)
    assert client.post("/ai/speech", json={"text": text}).content == b"ID3-audio"
    assert client.post("/ai/speech", json={"text": text}).content == b"ID3-audio"
    assert len(calls) == 1  # the second time it comes from the database, without paying again
    client.post("/ai/speech", json={"text": text, "voice_id": "otra"})
    assert len(calls) == 2  # another voice replaces it

    login_as(client, STUDENT)
    audio = client.get(f"/ai/speech/{key}")
    assert audio.status_code == 200 and audio.content == b"ID3-audio"
    assert audio.headers["content-type"] == "audio/mpeg"


def test_speech_status_and_upload_from_the_teachers_browser(client: TestClient) -> None:
    text = "una frase ya generada"
    key = hashlib.sha256(text.encode()).hexdigest()
    upload = f"/ai/speech/{key}?voice_id=v&model_id=m"
    login_as(client, STUDENT)
    assert client.post("/ai/speech/status", json={"ids": [key]}).status_code == 403
    assert client.put(upload, content=b"ID3x").status_code == 403

    login_as(client, TEACHER)
    assert client.post("/ai/speech/status", json={"ids": [key]}).json() == {}
    assert client.put(upload, content=b"<html>").status_code == 415
    assert client.put("/ai/speech/nohex?voice_id=v&model_id=m", content=b"ID3").status_code == 422
    assert client.put(upload, content=b"ID3-local").status_code == 204
    assert client.post("/ai/speech/status", json={"ids": [key, "otro"]}).json() == {
        key: {"voice_id": "v", "model_id": "m"}
    }
    assert calls == []  # uploaded, not generated: ElevenLabs is never called

    login_as(client, STUDENT)
    assert client.get(f"/ai/speech/{key}").content == b"ID3-local"
