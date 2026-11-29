"""AI generation of a whole topic, in two calls.

1. `POST /topics/:id/plan`: the AI proposes the artifacts (title, kind, goal, prerequisites).
   Nothing is saved; the teacher reviews and edits the plan.
2. `POST /topics/:id/generate` with the (edited) plan: starts a job that writes every artifact,
   validates it and, at the end, saves them at the end of the topic with their prerequisites.
   `GET /generation-jobs/:id` reports how it goes.

Jobs live in memory: enough for one server instance. A restart loses running jobs.
"""

import asyncio
from collections.abc import Callable
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from app.config import Settings, get_settings
from app.db import get_engine
from app.deps import SessionDep, Teacher
from app.models import Artifact, Topic, User
from app.models.base import new_id
from app.routes.ai import HttpDep
from app.routes.materials import own_materials
from app.services import generation
from app.services.generation import ArtifactResult, Plan, PlanItem, TopicContext
from app.services.materials import materials_prompt
from app.services.openai_client import OpenAIError
from app.world import (
    apply_document,
    check_owner,
    get_subject,
    get_topic,
    place,
    set_prerequisites,
    topic_artifacts,
)

router = APIRouter(tags=["generation"])

MAX_ARTIFACTS = 8
PARALLEL = 3
MAX_JOBS = 100


def get_session_factory() -> Callable[[], Session]:
    """How the background job opens its own session (tests replace it)."""
    return lambda: Session(get_engine())


SessionFactory = Annotated[Callable[[], Session], Depends(get_session_factory)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class TopicRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    material_ids: list[str] = Field(default=[], max_length=20)
    locale: Literal["ca", "es", "en"] | None = None  # omitted: the teacher's locale
    language: str = Field(default="python", min_length=1, max_length=40)


class PlanIn(TopicRequest):
    max_artifacts: int = Field(default=5, ge=1, le=MAX_ARTIFACTS)


class GenerateIn(TopicRequest):
    artifacts: list[PlanItem] = Field(min_length=1, max_length=MAX_ARTIFACTS)


class JobItem(BaseModel):
    title: str
    kind: str
    status: Literal["pending", "generating", "ready", "saved", "failed"] = "pending"
    artifact_id: str | None = None
    errors: list[str] = []


class JobOut(BaseModel):
    id: str
    topic_id: str
    status: Literal["running", "done", "failed"] = "running"
    items: list[JobItem]
    error: str | None = None


JOBS: dict[str, tuple[str, JobOut]] = {}  # job id → (teacher id, job)


def topic_context(
    session: Session, user: User, topic_id: str, body: TopicRequest
) -> tuple[Topic, TopicContext]:
    topic = get_topic(session, topic_id)
    subject = get_subject(session, topic.subject_id)
    check_owner(user, subject)
    materials = own_materials(session, user, subject.id, body.material_ids)
    ctx = TopicContext(
        subject_title=subject.title,
        topic_title=topic.title,
        topic_description=topic.description,
        existing_titles=[a.title for a in topic_artifacts(session, topic.id)],
        locale=body.locale or user.locale or "es",
        language=body.language,
        materials=materials_prompt(materials),
    )
    return topic, ctx


def openai_failure(error: OpenAIError) -> HTTPException:
    return HTTPException(error.status, error.detail)


@router.post("/topics/{topic_id}/plan")
async def plan_topic(
    topic_id: str,
    body: PlanIn,
    user: Teacher,
    session: SessionDep,
    settings: SettingsDep,
    http: HttpDep,
) -> Plan:
    _, ctx = topic_context(session, user, topic_id, body)
    try:
        return await generation.make_plan(http, settings, ctx, body.prompt, body.max_artifacts)
    except OpenAIError as error:
        raise openai_failure(error) from error


@router.post("/topics/{topic_id}/generate", status_code=status.HTTP_202_ACCEPTED)
def generate_topic(
    topic_id: str,
    body: GenerateIn,
    user: Teacher,
    session: SessionDep,
    settings: SettingsDep,
    factory: SessionFactory,
    background: BackgroundTasks,
) -> JobOut:
    topic, ctx = topic_context(session, user, topic_id, body)
    if not settings.openai_api_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "openai_not_configured")
    plan = Plan(summary="", artifacts=generation.clean_prerequisites(body.artifacts))
    job = JobOut(
        id=new_id("job"),
        topic_id=topic.id,
        items=[JobItem(title=item.title, kind=item.kind) for item in plan.artifacts],
    )
    while len(JOBS) >= MAX_JOBS:
        JOBS.pop(next(iter(JOBS)))
    JOBS[job.id] = (user.id, job)
    background.add_task(run_job, job, ctx, plan, body.prompt, settings, factory)
    return job


@router.get("/generation-jobs/{job_id}")
def read_job(job_id: str, user: Teacher) -> JobOut:
    owner, job = JOBS.get(job_id, (None, None))
    if job is None or owner != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job_not_found")
    return job


async def run_job(
    job: JobOut,
    ctx: TopicContext,
    plan: Plan,
    prompt: str,
    settings: Settings,
    factory: Callable[[], Session],
) -> None:
    limit = asyncio.Semaphore(PARALLEL)

    async def one(http: httpx.AsyncClient, index: int) -> ArtifactResult:
        item = job.items[index]
        async with limit:
            item.status = "generating"
            try:
                result = await generation.make_artifact(http, settings, ctx, plan, index, prompt)
            except OpenAIError as error:
                result = ArtifactResult(document=None, errors=[error.detail])
            except Exception as error:  # noqa: BLE001 - one bad artifact must not stop the rest
                result = ArtifactResult(document=None, errors=[f"unexpected error: {error}"])
        item.status = "ready" if result.document else "failed"
        item.errors = result.errors
        return result

    async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=10)) as http:
        results = await asyncio.gather(*(one(http, i) for i in range(len(plan.artifacts))))
    try:
        with factory() as session:
            save_results(session, job, plan, results)
    except Exception:  # noqa: BLE001
        job.status, job.error = "failed", "save_failed"
        return
    job.status = "done" if any(item.status == "saved" for item in job.items) else "failed"


def save_results(session: Session, job: JobOut, plan: Plan, results: list[ArtifactResult]) -> None:
    """All the good artifacts at the end of the topic, in plan order, then their prerequisites."""
    topic = session.get(Topic, job.topic_id)
    if topic is None:
        raise LookupError("topic_not_found")
    rows = topic_artifacts(session, topic.id)
    created: dict[int, Artifact] = {}
    for index, result in enumerate(results):
        if result.document is None:
            continue
        artifact = Artifact(topic_id=topic.id, position=0)
        apply_document(artifact, result.document)
        place(rows, artifact, None)
        rows.append(artifact)
        session.add(artifact)
        created[index] = artifact
    session.flush()
    for index, artifact in created.items():
        wanted = [created[p].id for p in plan.artifacts[index].prerequisites if p in created]
        if wanted:
            set_prerequisites(session, artifact, topic.subject_id, wanted)
    session.commit()
    for index, artifact in created.items():
        job.items[index].status = "saved"
        job.items[index].artifact_id = artifact.id
