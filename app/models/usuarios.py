"""Usuarios, cursos e inscripciones."""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import (
    campo_fecha,
    campo_id,
    campo_jsonb_vacio,
    campo_texto,
    en_lista,
)

ROLES = ("profe", "alumno")
LENGUAJES = ("python", "kotlin")
ESTADOS_INSCRIPCION = ("activa", "baja")


class Usuario(SQLModel, table=True):
    __tablename__ = "usuarios"
    __table_args__ = (sa.CheckConstraint(en_lista("rol", ROLES), name="rol"),)

    id: uuid.UUID = campo_id()
    # El "sub" del token de Auth0 identifica al usuario. No guardamos contraseñas.
    auth0_sub: str = campo_texto(unique=True)
    email: str | None = campo_texto(default=None)
    nombre: str = campo_texto()
    rol: str = campo_texto()
    # {alto_contraste, tipografia_legible, narracion, velocidad_voz}
    accesibilidad: dict[str, Any] = campo_jsonb_vacio()
    creado_en: datetime = campo_fecha()


class Curso(SQLModel, table=True):
    __tablename__ = "cursos"
    __table_args__ = (
        sa.CheckConstraint(en_lista("lenguaje", LENGUAJES), name="lenguaje"),
        # 6 caracteres en mayúsculas o dígitos, p. ej. K7Q2MX
        sa.CheckConstraint("codigo_union ~ '^[A-Z0-9]{6}$'", name="codigo_union"),
    )

    id: uuid.UUID = campo_id()
    # RESTRICT: no se puede borrar un profe que tenga cursos (evita perderlos sin querer).
    profe_id: uuid.UUID = Field(foreign_key="usuarios.id", ondelete="RESTRICT", index=True)
    nombre: str = campo_texto()
    descripcion: str | None = campo_texto(default=None)
    codigo_union: str = campo_texto(unique=True)
    lenguaje: str = campo_texto(
        default="python", sa_column_kwargs={"server_default": "python"}
    )
    creado_en: datetime = campo_fecha()


class Inscripcion(SQLModel, table=True):
    __tablename__ = "inscripciones"
    __table_args__ = (
        sa.CheckConstraint(en_lista("estado", ESTADOS_INSCRIPCION), name="estado"),
    )

    # PK compuesta: un alumno solo puede estar inscrito una vez en cada curso.
    # CASCADE: si se borra el curso o el alumno, su inscripción ya no tiene sentido.
    curso_id: uuid.UUID = Field(foreign_key="cursos.id", primary_key=True, ondelete="CASCADE")
    alumno_id: uuid.UUID = Field(
        foreign_key="usuarios.id", primary_key=True, ondelete="CASCADE", index=True
    )
    inscrito_en: datetime = campo_fecha()
    estado: str = campo_texto(default="activa", sa_column_kwargs={"server_default": "activa"})
