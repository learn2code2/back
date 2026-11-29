"""Narration audio generated with ElevenLabs, shared by every student of the subject."""

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import Timestamp, created_at_field, updated_at_field


class SpeechClip(SQLModel, table=True):
    """One mp3 per narrated text. `id` is the SHA-256 (hex) of the text, as the player computes it.

    Generating it again with another voice replaces it: students always hear the latest one.
    """

    __tablename__ = "speech_clips"

    id: str = Field(primary_key=True, max_length=64)
    voice_id: str
    model_id: str
    chars: int
    audio: bytes = Field(sa_column=sa.Column(sa.LargeBinary, nullable=False))
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()
