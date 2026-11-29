"""IA: chat del editor (OpenAI), narración (ElevenLabs) y análisis de la clase para el profesor.

Las claves solo viven en el back (.env). El navegador manda los mensajes o el texto
y recibe la respuesta o el audio; nunca ve una clave. La validación del documento
que devuelve la IA la hace, de momento, el editor (schema/validar.js) y le reenvía
los errores en el siguiente mensaje.

Análisis de la clase (docs/ACTIVITY_AND_CHAT.md): de momento sobre la clase simulada; cuando exista
la tabla `events`, las rutas de /subjects/:id/… usarán los mismos servicios con datos reales.
"""

import hashlib
from collections.abc import AsyncIterator
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import col, select

from app.config import Settings, get_settings
from app.deps import CurrentUser, SessionDep, Teacher, current_user, require_role
from app.models import SpeechClip
from app.routes.materials import own_materials
from app.services import class_results, simulated_class
from app.services.class_results import ClassResults, StudentResults
from app.services.insights import ClassSummary, draft_message, summarize_class
from app.services.materials import materials_prompt
from app.services.openai_client import OpenAIError, complete, upstream_detail

router = APIRouter(prefix="/ai", tags=["ai"])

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
    # The teacher's material for this turn: needs a teacher session and their subject.
    subject_id: str | None = None
    material_ids: list[str] = Field(default=[], max_length=20)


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


def openai_failure(error: OpenAIError) -> HTTPException:
    return HTTPException(error.status, error.detail)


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


def with_materials(
    body: ChatRequest, request: Request, session: SessionDep
) -> list[dict[str, str]]:
    """The messages, plus the chosen material as a system message after the first one."""
    messages = [m.model_dump() for m in body.messages]
    if not body.material_ids:
        return messages
    if body.subject_id is None:
        raise HTTPException(422, "subject_id_required")
    user = require_role("teacher")(current_user(request, session))
    text = materials_prompt(own_materials(session, user, body.subject_id, body.material_ids))
    note = {
        "role": "system",
        "content": "The teacher's material. Base the content on it and don't contradict it:\n"
        + text,
    }
    first = 1 if messages[0]["role"] == "system" else 0
    return messages[:first] + [note] + messages[first:]


@router.post("/chat")
async def chat(
    body: ChatRequest, request: Request, session: SessionDep, settings: SettingsDep, http: HttpDep
) -> ChatResponse:
    """Un turno del chat del editor. La IA responde siempre en JSON."""
    if sum(len(m.content) for m in body.messages) > MAX_CHARS_CHAT:
        raise HTTPException(413, "La conversación es demasiado larga")
    messages = with_materials(body, request, session)
    try:
        answer = await complete(http, settings, messages, model=body.model)
    except OpenAIError as error:
        raise openai_failure(error) from error
    return ChatResponse(
        text=answer.text, input_tokens=answer.input_tokens, output_tokens=answer.output_tokens
    )


def clip_id(text: str) -> str:
    """SHA-256 (hex) of the narrated text: the player computes the same one to ask for the audio."""
    return hashlib.sha256(text.encode()).hexdigest()


@router.post("/speech", response_class=Response)
async def speech(
    body: SpeechRequest,
    user: Teacher,
    session: SessionDep,
    settings: SettingsDep,
    http: HttpDep,
) -> Response:
    """Narra un texto con ElevenLabs (solo el profe) y lo guarda para todos los alumnos.

    Si ya está generado con la misma voz y modelo, lo devuelve sin volver a pagarlo.
    """
    voice_id = body.voice_id or settings.eleven_labs_voice_id
    model_id = body.model_id or settings.eleven_labs_model
    key = clip_id(body.text)
    clip = session.get(SpeechClip, key)
    if clip is not None and clip.voice_id == voice_id and clip.model_id == model_id:
        return Response(content=clip.audio, media_type="audio/mpeg")
    if not settings.eleven_labs_key:
        raise HTTPException(503, "Falta ELEVEN_LABS_KEY en el .env del back")
    try:
        response = await http.post(
            ELEVEN_LABS_URL.format(voice_id=voice_id),
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": settings.eleven_labs_key, "Accept": "audio/mpeg"},
            json={"text": body.text, "model_id": model_id},
        )
    except httpx.HTTPError as error:
        raise HTTPException(502, f"No se pudo contactar con ElevenLabs: {error}") from error
    if response.status_code != 200:
        raise HTTPException(
            502, f"ElevenLabs respondió {response.status_code}: {upstream_detail(response)}"
        )
    clip = clip or SpeechClip(id=key, voice_id=voice_id, model_id=model_id, chars=0, audio=b"")
    clip.voice_id, clip.model_id = voice_id, model_id
    clip.chars, clip.audio = len(body.text), response.content
    session.add(clip)
    session.commit()
    return Response(content=response.content, media_type="audio/mpeg")


