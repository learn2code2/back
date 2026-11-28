from typing import Any

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from app.models.base import (
    Timestamp,
    created_at_field,
    id_field,
    jsonb_field,
    one_of,
    updated_at_field,
)

ROLES = ("teacher", "student")
LOCALES = ("ca", "es", "en")


class User(SQLModel, table=True):
    """Teachers and students. `role` stays null until the user picks it on first login."""

    __tablename__ = "users"
    __table_args__ = (
        sa.CheckConstraint(one_of("role", ROLES), name="ck_users_role"),
        sa.CheckConstraint(one_of("locale", LOCALES), name="ck_users_locale"),
        sa.UniqueConstraint("oauth_provider", "oauth_subject", name="uq_users_oauth"),
    )

    id: str = id_field("usr")
    name: str
    email: str | None = Field(default=None, unique=True)
    role: str | None = None
    oauth_provider: str | None = None
    oauth_subject: str | None = None
    avatar: dict[str, Any] | None = jsonb_field()
    locale: str = Field(default="ca", sa_column_kwargs={"server_default": "ca"})
    created_at: Timestamp = created_at_field()
    updated_at: Timestamp = updated_at_field()
