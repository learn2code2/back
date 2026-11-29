"""AI on top of the class results: a summary for the teacher and message drafts for a student.

The teacher stays in the loop: the AI only proposes (patterns, students to review, actions, drafts);
the teacher decides and sends. OpenAI only ever sees pseudonymized, aggregated data ("Alumno 3"):
no names, no emails. The server maps pseudonyms back to real ids before answering.
"""

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.config import Settings
from app.services.class_results import ClassResults, StudentResults
from app.services.openai_client import Completion, complete

# ---------- pseudonyms ----------


def pseudonymize(results: ClassResults) -> tuple[dict[str, Any], dict[str, str]]:
    """The results without names, and pseudonym → real student id."""
    mapping: dict[str, str] = {}
    students = []
    for i, student in enumerate(results.students, start=1):
        pseudonym = f"alumno-{i}"
        mapping[pseudonym] = student.id
        data = student.model_dump(mode="json", exclude={"id", "name"})
        students.append({"id": pseudonym, **data})
    payload = results.model_dump(mode="json", exclude={"students", "subject_id"})
    payload["students"] = students
    return payload, mapping


def first_name(name: str) -> str:
    return name.split()[0] if name.strip() else name


# ---------- class summary ----------


class Pattern(BaseModel):
    title: str
    detail: str
    misconception: str | None
    artifact_ids: list[str]
    student_ids: list[str]


class StudentToReview(BaseModel):
    student_id: str
    reason: str
    suggestion: str


class Action(BaseModel):
    kind: Literal["reinforcement", "message", "review_artifact"]
    description: str
    student_ids: list[str]


class ClassSummary(BaseModel):
    headline: str
    patterns: list[Pattern]
    students_to_review: list[StudentToReview]
    actions: list[Action]


def _strict(properties: dict[str, Any]) -> dict[str, Any]:
    """Strict structured outputs: every field required, nothing extra."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


STRING = {"type": "string"}
STRINGS = {"type": "array", "items": STRING}
CLASS_SUMMARY_SCHEMA = _strict(
    {
        "headline": STRING,
        "patterns": {
            "type": "array",
            "items": _strict(
                {
                    "title": STRING,
                    "detail": STRING,
                    "misconception": {"type": ["string", "null"]},
                    "artifact_ids": STRINGS,
                    "student_ids": STRINGS,
                }
            ),
        },
        "students_to_review": {
            "type": "array",
            "items": _strict(
                {
                    "student_id": STRING,
                    "reason": STRING,
                    "suggestion": STRING,
                }
            ),
        },
        "actions": {
            "type": "array",
            "items": _strict(
                {
                    "kind": {
                        "type": "string",
                        "enum": ["reinforcement", "message", "review_artifact"],
                    },
                    "description": STRING,
                    "student_ids": STRINGS,
                }
            ),
        },
    }
)

SUMMARY_PROMPT = """Eres el asistente de un PROFESOR de programación. Analizas los resultados
de su clase y le ayudas a decidir qué hacer. Tú no actúas: propones y el profesor decide.

Recibes datos agregados de la clase (JSON). Los alumnos son seudónimos ("alumno-3"): úsalos tal cual
en los campos de ids y nunca inventes nombres.

Responde en español, breve y concreto:
- headline: una frase con lo más importante.
- patterns: 1-4 patrones reales de los datos (sobre todo misconceptions que se repiten), con los
  artifacts y alumnos afectados. Explica la causa probable, no solo el síntoma.
- students_to_review: alumnos atascados, inactivos o con un error repetido, con el motivo
  y qué hacer.
- actions: acciones concretas para el profesor: "reinforcement" (un artifact de refuerzo sobre un
  concepto), "message" (escribir a unos alumnos) o "review_artifact" (un ejercicio que quizá
  está mal planteado, p. ej. si casi nadie lo supera).
Básate solo en los datos. Si algo no se puede saber, no lo afirmes."""


async def summarize_class(
    results: ClassResults, http: httpx.AsyncClient, settings: Settings
) -> tuple[ClassSummary, Completion]:
    payload, mapping = pseudonymize(results)
    completion = await complete(
        http,
        settings,
        [
            {"role": "system", "content": SUMMARY_PROMPT},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ],
        schema=CLASS_SUMMARY_SCHEMA,
        schema_name="class_summary",
    )
    summary = ClassSummary.model_validate_json(completion.text)
    return restore_ids(summary, mapping), completion


def restore_ids(summary: ClassSummary, mapping: dict[str, str]) -> ClassSummary:
    """Pseudonyms → real ids. Ids the model made up are dropped."""

    def real(ids: list[str]) -> list[str]:
        return [mapping[i] for i in ids if i in mapping]

    for pattern in summary.patterns:
        pattern.student_ids = real(pattern.student_ids)
    for action in summary.actions:
        action.student_ids = real(action.student_ids)
    summary.students_to_review = [
        s.model_copy(update={"student_id": mapping[s.student_id]})
        for s in summary.students_to_review
        if s.student_id in mapping
    ]
    return summary


# ---------- message draft for one student ----------

DRAFT_SCHEMA = _strict({"message": STRING})
NAME_PLACEHOLDER = "{nombre}"

DRAFT_PROMPT = f"""Eres el asistente de un PROFESOR de programación. Redactas un BORRADOR de
mensaje para un alumno; el profesor lo revisará, lo editará y decidirá si lo envía.

Recibes los resultados del alumno (sin su nombre) y, a veces, una indicación del profesor.
El mensaje:
- en español, cercano y breve (3-5 frases), tuteando;
- empieza saludando con el marcador {NAME_PLACEHOLDER} (el servidor pondrá el nombre);
- reconoce algo que ha hecho bien y señala UNA cosa concreta a mejorar, basada en sus errores;
- guía sin dar la solución (una pregunta o una pista, no la respuesta);
- termina invitándole a preguntar por el chat si tiene dudas.
Responde con JSON: {{ "message": "..." }}"""


async def draft_message(
    student: StudentResults,
    artifacts: dict[str, str],
    note: str | None,
    http: httpx.AsyncClient,
    settings: Settings,
) -> tuple[str, Completion]:
    """A draft for the teacher to edit. `artifacts`: artifact id → title, to name the rooms."""
    data = student.model_dump(mode="json", exclude={"id", "name"})
    data["stuck_on"] = [artifacts.get(a, a) for a in student.stuck_on]
    context = {"alumno": data, "indicacion_del_profesor": note or None}
    completion = await complete(
        http,
        settings,
        [
            {"role": "system", "content": DRAFT_PROMPT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
        ],
        schema=DRAFT_SCHEMA,
        schema_name="message_draft",
    )
    message = json.loads(completion.text).get("message", "").strip()
    message = message.replace(NAME_PLACEHOLDER, first_name(student.name))
    return message, completion
