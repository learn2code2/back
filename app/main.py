"""Aplicación FastAPI.

uv run python -m uvicorn app.main:app --reload    → http://localhost:8000/docs
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import ia
from app.config import get_settings

app = FastAPI(title="Code2Escape")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    # En local, cualquier puerto: make editor (8001), el servidor de IntelliJ (63342)…
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ia.router)


@app.get("/api/salud")
def salud() -> dict[str, str]:
    return {"estado": "ok"}
