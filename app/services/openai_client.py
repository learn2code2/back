"""One place to call OpenAI's chat completions with the server's key."""

from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings

OPENAI_URL = "https://api.openai.com/v1/chat/completions"


class OpenAIError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status  # 503: not configured · 502: OpenAI failed
        self.detail = detail


@dataclass
class Completion:
    text: str
    input_tokens: int
    output_tokens: int


def upstream_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    error = data.get("error") or data.get("detail") or data
    if isinstance(error, dict):
        return str(error.get("message") or error.get("status") or error)
    return str(error)


async def complete(
    http: httpx.AsyncClient,
    settings: Settings,
    messages: list[dict[str, str]],
    *,
    schema: dict[str, Any] | None = None,
    schema_name: str = "response",
    model: str | None = None,
) -> Completion:
    """JSON answer: free-form (`json_object`) or, with `schema`, strict structured output."""
    if not settings.openai_api_key:
        raise OpenAIError(503, "Falta OPENAI_API_KEY en el .env del back")
    response_format: dict[str, Any] = (
        {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        }
        if schema
        else {"type": "json_object"}
    )
    try:
        response = await http.post(
            OPENAI_URL,
            headers={"Authorization": f"Bearer {settings.openai_api_key}"},
            json={
                "model": model or settings.openai_model,
                "response_format": response_format,
                "messages": messages,
            },
        )
    except httpx.HTTPError as error:
        raise OpenAIError(502, f"No se pudo contactar con OpenAI: {error}") from error
    if response.status_code != 200:
        raise OpenAIError(
            502, f"OpenAI respondió {response.status_code}: {upstream_detail(response)}"
        )
    data = response.json()
    usage = data.get("usage") or {}
    return Completion(
        text=data["choices"][0]["message"]["content"] or "{}",
        input_tokens=usage.get("prompt_tokens", 0),
        output_tokens=usage.get("completion_tokens", 0),
    )
