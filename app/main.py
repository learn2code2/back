from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.config import get_settings
from app.routes import (
    ai,
    auth,
    chat,
    content,
    events,
    generation,
    materials,
    schema,
    subjects,
    world,
)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Code2Escape API")
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        same_site="lax",
        https_only=settings.front_origin.startswith("https://"),
        max_age=14 * 24 * 3600,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.front_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router)
    app.include_router(subjects.router)
    app.include_router(content.router)
    app.include_router(world.router)
    app.include_router(schema.router)
    app.include_router(materials.router)
    app.include_router(generation.router)
    app.include_router(ai.router)
    app.include_router(chat.router)
    app.include_router(events.router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