class SpeechStatusRequest(BaseModel):
    ids: list[str] = Field(max_length=2000)


class StoredClip(BaseModel):
    voice_id: str
    model_id: str


MAX_UPLOAD_BYTES = 5_000_000
MP3_FRAME_STARTS = (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")


@router.post("/speech/status")
def speech_status(
    body: SpeechStatusRequest, user: Teacher, session: SessionDep
) -> dict[str, StoredClip]:
    """Cuáles de estos textos (por su SHA-256) ya tienen audio en el back, y con qué voz."""
    clips = session.exec(
        select(SpeechClip.id, SpeechClip.voice_id, SpeechClip.model_id).where(
            col(SpeechClip.id).in_(set(body.ids))
        )
    ).all()
    return {key: StoredClip(voice_id=voice, model_id=model) for key, voice, model in clips}


@router.put("/speech/{key}", status_code=204)
async def upload_speech(
    key: str, voice_id: str, model_id: str, request: Request, user: Teacher, session: SessionDep
) -> None:
    """Sube un audio que el profe ya generó antes en su navegador, para no pagarlo otra vez."""
    if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise HTTPException(422, "invalid_key")
    audio = await request.body()
    if not audio or len(audio) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "invalid_audio_size")
    if not (audio.startswith(b"ID3") or audio[:2] in MP3_FRAME_STARTS):
        raise HTTPException(415, "not_mp3")
    clip = session.get(SpeechClip, key) or SpeechClip(
        id=key, voice_id=voice_id, model_id=model_id, chars=0, audio=b""
    )
    clip.voice_id, clip.model_id, clip.audio = voice_id, model_id, audio
    session.add(clip)
    session.commit()


@router.get("/speech/{key}", response_class=Response)
def speech_clip(key: str, user: CurrentUser, session: SessionDep) -> Response:
    """El audio ya generado de un texto (`key` = SHA-256 del texto), para el player del alumno."""
    clip = session.get(SpeechClip, key)
    if clip is None:
        raise HTTPException(404, "speech_not_found")
    return Response(
        content=clip.audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )


# ---------- análisis de la clase (docs/ACTIVITY_AND_CHAT.md) ----------


class ClassSummaryRequest(BaseModel):
    results: ClassResults


class ClassSummaryResponse(BaseModel):
    summary: ClassSummary
    input_tokens: int
    output_tokens: int


class ArtifactTitle(BaseModel):
    id: str
    title: str


class FeedbackDraftRequest(BaseModel):
    student: StudentResults
    artifacts: list[ArtifactTitle] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=1_000)


class FeedbackDraftResponse(BaseModel):
    message: str
    input_tokens: int
    output_tokens: int


@lru_cache
def demo_results() -> ClassResults:
    data = simulated_class.generate()
    return class_results.compute(
        data["subject_id"],
        data["students"],
        data["artifacts"],
        data["events"],
        datetime.fromisoformat(data["now"]),
    )


@router.get("/demo/class-results")
def demo_class_results(settings: SettingsDep) -> ClassResults:
    """Resultados de la clase simulada, para desarrollar el panel del profe sin datos reales."""
    if not settings.demo_login:
        raise HTTPException(404, "Solo disponible con DEMO_LOGIN=true")
    return demo_results()


@router.post("/class-summary")
async def class_summary(
    body: ClassSummaryRequest, settings: SettingsDep, http: HttpDep
) -> ClassSummaryResponse:
    """Resumen de la clase para el profesor: patrones, alumnos a revisar y acciones sugeridas."""
    try:
        summary, answer = await summarize_class(body.results, http, settings)
    except OpenAIError as error:
        raise openai_failure(error) from error
    return ClassSummaryResponse(
        summary=summary, input_tokens=answer.input_tokens, output_tokens=answer.output_tokens
    )


@router.post("/feedback-draft")
async def feedback_draft(
    body: FeedbackDraftRequest, settings: SettingsDep, http: HttpDep
) -> FeedbackDraftResponse:
    """Borrador de mensaje para un alumno; el profesor lo edita y decide si lo envía."""
    titles = {a.id: a.title for a in body.artifacts}
    try:
        message, answer = await draft_message(body.student, titles, body.note, http, settings)
    except OpenAIError as error:
        raise openai_failure(error) from error
    return FeedbackDraftResponse(
        message=message, input_tokens=answer.input_tokens, output_tokens=answer.output_tokens
    )
