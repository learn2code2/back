"""Conexión a la base de datos.

- `engine` mantiene un pool de conexiones reutilizables (abrir una conexión
  nueva por petición es lento, sobre todo contra Tiger Cloud por SSL).
- `get_session` es una dependencia de FastAPI: abre una sesión por petición
  y la cierra al terminar.
"""

from collections.abc import Iterator

from sqlmodel import Session, create_engine

from app.config import get_settings

engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,  # descarta conexiones que el servidor haya cerrado
)


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
