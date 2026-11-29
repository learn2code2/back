"""AI content generation for a whole topic: first a plan, then one artifact per plan item.

The plan uses strict structured output (a small fixed schema). Each artifact is free JSON that
goes through the validator, with the theory limits enforced; on errors the model gets them back
and tries again, up to `ATTEMPTS` times.
"""

import copy
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.artifact import FORMAT, json_schema, validate_document
from app.artifact.models import INTERACTIVE_TYPES
from app.config import Settings
from app.services.openai_client import complete

ATTEMPTS = 3
LOCALE_NAMES = {"ca": "Catalan", "es": "Spanish", "en": "English"}
SEED_DATA = Path(__file__).resolve().parent.parent / "seed_data"

TEMPLATES = """\
- Explanation (theory): `text`, `note`, `code` and `title` across a few screens.
- Animated trace (theory): `code-state` layout, `code` with `bindings` to `variable`/`array`,
  one step per executed line changing `activeLine` and the bound values, with `narration`.
- Predict during the trace (practice): an animated trace plus a hidden `choice` that a step
  shows, with `waitFor` on that step.
- Flashcards (practice): a `deck` of cards, or `card` layout with one `flashcard` per screen.
- Order the code (practice): `parsons` + `console`.
- Find the bug (practice): `code` + `find_bug` (+ `console`).
- Fill in the blank (practice): `code` with `{{b1}}` placeholders + `blank` objects (`in`).
- Multiple choice (practice): `code` or `text` + one or more `choice` objects.
- Simulate the algorithm (practice): `array` + `simulation`."""


class PlanItem(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["theory", "practice"]
    goal: str = Field(max_length=2000)
    template: str = Field(max_length=100)
    prerequisites: list[int] = []  # indexes of earlier items of the same plan


class Plan(BaseModel):
    summary: str
    artifacts: list[PlanItem]


PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "artifacts"],
    "properties": {
        "summary": {"type": "string"},
        "artifacts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["title", "kind", "goal", "template", "prerequisites"],
                "properties": {
                    "title": {"type": "string"},
                    "kind": {"type": "string", "enum": ["theory", "practice"]},
                    "goal": {"type": "string"},
                    "template": {"type": "string"},
                    "prerequisites": {"type": "array", "items": {"type": "integer"}},
                },
            },
        },
    },
}


@dataclass
class TopicContext:
    """What the AI knows about where the content goes."""

    subject_title: str
    topic_title: str
    topic_description: str
    existing_titles: list[str]
    other_topics: list[str]
    locale: str
    language: str
    materials: str = ""  # materials_prompt(...)


@dataclass
class ArtifactResult:
    document: dict[str, Any] | None
    errors: list[str] = field(default_factory=list)


def clean_prerequisites(items: list[PlanItem]) -> list[PlanItem]:
    """Only earlier items: the plan's prerequisites can never form a cycle."""
    return [
        item.model_copy(
            update={"prerequisites": sorted({p for p in item.prerequisites if 0 <= p < i})}
        )
        for i, item in enumerate(items)
    ]


def context_block(ctx: TopicContext) -> str:
    lines = [
        f"Subject: {ctx.subject_title}",
        f"Topic: {ctx.topic_title}",
        f"Topic description: {ctx.topic_description or '-'}",
        f"Artifacts already in the topic: {', '.join(ctx.existing_titles) or 'none'}",
        f"Other topics of the subject: {', '.join(ctx.other_topics) or 'none'}",
        f"Content language: {LOCALE_NAMES[ctx.locale]} (locale {ctx.locale})",
        f"Programming language for code: {ctx.language}",
    ]
    if ctx.materials:
        lines += [
            "",
            "The teacher's material. Base the content on it, follow its notation and level,",
            "and don't contradict it:",
            ctx.materials,
        ]
    return "\n".join(lines)


async def make_plan(
    http: httpx.AsyncClient,
    settings: Settings,
    ctx: TopicContext,
    prompt: str,
    max_items: int,
    previous: Plan | None = None,
) -> Plan:
    system = f"""You plan the content of one topic of a programming course for a teacher.
Content is made of artifacts. Each artifact is either:
- theory: the student only navigates screens and steps (explanations, animated traces);
- practice: the student interacts and answers (questions, ordering, blanks, finding bugs).

Templates you can use:
{TEMPLATES}

Make a sequence that teaches the topic: usually theory before the practice that uses it, from
simple to harder. At most {max_items} artifacts. Don't repeat artifacts the topic already has.
For each artifact give: title (short, in the content language), kind, goal (what it teaches
and what it contains, 1-3 sentences, specific enough to write it), template (one of the list)
and prerequisites (indexes, 0-based, of earlier artifacts of this plan the student must
complete first; usually the theory it practices). Write the summary (1-2 sentences) and every
text in the content language."""
    request = f"{context_block(ctx)}\n\nThe teacher asks:\n{prompt}"
    if previous is not None:
        request += (
            "\n\nThis is a change to the current plan below: apply what the teacher asks and keep"
            " everything they didn't ask to change (titles, order, goals). Current plan:\n"
            + previous.model_dump_json()
        )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": request},
    ]
    answer = await complete(http, settings, messages, schema=PLAN_SCHEMA, schema_name="plan")
    plan = Plan.model_validate_json(answer.text)
    return Plan(summary=plan.summary, artifacts=clean_prerequisites(plan.artifacts[:max_items]))


