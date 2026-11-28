"""Progreso y actividad de los alumnos.

- progreso_sala y memoria_alumno: tablas normales con UNA fila por alumno
  y sala (o concepto) que se actualiza. Responden a "¿cómo va ahora?".
- intentos y eventos: HYPERTABLES. Solo se insertan filas, nunca se
  actualizan, y se consultan por franjas de tiempo. Responden a "¿qué ha
  pasado?". TimescaleDB las parte en chunks por tiempo, así las consultas
  de "la última hora" solo leen los chunks recientes.

En las hypertables la PK es (ts, id): con ts primero, el índice de la PK
sirve además para las consultas por rango de tiempo, y no hace falta el
índice extra sobre ts que TimescaleDB crearía por defecto.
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
    campo_fecha_opcional,
    campo_id,
    campo_jsonb_vacio,
    campo_texto,
    campo_ts,
    en_lista,
)

ESTADOS_PROGRESO = ("no_iniciada", "en_curso", "completada")
TIPOS_EVENTO = (
    "entrar",
    "salir",
    "paso_traza",
    "caida_vacio",
    "pista_pedida",
    "reto_superado",
    "teoria_vista",
)


class ProgresoSala(SQLModel, table=True):
    __tablename__ = "progreso_sala"
    __table_args__ = (
        sa.CheckConstraint(en_lista("estado", ESTADOS_PROGRESO), name="estado"),
        sa.CheckConstraint("estrellas BETWEEN 0 AND 3", name="estrellas"),
        # La PK (alumno_id, sala_id) sirve para "mi progreso"; para el
        # dashboard del profe ("quién ha superado esta sala") hace falta
        # buscar por sala.
        sa.Index(None, "sala_id"),
    )

    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", primary_key=True, ondelete="CASCADE")
    sala_id: uuid.UUID = Field(foreign_key="salas.id", primary_key=True, ondelete="CASCADE")
    estado: str = campo_texto(
        default="no_iniciada", sa_column_kwargs={"server_default": "no_iniciada"}
    )
    puntuacion: int = campo_entero(0)
    estrellas: int = campo_entero(0)
    intentos: int = campo_entero(0)
    pistas_usadas: int = campo_entero(0)
    tiempo_activo_s: int = campo_entero(0)
    # "Guardar y seguir más tarde": posición, reto actual, cofres, retos superados.
    checkpoint: dict[str, Any] | None = Field(default=None, sa_type=JSONB)
    resumen: str | None = campo_texto(default=None)  # generado al completar la sala
    completada_en: datetime | None = campo_fecha_opcional()
    actualizado_en: datetime = campo_fecha(al_actualizar=True)


class Intento(SQLModel, table=True):
    """HYPERTABLE. Cada respuesta enviada por un alumno a un reto."""

    __tablename__ = "intentos"
    __table_args__ = (
        sa.CheckConstraint("nivel_pista BETWEEN 0 AND 3", name="nivel_pista"),
        sa.Index("ix_intentos_sala_id_ts", "sala_id", sa.text("ts DESC")),  # dashboard de una sala
        sa.Index("ix_intentos_alumno_id_ts", "alumno_id", sa.text("ts DESC")),  # historial de un alumno
    )

    ts: datetime = campo_ts()
    id: uuid.UUID = campo_id()
    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE")
    sala_id: uuid.UUID = Field(foreign_key="salas.id", ondelete="CASCADE")
    # SET NULL: si el profe borra un reto al editar la sala, el intento se
    # conserva para las estadísticas.
    reto_id: uuid.UUID | None = Field(default=None, foreign_key="retos.id", ondelete="SET NULL")
    sala_version: int  # para no mezclar estadísticas de versiones distintas
    respuesta: dict[str, Any] = campo_jsonb_vacio()  # lo que envió el alumno
    correcto: bool
    # Concepto que revela el fallo. NULL si es correcto o no se sabe.
    concepto_error_id: uuid.UUID | None = Field(
        default=None, foreign_key="conceptos.id", ondelete="SET NULL"
    )
    nivel_pista: int = campo_entero(0)  # pista que tenía vista al responder (0 = ninguna)
    duracion_ms: int | None = None


class Evento(SQLModel, table=True):
    """HYPERTABLE. Lo que pasa en una sala: entrar, salir, caer al vacío…

    Las posiciones del modo fantasma NO se guardan aquí: viven en memoria
    en el servidor de WebSockets. Solo se registran entrar y salir.
    """

    __tablename__ = "eventos"
    __table_args__ = (
        sa.CheckConstraint(en_lista("tipo", TIPOS_EVENTO), name="tipo"),
        sa.Index("ix_eventos_sala_id_ts", "sala_id", sa.text("ts DESC")),
    )

    ts: datetime = campo_ts()
    # El documento no le pone id, pero SQLModel exige una clave primaria.
    id: uuid.UUID = campo_id()
    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="CASCADE")
    sala_id: uuid.UUID = Field(foreign_key="salas.id", ondelete="CASCADE")
    tipo: str = campo_texto()
    payload: dict[str, Any] = campo_jsonb_vacio()  # p. ej. {"indice": 5} en una caída


class MemoriaAlumno(SQLModel, table=True):
    """Lo que el agente de pistas recuerda de cada alumno entre sesiones:
    cuántas veces ha fallado y acertado cada concepto."""

    __tablename__ = "memoria_alumno"

    alumno_id: uuid.UUID = Field(foreign_key="usuarios.id", primary_key=True, ondelete="CASCADE")
    concepto_id: uuid.UUID = Field(
        foreign_key="conceptos.id", primary_key=True, ondelete="CASCADE"
    )
    fallos: int = campo_entero(0)
    aciertos: int = campo_entero(0)
    ultima_vez: datetime | None = campo_fecha_opcional()
    superado: bool = Field(default=False, sa_column_kwargs={"server_default": sa.false()})
