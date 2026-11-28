"""Modelos SQLModel (tablas).

Alembic compara `SQLModel.metadata` con la base de datos para generar
migraciones. Para que vea una tabla, su módulo tiene que importarse aquí.
`base` va primero porque define la convención de nombres de restricciones.
"""

from sqlmodel import SQLModel

from app.models import base  # noqa: F401  (convención de nombres)
from app.models.actividad import Evento, Intento, MemoriaAlumno, ProgresoSala
from app.models.comunicacion import Feedback, Mensaje
from app.models.contenido import Asset, Concepto, Pista, Reto, Sala, Teoria
from app.models.rag import Documento, Fragmento, Generacion
from app.models.usuarios import Curso, Inscripcion, Usuario

__all__ = [
    "SQLModel",
    "Asset",
    "Concepto",
    "Curso",
    "Documento",
    "Evento",
    "Feedback",
    "Fragmento",
    "Generacion",
    "Inscripcion",
    "Intento",
    "MemoriaAlumno",
    "Mensaje",
    "Pista",
    "ProgresoSala",
    "Reto",
    "Sala",
    "Teoria",
    "Usuario",
]
