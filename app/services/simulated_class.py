"""A simulated class: realistic student events to build the dashboard and the AI on.

Also the demo fallback.

The artifacts and misconceptions mirror the front's example artifacts and the map's nine rooms,
so the data looks like what the real player sends (`docs/ACTIVITY_AND_CHAT.md`, table `events`).
Deterministic for a given seed. Print it with: `uv run python -m app.services.simulated_class`.
"""

import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

SUBJECT_ID = "sub_demo"

# Room on the map → artifact, its interactive object and the misconceptions a wrong answer carries.
ARTIFACTS: list[dict[str, Any]] = [
    {
        "id": "art_traza_acumulador",
        "title": "Cómo funciona un acumulador",
        "room_id": "1-1",
        "object_id": "q1",
        "misconceptions": ["overwrites-accumulator", "variable-does-not-change"],
    },
    {
        "id": "art_ordena",
        "title": "Ordena: sumar una lista",
        "room_id": "1-2",
        "object_id": "p1",
        "misconceptions": ["overwrites-accumulator", "range-over-list"],
    },
    {
        "id": "art_hueco_run",
        "title": "Completa y ejecuta: la suma",
        "room_id": "1-3",
        "object_id": "b1",
        "misconceptions": ["overwrites-accumulator"],
    },
    {
        "id": "art_pregunta",
        "title": "¿Qué imprime?",
        "room_id": "2-1",
        "object_id": "q1",
        "misconceptions": ["range-includes-end", "range-starts-at-zero"],
    },
    {
        "id": "art_bug",
        "title": "Encuentra el bug: recorrer una lista",
        "room_id": "2-2",
        "object_id": "f1",
        "misconceptions": ["blames-access-not-bounds", "initialization"],
    },
    {
        "id": "art_burbuja",
        "title": "Simula: ordenación por burbuja",
        "room_id": "2-3",
        "object_id": "sim1",
        "misconceptions": ["swaps-non-adjacent", "wrong-algorithm-step"],
    },
    {
        "id": "art_pila",
        "title": "Funciones: la pila de llamadas",
        "room_id": "3-1",
        "object_id": "q1",
        "misconceptions": ["returns-argument", "print-vs-return"],
    },
    {
        "id": "art_repaso",
        "title": "Repaso: bucles y listas",
        "room_id": "3-2",
        "object_id": "d1",
        "misconceptions": ["range-includes-end", "index-equals-length", "mod-is-division"],
    },
    {
        "id": "art_traza_tabla",
        "title": "Traza con tabla: el factorial",
        "room_id": "3-3",
        "object_id": "q1",
        "misconceptions": ["adds-instead-of-multiplies", "variable-does-not-change"],
    },
]

NAMES = [
    "Lucía Pérez",
    "Marc Soler",
    "Aitana Ruiz",
    "Pol Martí",
    "Nerea Gil",
    "Hugo Torres",
    "Júlia Vidal",
    "Izan Romero",
    "Carla Serra",
    "Daniel Ortiz",
    "Martina Font",
    "Álex Navarro",
    "Laia Costa",
    "Mario Vega",
    "Paula Roca",
    "Eric Molina",
    "Sara Ibáñez",
    "Bruno Pons",
]


@dataclass(frozen=True)
class Profile:
    name: str
    wrong_rate: float  # chance a given attempt is wrong
    rooms: tuple[int, int]  # how many rooms they reach (min, max)
    fixation: str | None = None  # a misconception they keep making
    days_ago: tuple[int, int] = (0, 1)  # when their last activity was


PROFILES = (
    [Profile("strong", 0.08, (9, 9))] * 5
    + [Profile("average", 0.3, (5, 9))] * 7
    + [Profile("accumulator", 0.25, (2, 5), fixation="overwrites-accumulator")] * 4
    + [Profile("dropout", 0.35, (2, 3), days_ago=(4, 6))] * 2
)

MAX_ATTEMPTS = 5


def generate(seed: int = 7, now: datetime | None = None) -> dict[str, Any]:
    """Students, artifacts and the events they produced, in chronological order."""
    rng = random.Random(seed)
    now = now or datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
    students = [{"id": f"usr_sim{i + 1:02d}", "name": name} for i, name in enumerate(NAMES)]
    events: list[dict[str, Any]] = []

    for student, profile in zip(students, PROFILES, strict=True):
        clock = now - timedelta(days=rng.randint(*profile.days_ago), hours=rng.randint(1, 6))
        clock -= timedelta(minutes=9 * 25)  # room for ~25 minutes per room before the last activity
        rooms = rng.randint(*profile.rooms)
        for artifact in ARTIFACTS[:rooms]:
            clock += timedelta(minutes=rng.randint(4, 12))
            completed = _play(rng, student["id"], artifact, profile, clock, events)
            if not completed:
                break  # stuck: the exam of an island stays locked, so they stop here

    events.sort(key=lambda e: e["created_at"])
    return {
        "subject_id": SUBJECT_ID,
        "now": now.isoformat(),
        "students": students,
        "artifacts": [{k: a[k] for k in ("id", "title", "room_id")} for a in ARTIFACTS],
        "events": events,
    }


def _play(
    rng: random.Random,
    user_id: str,
    artifact: dict[str, Any],
    profile: Profile,
    clock: datetime,
    events: list[dict[str, Any]],
) -> bool:
    fixated = profile.fixation in artifact["misconceptions"]
    # A fixated student barely improves between attempts: some end up stuck in that room.
    wrong_rate, learning = (0.8, 0.97) if fixated else (profile.wrong_rate, 0.85)

    def emit(kind: str, **fields: Any) -> None:
        nonlocal clock
        clock += timedelta(seconds=rng.randint(20, 90))
        events.append(
            {
                "user_id": user_id,
                "subject_id": SUBJECT_ID,
                "artifact_id": artifact["id"],
                "object_id": artifact["object_id"],
                "type": kind,
                "correct": None,
                "answer": None,
                "misconception": None,
                "data": None,
                "created_at": clock.isoformat(),
                **fields,
            }
        )

    emit("step", object_id=None, data={"screen": "s1", "step": "t1"})
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if rng.random() < wrong_rate * (learning ** (attempt - 1)):
            misconception = (
                profile.fixation
                if fixated and rng.random() < 0.85
                else rng.choice(artifact["misconceptions"])
            )
            emit("attempt", correct=False, answer={"attempt": attempt}, misconception=misconception)
            if attempt >= 2 and rng.random() < 0.5:
                emit("hint_request", object_id=None, data={"level": min(attempt - 1, 3)})
            continue
        emit("attempt", correct=True, answer={"attempt": attempt})
        if artifact["id"] == "art_repaso":
            emit("self_assessment", correct=rng.random() > profile.wrong_rate, data={"card": "c4"})
        emit("complete", object_id=None, data={"attempts": attempt})
        return True
    return False


if __name__ == "__main__":
    print(json.dumps(generate(), ensure_ascii=False, indent=2))
