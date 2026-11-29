"""AI generation of several artifacts at once, for the editor's chat.

1. `POST /subjects/:id/plan`: the AI proposes the artifacts (title, kind, goal, prerequisites)
   for an existing topic (`topic_id`) or a new one (`new_topic`). With `previous_plan` it changes
   that plan as the teacher asks. Nothing is saved.
2. `POST /subjects/:id/generate` with the plan: starts a job that writes every artifact,
   validates it and, at the end, saves them at the end of the topic with their prerequisites.
   A new topic is only created then, if at least one artifact came out well.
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
from app.models import Artifact, Subject, Topic, User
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
    place,
    set_prerequisites,
    subject_topics,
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


class NewTopic(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class TopicRequest(BaseModel):
    """Where the artifacts go: `topic_id` (an existing topic) or `new_topic`, one of them."""

    prompt: str = Field(min_length=1, max_length=4000)
    topic_id: str | None = None
    new_topic: NewTopic | None = None
    material_ids: list[str] = Field(default=[], max_length=20)
    locale: Literal["ca", "es", "en"] | None = None  # omitted: the teacher's locale
    language: str = Field(default="python", min_length=1, max_length=40)


class PlanIn(TopicRequest):
    max_artifacts: int = Field(default=5, ge=1, le=MAX_ARTIFACTS)
    previous_plan: Plan | None = None  # change this plan instead of making a new one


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
    subject_id: str
    topic_id: str | None  # None until a new topic is created at the end
    topic_title: str
    status: Literal["running", "done", "failed"] = "running"
    items: list[JobItem]
    error: str | None = None


JOBS: dict[str, tuple[str, JobOut]] = {}  # job id → (teacher id, job)


def destination(session: Session, subject: Subject, body: TopicRequest) -> Topic | None:
    """The existing topic, or None for a new one. Exactly one of them must be given."""
    if (body.topic_id is None) == (body.new_topic is None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "topic_or_new_topic_required")
    if body.topic_id is None:
        return None
    topic = session.get(Topic, body.topic_id)
    if topic is None or topic.subject_id != subject.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "topic_not_found")
    return topic


def topic_context(
    session: Session, user: User, subject_id: str, body: TopicRequest
) -> tuple[Subject, Topic | None, TopicContext]:
    subject = get_subject(session, subject_id)
    check_owner(user, subject)
    topic = destination(session, subject, body)
    materials = own_materials(session, user, subject.id, body.material_ids)
    new = body.new_topic
    ctx = TopicContext(
        subject_title=subject.title,
        topic_title=topic.title if topic else new.title.strip(),  # type: ignore[union-attr]
        topic_description=topic.description if topic else new.description.strip(),  # type: ignore[union-attr]
        existing_titles=[a.title for a in topic_artifacts(session, topic.id)] if topic else [],
        other_topics=[
            t.title
            for t in subject_topics(session, subject.id)
            if topic is None or t.id != topic.id
        ],
        locale=body.locale or user.locale or "es",
        language=body.language,
        materials=materials_prompt(materials),
    )
    return subject, topic, ctx


@router.post("/subjects/{subject_id}/plan")
async def plan_artifacts(
    subject_id: str,
    body: PlanIn,
    user: Teacher,
    session: SessionDep,
    settings: SettingsDep,
    http: HttpDep,
) -> Plan:
    _, _, ctx = topic_context(session, user, subject_id, body)
    try:
        return await generation.make_plan(
            http, settings, ctx, body.prompt, body.max_artifacts, body.previous_plan
        )
    except OpenAIError as error:
        raise HTTPException(error.status, error.detail) from error


@router.post("/subjects/{subject_id}/generate", status_code=status.HTTP_202_ACCEPTED)
def generate_artifacts(
    subject_id: str,
    body: GenerateIn,
    user: Teacher,
    session: SessionDep,
    settings: SettingsDep,
    factory: SessionFactory,
    background: BackgroundTasks,
) -> JobOut:
    subject, topic, ctx = topic_context(session, user, subject_id, body)
    if not settings.openai_api_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "openai_not_configured")
    plan = Plan(summary="", artifacts=generation.clean_prerequisites(body.artifacts))
    job = JobOut(
        id=new_id("job"),
        subject_id=subject.id,
        topic_id=topic.id if topic else None,
        topic_title=ctx.topic_title,
        items=[JobItem(title=item.title, kind=item.kind) for item in plan.artifacts],
    )
    while len(JOBS) >= MAX_JOBS:
        JOBS.pop(next(iter(JOBS)))
    JOBS[job.id] = (user.id, job)
    background.add_task(run_job, job, body.new_topic, ctx, plan, body.prompt, settings, factory)
    return job


@router.get("/generation-jobs/{job_id}")
def read_job(job_id: str, user: Teacher) -> JobOut:
    owner, job = JOBS.get(job_id, (None, None))
    if job is None or owner != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job_not_found")
    return job


async def run_job(
    job: JobOut,
    new_topic: NewTopic | None,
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
    if not any(result.document for result in results):
        job.status = "failed"
        return
    try:
        with factory() as session:
            save_results(session, job, new_topic, plan, results)
    except Exception:  # noqa: BLE001
        job.status, job.error = "failed", "save_failed"
        return
    job.status = "done"


def save_results(
    session: Session,
    job: JobOut,
    new_topic: NewTopic | None,
    plan: Plan,
    results: list[ArtifactResult],
) -> None:
    """The good artifacts at the end of the topic (created now if new), then prerequisites."""
    if job.topic_id is None:
        topic = Topic(
            subject_id=job.subject_id,
            position=0,
            title=new_topic.title.strip(),  # type: ignore[union-attr]
            description=new_topic.description.strip(),  # type: ignore[union-attr]
        )
        place(subject_topics(session, job.subject_id), topic, None)
        session.add(topic)
        session.flush()
    else:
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
    job.topic_id = topic.id
    for index, artifact in created.items():
        job.items[index].status = "saved"
        job.items[index].artifact_id = artifact.id
