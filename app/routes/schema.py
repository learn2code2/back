"""The artifact format: its JSON schema and a validator the editor can call."""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.artifact import json_schema, validate_document
from app.deps import CurrentUser

router = APIRouter(tags=["schema"])


class ValidateIn(BaseModel):
    document: Any
    enforce_kind: bool = False  # also check the limits of theory artifacts


class ValidateOut(BaseModel):
    valid: bool
    errors: list[str]


@router.get("/schema")
def artifact_schema() -> dict[str, Any]:
    """`artifact.schema.json`, generated from the Pydantic models."""
    return json_schema()


@router.post("/artifacts/validate")
def validate(body: ValidateIn, user: CurrentUser) -> ValidateOut:
    errors = validate_document(body.document, enforce_kind=body.enforce_kind)
    return ValidateOut(valid=not errors, errors=errors)
