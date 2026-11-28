"""IA del editor de contenidos: chat con OpenAI y narración con ElevenLabs.

Las claves solo viven en el back (.env). El navegador manda los mensajes o el texto
y recibe la respuesta o el audio; nunca ve una clave. La validación del documento
que devuelve la IA la hace, de momento, el editor (schema/validar.js) y le reenvía
los errores en el siguiente mensaje.
"""

from collections.abc import AsyncIterator
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_settings

router = APIRouter(prefix="/ai", tags=["ai"])

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
ELEVEN_LABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
MAX_CHARS_CHAT = 400_000
MAX_CHARS_SPEECH = 2_500


async def get_http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
        yield client


SettingsDep = Annotated[Settings, Depends(get_settings)]
HttpDep = Annotated[httpx.AsyncClient, Depends(get_http)]


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)
    model: str | None = None


class ChatResponse(BaseModel):
    text: str
    input_tokens: int
    output_tokens: int


class SpeechRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHARS_SPEECH)
    voice_id: str | None = None
    model_id: str | None = None


class Status(BaseModel):
    openai: bool
    elevenlabs: bool
    openai_model: str
    voice_id: str
    speech_model: str


def upstream_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    error = data.get("error") or data.get("detail") or data
    if isinstance(error, dict):
        return str(error.get("message") or error.get("status") or error)
    return str(error)


@router.get("/status")
def status(settings: SettingsDep) -> Status:
    """Qué servicios están configurados (sin enseñar ninguna clave)."""
    return Status(
        openai=bool(settings.openai_api_key),
        elevenlabs=bool(settings.eleven_labs_key),
        openai_model=settings.openai_model,
        voice_id=settings.eleven_labs_voice_id,
        speech_model=settings.eleven_labs_model,
    )


@router.post("/chat")
async def chat(body: ChatRequest, settings: SettingsDep, http: HttpDep) -> ChatResponse:
    """Un turno del chat del editor. La IA responde siempre en JSON."""
    if not settings.openai_api_key:
        raise HTTPException(503, "Falta OPENAI_API_KEY en el .env del back")
    if sum(len(m.content) for m in body.messages) > MAX_CHARS_CHAT:
        raise HTTPException(413, "La conversación es demasiado larga")
    try:
        response = await http.post(
            OPENAI_URL,
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={
                "model": body.model or settings.openai_model,
                "response_format": {"type": "json_object"},
                "messages": [m.model_dump() for m in body.messages],
            },
        )
    except httpx.HTTPError as error:
        raise HTTPException(502, f"No se pudo contactar con OpenAI: {error}") from error
    if response.status_code != 200:
        detail = upstream_detail(response)
        raise HTTPException(502, f"OpenAI respondió {response.status_code}: {detail}")
    data = response.json()
    usage = data.get("usage") or {}
    return ChatResponse(
        text=data["choices"][0]["message"]["content"] or "{}",
        input_tokens=usage.get("prompt_tokens", 0),
        output_tokens=usage.get("completion_tokens", 0),
    )


@router.post("/speech", response_class=Response)
async def speech(body: SpeechRequest, settings: SettingsDep, http: HttpDep) -> Response:
    """Narra un texto con ElevenLabs y devuelve el audio (mp3)."""
    if not settings.eleven_labs_key:
        raise HTTPException(503, "Falta ELEVEN_LABS_KEY en el .env del back")
    voice_id = body.voice_id or settings.eleven_labs_voice_id
    try:
        response = await http.post(
            ELEVEN_LABS_URL.format(voice_id=voice_id),
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": settings.eleven_labs_key, "Accept": "audio/mpeg"},
            json={"text": body.text, "model_id": body.model_id or settings.eleven_labs_model},
        )
    except httpx.HTTPError as error:
        raise HTTPException(502, f"No se pudo contactar con ElevenLabs: {error}") from error
    if response.status_code != 200:
        raise HTTPException(
            502, f"ElevenLabs respondió {response.status_code}: {upstream_detail(response)}"
        )
    return Response(content=response.content, media_type="audio/mpeg")
