"""Generación de salas con IA a partir de los apuntes del profe (RAG).

Flujo: el profe sube un documento → se trocea en fragmentos → cada fragmento
se convierte en un embedding (vector de 1536 números que representa su
significado) → al generar una sala se buscan los fragmentos más parecidos
al tema pedido y se pasan al LLM como contexto.
"""

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import ARRAY
from sqlmodel import Field, SQLModel

from app.models.base import campo_fecha, campo_id, campo_texto

# Dimensión de text-embedding-3-small. Si cambiamos de modelo, cambia esto
# (y hace falta una migración y recalcular los embeddings).
DIMENSION_EMBEDDING = 1536


class Documento(SQLModel, table=True):
    __tablename__ = "documentos"

    id: uuid.UUID = campo_id()
    curso_id: uuid.UUID = Field(foreign_key="cursos.id", ondelete="CASCADE", index=True)
    nombre: str = campo_texto()
    storage_key: str = campo_texto()  # el fichero original está en Object Storage
    subido_en: datetime = campo_fecha()


class Fragmento(SQLModel, table=True):
    __tablename__ = "fragmentos"
    __table_args__ = (
        sa.UniqueConstraint("documento_id", "orden"),
        # Índice HNSW: permite buscar los vectores más cercanos sin comparar
        # contra todos (búsqueda aproximada, muy rápida).
        # vector_cosine_ops → la distancia es la del coseno (operador <=>),
        # la recomendada para los embeddings de OpenAI.
        sa.Index(
            "ix_fragmentos_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: uuid.UUID = campo_id()
    documento_id: uuid.UUID = Field(foreign_key="documentos.id", ondelete="CASCADE")
    orden: int
    texto: str = campo_texto()
    # NULL mientras no se ha calculado el embedding.
    embedding: Any = Field(default=None, sa_type=Vector(DIMENSION_EMBEDDING), nullable=True)


class Generacion(SQLModel, table=True):
    """Trazabilidad: de qué prompt y qué fragmentos salió cada sala generada."""

    __tablename__ = "generaciones"

    id: uuid.UUID = campo_id()
    sala_id: uuid.UUID = Field(foreign_key="salas.id", ondelete="CASCADE", index=True)
    prompt: str = campo_texto()
    # Array de ids en vez de tabla intermedia: solo se consulta para auditar,
    # no hace falta hacer JOIN ni integridad referencial.
    fragmentos_usados: list[uuid.UUID] = Field(
        default_factory=list,
        sa_type=ARRAY(sa.Uuid),
        nullable=False,
        sa_column_kwargs={"server_default": sa.text("'{}'::uuid[]")},
    )
    modelo: str = campo_texto()  # p. ej. 'gpt-4.1'
    creado_en: datetime = campo_fecha()