@lru_cache
def examples() -> tuple[str, str]:
    """A valid practice example and a theory one (the seed trace without its interaction)."""
    practice = json.loads((SEED_DATA / "pregunta.json").read_text())
    theory = json.loads((SEED_DATA / "traza-acumulador.json").read_text())
    return json.dumps(practice, ensure_ascii=False), json.dumps(
        theory_only(theory), ensure_ascii=False
    )


def theory_only(document: dict[str, Any]) -> dict[str, Any]:
    """Drop what a theory artifact may not have: interactive objects, waitFor, rules, hints."""
    doc = copy.deepcopy(document)
    doc["kind"] = "theory"
    doc.pop("hints", None)
    for screen in doc["screens"]:
        removed = {o["id"] for o in screen["objects"] if o["type"] in INTERACTIVE_TYPES}
        screen["objects"] = [o for o in screen["objects"] if o["id"] not in removed]
        screen["rules"] = []
        for step in screen.get("steps", []):
            step.pop("waitFor", None)
            step["changes"] = [c for c in step["changes"] if c["object"] not in removed]
    return doc


@lru_cache
def format_description() -> str:
    schema = json.dumps(json_schema(), separators=(",", ":"))
    practice, theory = examples()
    return f"""An artifact is a JSON document in the format "{FORMAT}" that a player renders.
Never HTML, CSS or JavaScript. Its JSON schema:
{schema}

Rules the schema can't express:
- Ids are unique: screens, objects (across the whole artifact), steps within a screen.
- Every object has a `zone` of its screen's layout: simple → main; code-state and two-columns →
  left, right, bottom; card → center. A `blank` with `in` doesn't need a zone.
- References point to objects of the same screen: code `bindings[].object`, `output` (a
  console), `blank.in` and `find_bug.in` (a code), `simulation.on` (an array), `control.target`,
  step `changes[].object` and `waitFor`, rule objects. A code `{{{{b1}}}}` placeholder needs a
  `blank` with id b1 and `in` pointing to that code.
- Step `changes` only set properties that exist for that object type, with a valid value.
- choice: at least 2 options, at least one `correct: true` (only one unless `multiple`).
- Every expected wrong answer has a `misconception` (kebab-case id, e.g. "overwrites-accumulator")
  and a `feedback` that explains the mistake without giving the answer.
- `find_bug.bugLine` is a line (1-based) of its code; parsons `solutions` use line ids.
- theory: only `title`, `text`, `note`, `image`, `arrow`, `code`, `variable`, `array`, `stack`,
  `console`, `trace_table`; no `waitFor`; no `hints`; rules only on enter_step/enter_screen
  with show, hide, set, highlight, go_to_step, go_to_screen or next. Give every step a
  `narration` (one or two clear sentences meant to be read aloud).
- practice: interactive objects, `waitFor`, `hints` (from vaguest to most specific, never
  revealing the answer), `completion: "all_interactives_solved"`.
- The student never writes code from scratch: they read, predict, order, complete or find bugs.
- Trace step values must be exactly right; steps you write have `origin: "manual"`.

A practice example:
{practice}

A theory example:
{theory}"""


def artifact_messages(
    ctx: TopicContext, plan: Plan, index: int, prompt: str
) -> list[dict[str, str]]:
    item = plan.artifacts[index]
    outline = "\n".join(
        f"{i}. [{a.kind}] {a.title}: {a.goal}" for i, a in enumerate(plan.artifacts)
    )
    system = f"""You write one artifact of a programming course for a teacher.
Answer only with the artifact's JSON document.

{format_description()}"""
    user = f"""{context_block(ctx)}

The teacher asked for the topic:
{prompt}

The plan of the topic:
{outline}

Write artifact {index}: "{item.title}"
Kind: {item.kind}
Template: {item.template}
Goal: {item.goal}

Use "title": {json.dumps(item.title, ensure_ascii=False)}, "kind": "{item.kind}",
"locale": "{ctx.locale}", "language": {json.dumps(ctx.language)}. All texts in
{LOCALE_NAMES[ctx.locale]}. Keep it focused: 1-5 screens."""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def normalize(document: Any, item: PlanItem, ctx: TopicContext) -> Any:
    """Fix the fields the plan already decided, whatever the model wrote."""
    if isinstance(document, dict) and isinstance(document.get("document"), dict):
        document = document["document"]
    if isinstance(document, dict):
        document.update(
            format=FORMAT,
            title=item.title,
            kind=item.kind,
            locale=ctx.locale,
            language=ctx.language,
        )
        document.pop("id", None)
    return document


async def make_artifact(
    http: httpx.AsyncClient,
    settings: Settings,
    ctx: TopicContext,
    plan: Plan,
    index: int,
    prompt: str,
) -> ArtifactResult:
    item = plan.artifacts[index]
    messages = artifact_messages(ctx, plan, index, prompt)
    errors: list[str] = []
    document: Any = None
    for _ in range(ATTEMPTS):
        answer = await complete(http, settings, messages)
        try:
            document = normalize(json.loads(answer.text), item, ctx)
        except json.JSONDecodeError:
            document, errors = None, ["the answer is not valid JSON"]
        else:
            errors = validate_document(document, enforce_kind=True)
        if not errors:
            return ArtifactResult(document=document)
        messages += [
            {"role": "assistant", "content": answer.text},
            {
                "role": "user",
                "content": "The document doesn't pass validation. Fix these errors and answer "
                "with the whole corrected document:\n- " + "\n- ".join(errors[:40]),
            },
        ]
    return ArtifactResult(document=None, errors=errors)
