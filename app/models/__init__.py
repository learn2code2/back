"""Modelos SQLModel (tablas).

Alembic compara `SQLModel.metadata` con la base de datos para generar
migraciones. Para que vea una tabla, su módulo tiene que importarse aquí.
"""

from sqlmodel import SQLModel

__all__ = ["SQLModel"]
