"""The teacher's material (PDFs, documents, notes) that the AI uses to write the content.

Only the extracted text is kept, in the database: the hosting disk is not persistent.
"""

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import Timestamp, created_at_field, id_field


class Material(SQLModel, table=True):
    __tablename__ = "materials"

    id: str = id_field("mat")
    subject_id: str = Field(foreign_key="subjects.id", ondelete="CASCADE", index=True)
    filename: str
    content_type: str
    size_bytes: int
    text: str = Field(sa_column=sa.Column(sa.Text, nullable=False))
    created_at: Timestamp = created_at_field()
