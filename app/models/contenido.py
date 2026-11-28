"""Contenido del juego: conceptos, salas, retos, pistas, teoría y assets.

Principio clave: lo que el juego carga de golpe (mapa, bloques de un puzzle)
va en JSONB; lo que se consulta o agrupa (orden, estado, concepto) va en
columnas normales, para poder filtrar e indexar.
"""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from app.models.base import (
    campo_entero,
    campo_fecha,
    campo_id,
    campo_texto,
    en_lista,
)

TIPOS_SALA = ("reto", "teoria")
ESTADOS_SALA = ("borrador", "publicada")
TIPOS_RETO = ("traza", "parsons", "operador")
TIPOS_PISTA = ("pregunta", "zona", "contraejemplo")
TIPOS_ASSET = ("audio", "html", "imagen")


class Concepto(SQLModel, table=True):
    """Catálogo de errores de concepto. Cada fallo de un alumno apunta a uno:
    de aquí salen el dashboard, las pistas y el diagnóstico de la clase."""

    __tablename__ = "conceptos"

    id: uuid.UUID = campo_id()
    slug: str = campo_texto(unique=True)  # 'off-by-one', 'index-out-of-bounds'…
    nombre: str = campo_texto()
    tema: str = campo_texto()  # 'arrays', 'bucles', 'condicionales'…
    descripcion: str | None = campo_texto(default=None)


class Asset(SQLModel, table=True):
    """Referencia a un fichero en Vultr Object Storage. El fichero no se guarda
    en la base de datos: solo su ruta (storage_key) dentro del bucket."""

    __tablename__ = "assets"
    __table_args__ = (sa.CheckConstraint(en_lista("tipo", TIPOS_ASSET), name="tipo"),)

    id: uuid.UUID = campo_id()
    tipo: str = campo_texto()
    storage_key: str = campo_texto()
    # Hash del texto narrado: antes de pedir un audio a ElevenLabs se busca
    # por hash y, si ya existe, se reutiliza (ahorra tiempo y créditos).
    hash: str | None = campo_texto(default=None, index=True)
    metadatos: dict[str, Any] | None = Field(default=None, sa_type=JSONB)  # voz, duración…
    creado_en: datetime = campo_fecha()


class Sala(SQLModel, table=True):
    __tablename__ = "salas"
    __table_args__ = (
        sa.CheckConstraint(en_lista("tipo", TIPOS_SALA), name="tipo"),
        sa.CheckConstraint(en_lista("estado", ESTADOS_SALA), name="estado"),
        # El UNIQUE crea un índice (curso_id, orden), que es justo el que
        # necesitamos para listar las salas de un curso en orden.
        sa.UniqueConstraint("curso_id", "orden"),
    )

    id: uuid.UUID = campo_id()
    curso_id: uuid.UUID = Field(foreign_key="cursos.id", ondelete="CASCADE")
    orden: int  # se desbloquean en este orden
    tipo: str = campo_texto()
    titulo: str = campo_texto()
    tematica: str | None = campo_texto(default=None)  # ambientación elegida por el profe
    estado: str = campo_texto(default="borrador", sa_column_kwargs={"server_default": "borrador"})
    # Sube al editar una sala publicada: así las estadísticas de intentos
    # no mezclan versiones distintas de la misma sala.
    version: int = campo_entero(1)
    mapa: dict[str, Any] | None = Field(default=None, sa_type=JSONB)  # solo salas de reto
    creado_en: datetime = campo_fecha()
    actualizado_en: datetime = campo_fecha(al_actualizar=True)


class Reto(SQLModel, table=True):
    """Un puzzle dentro de una sala de reto."""

    __tablename__ = "retos"
    __table_args__ = (
        sa.CheckConstraint(en_lista("tipo", TIPOS_RETO), name="tipo"),
        sa.Index(None, "sala_id", "orden"),
    )

    id: uuid.UUID = campo_id()
    sala_id: uuid.UUID = Field(foreign_key="salas.id", ondelete="CASCADE")
    orden: int
    tipo: str = campo_texto()
    enunciado: str = campo_texto()
    codigo_python: str | None = campo_texto(default=None)
    codigo_kotlin: str | None = campo_texto(default=None)
    # Lo que ve el alumno.
    definicion: dict[str, Any] = Field(sa_type=JSONB)
    # ⚠ NUNCA se envía al cliente. Está en una columna aparte para que los
    # esquemas de la API puedan excluirla sin riesgo. El servidor corrige
    # comparando con esto (corrección determinista, nunca la decide un LLM).
    solucion: dict[str, Any] = Field(sa_type=JSONB)
    # RESTRICT: no se puede borrar un concepto que usan retos.
    concepto_id: uuid.UUID | None = Field(
        default=None, foreign_key="conceptos.id", ondelete="RESTRICT", index=True
    )
    puntos: int = campo_entero(100)


class Pista(SQLModel, table=True):
    """Pistas en escalera: 1 pregunta reflexiva → 2 zona del error → 3 contraejemplo."""

    __tablename__ = "pistas"
    __table_args__ = (
        sa.CheckConstraint("nivel BETWEEN 1 AND 3", name="nivel"),
        sa.CheckConstraint(en_lista("tipo", TIPOS_PISTA), name="tipo"),
        sa.UniqueConstraint("reto_id", "nivel"),  # una pista por nivel y reto
    )

    id: uuid.UUID = campo_id()
    reto_id: uuid.UUID = Field(foreign_key="retos.id", ondelete="CASCADE")
    nivel: int
    tipo: str | None = campo_texto(default=None)
    texto: str = campo_texto()
    # SET NULL: si se borra el audio, la pista sigue existiendo sin narración.
    asset_audio_id: uuid.UUID | None = Field(
        default=None, foreign_key="assets.id", ondelete="SET NULL"
    )
    editada_por_profe: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa.false()}
    )


class Teoria(SQLModel, table=True):
    """Datos extra de una sala de teoría (relación 1 a 1 con salas)."""

    __tablename__ = "teorias"

    # La PK es a la vez FK: una sala de teoría tiene exactamente una fila aquí.
    sala_id: uuid.UUID = Field(foreign_key="salas.id", primary_key=True, ondelete="CASCADE")
    asset_html_id: uuid.UUID | None = Field(
        default=None, foreign_key="assets.id", ondelete="SET NULL"
    )
    transcripcion: str | None = campo_texto(default=None)
    asset_audio_id: uuid.UUID | None = Field(
        default=None, foreign_key="assets.id", ondelete="SET NULL"
    )
