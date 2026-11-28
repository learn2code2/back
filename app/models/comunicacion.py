"""Chat en directo y feedback del profe."""

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import (
    campo_fecha,
    campo_fecha_opcional,
    campo_id,
    campo_texto,
    campo_ts,
)


class Mensaje(SQLModel, table=True):
    """HYPERTABLE. Chat profe ↔ alumno.

    Un hilo = (sala_id, alumno_id): cada alumno tiene un chat por sala con
    el profe. autor_id dice quién escribió cada mensaje (el alumno o el profe).
    """

    __tablename__ = "mensajes"
    __table_args__ = (
        # Cargar un hilo, del mensaje más reciente al más antiguo.
        sa.Index("ix_mensajes_sala_id_alumno_id_ts", "sala_id", "alumno_id", sa.text("ts DESC")),
    )

    ts: datetime = campo_ts()
    id: uuid.UUID = campo_id()
    sala_id: uuid.UUID = Field(foreign_key="salas.id", ondelete="CASCADE")
    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE")
    autor_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE")
    texto: str = campo_texto()
    leido: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})


class Feedback(SQLModel, table=True):
    """Feedback del profe a un alumno. Puede empezar como borrador de la IA,
    pero solo llega al alumno cuando el profe lo aprueba (profe en el bucle)."""

    __tablename__ = "feedback"

    id: uuid.UUID = campo_id()
    profe_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE")
    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE", index=True)
    # Opcional: el feedback puede ser sobre una sala o general.
    sala_id: uuid.UUID | None = Field(default=None, foreign_key="salas.id", ondelete="CASCADE")
    texto: str = campo_texto()
    borrador_ia: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})
    aprobado: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})
    # No está en el documento: sirve para ordenar los borradores pendientes.
    creado_en: datetime = campo_fecha()
    enviado_en: datetime | None = campo_fecha_opcional()
    leido_en: datetime | None = campo_fecha_opcional()
