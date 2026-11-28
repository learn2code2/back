"""Piezas comunes a todos los modelos.

Por qué cada campo lleva un valor por defecto en Python *y* en la base de datos:
- En Python (default_factory): el objeto tiene id y fecha nada más crearlo,
  antes de guardarlo, y SQLModel no envía NULL al INSERT.
- En la base de datos (server_default): si alguien inserta con SQL a mano
  (el seed, una consulta en el SQL Editor de Tiger), el valor se rellena igual.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

# Convención de nombres para índices y restricciones. Con nombres fijos,
# Alembic puede borrarlos o modificarlos después (sin nombre no podría).
# Ej.: CheckConstraint(..., name="rol") en la tabla usuarios → ck_usuarios_rol
SQLModel.metadata.naming_convention = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def ahora_utc() -> datetime:
    return datetime.now(UTC)


def campo_id() -> Any:
    """Clave primaria uuid generada con gen_random_uuid()."""
    return Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        sa_column_kwargs={"server_default": sa.text("gen_random_uuid()")},
    )


def campo_fecha(*, al_actualizar: bool = False) -> Any:
    """timestamptz NOT NULL DEFAULT now(). Con al_actualizar se renueva en cada UPDATE."""
    kwargs: dict[str, Any] = {"server_default": sa.func.now()}
    if al_actualizar:
        kwargs["onupdate"] = ahora_utc
    return Field(
        default_factory=ahora_utc,
        sa_type=sa.DateTime(timezone=True),
        nullable=False,
        sa_column_kwargs=kwargs,
    )


def campo_fecha_opcional() -> Any:
    """timestamptz que puede ser NULL (p. ej. 'completada_en' hasta que ocurra)."""
    return Field(default=None, sa_type=sa.DateTime(timezone=True), nullable=True)


def campo_texto(**kwargs: Any) -> Any:
    """Columna `text`. SQLModel usaría VARCHAR por defecto; en Postgres rinden
    igual, pero usamos text para que el esquema coincida con el diseño."""
    return Field(sa_type=sa.Text, **kwargs)


def campo_jsonb_vacio() -> Any:
    """jsonb NOT NULL DEFAULT '{}'."""
    return Field(
        default_factory=dict,
        sa_type=JSONB,
        nullable=False,
        sa_column_kwargs={"server_default": sa.text("'{}'::jsonb")},
    )


def campo_entero(defecto: int) -> Any:
    """int NOT NULL con valor por defecto."""
    return Field(
        default=defecto,
        nullable=False,
        sa_column_kwargs={"server_default": sa.text(str(defecto))},
    )


def en_lista(columna: str, valores: tuple[str, ...]) -> str:
    """Texto de un CHECK del tipo `columna IN ('a', 'b')`.
    Usamos text + CHECK en vez de ENUM de Postgres: añadir un valor nuevo
    es cambiar una restricción, no recrear un tipo."""
    lista = ", ".join(f"'{v}'" for v in valores)
    return f"{columna} IN ({lista})"


def campo_ts() -> Any:
    """Columna de tiempo `ts` de una hypertable (timestamptz NOT NULL DEFAULT now()).

    Forma parte de la clave primaria porque TimescaleDB obliga a que toda
    PK o UNIQUE de una hypertable incluya la columna de partición: cada
    chunk (trozo de tiempo) es una tabla aparte y la unicidad solo puede
    comprobarse dentro de un chunk.
    """
    return Field(
        default_factory=ahora_utc,
        primary_key=True,
        sa_type=sa.DateTime(timezone=True),
        sa_column_kwargs={"server_default": sa.func.now()},
    )
