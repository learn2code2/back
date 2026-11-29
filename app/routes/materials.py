"""The teacher's material for a subject: upload, list and delete. Only its teacher sees it."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.deps import SessionDep, Teacher
from app.models import Material
from app.services.materials import MAX_FILE_BYTES, ExtractionError, extract_text
from app.world import check_owner, get_subject

router = APIRouter(tags=["materials"])


class MaterialOut(BaseModel):
    id: str
    subject_id: str
    filename: str
    content_type: str
    size_bytes: int
    chars: int
    created_at: datetime | None


def material_out(material: Material) -> MaterialOut:
    return MaterialOut(
        id=material.id,
        subject_id=material.subject_id,
        filename=material.filename,
        content_type=material.content_type,
        size_bytes=material.size_bytes,
        chars=len(material.text),
        created_at=material.created_at,
    )


def own_materials(
    session: Session, user: Teacher, subject_id: str, ids: list[str]
) -> list[Material]:
    """The teacher's materials of that subject, in the order asked (for the AI routes)."""
    check_owner(user, get_subject(session, subject_id))
    if not ids:
        return []
    found = {
        m.id: m
        for m in session.exec(
            select(Material).where(Material.subject_id == subject_id, Material.id.in_(ids))
        ).all()
    }
    if len(found) != len(set(ids)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "material_not_found")
    return [found[i] for i in dict.fromkeys(ids)]


@router.get("/subjects/{subject_id}/materials")
def list_materials(subject_id: str, user: Teacher, session: SessionDep) -> list[MaterialOut]:
    check_owner(user, get_subject(session, subject_id))
    rows = session.exec(
        select(Material).where(Material.subject_id == subject_id).order_by(Material.created_at)
    ).all()
    return [material_out(m) for m in rows]


@router.post("/subjects/{subject_id}/materials", status_code=status.HTTP_201_CREATED)
async def upload_material(
    subject_id: str, file: UploadFile, user: Teacher, session: SessionDep
) -> MaterialOut:
    check_owner(user, get_subject(session, subject_id))
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "file_too_large")
    filename = (file.filename or "material").strip()[:200] or "material"
    try:
        text = extract_text(filename, data)
    except ExtractionError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, error.code) from error
    material = Material(
        subject_id=subject_id,
        filename=filename,
        content_type=file.content_type or "application/octet-stream",
        size_bytes=len(data),
        text=text,
    )
    session.add(material)
    session.commit()
    session.refresh(material)
    return material_out(material)


@router.delete("/materials/{material_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_material(material_id: str, user: Teacher, session: SessionDep) -> Response:
    material = session.get(Material, material_id)
    if material is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "material_not_found")
    check_owner(user, get_subject(session, material.subject_id))
    session.delete(material)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
