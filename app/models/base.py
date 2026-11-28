"""Shared column helpers for every table."""

import secrets
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def new_id(prefix: str) -> str:
    """Prefixed random id, e.g. `art_k3m9x2p7q4ab`."""
    return f"{prefix}_" + "".join(secrets.choice(ALPHABET) for _ in range(12))


def id_field(prefix: str) -> Any:
    return Field(default_factory=lambda: new_id(prefix), primary_key=True)


def created_at_field() -> Any:
    return Field(
        default=None,
        sa_column=sa.Column(
            sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def updated_at_field() -> Any:
    return Field(
        default=None,
        sa_column=sa.Column(
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
        ),
    )


def jsonb_field(nullable: bool = True) -> Any:
    return Field(default=None, sa_column=sa.Column(JSONB, nullable=nullable))


def one_of(column: str, values: tuple[str, ...]) -> str:
    """SQL for a CHECK constraint that limits a text column to a list of values."""
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


Timestamp = datetime | None
