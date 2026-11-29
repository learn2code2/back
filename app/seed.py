"""Demo users and a demo subject for the demo login. Idempotent: `uv run python -m app.seed`.

The demo subject belongs to the demo teacher, has the fixed join code `PRG-4K7` and both
demo students enrolled. Its documents are the front's examples, copied to `seed_data/`.
It is only created when missing: edits made to it later are kept.
"""

import json
from pathlib import Path

from sqlmodel import Session

from app.db import get_engine
from app.models import Artifact, ArtifactPrerequisite, Enrollment, Subject, Topic, User
from app.world import apply_document

SEED_DATA = Path(__file__).parent / "seed_data"

DEMO_USERS = [
    User(id="usr_demoteacher", name="Demo Teacher", role="teacher"),
    User(id="usr_demostudent1", name="Demo Student 1", role="student"),
    User(id="usr_demostudent2", name="Demo Student 2", role="student"),
]

DEMO_SUBJECT = Subject(
    id="sub_demo",
    teacher_id="usr_demoteacher",
    title="Programación 1",
    description="Asignatura de demo: acumuladores, listas y funciones.",
    join_code="PRG-4K7",
)
DEMO_STUDENTS = ["usr_demostudent1", "usr_demostudent2"]

# (topic id, title, description, [(artifact id, seed file)])
DEMO_TOPICS = [
    (
        "top_demo1",
        "El acumulador",
        "Bucles que van sumando.",
        [
            ("art_demo11", "traza-acumulador.json"),
            ("art_demo12", "pregunta.json"),
            ("art_demo13", "completa-hueco.json"),
        ],
    ),
    (
        "top_demo2",
        "Listas",
        "Recorrer y ordenar listas.",
        [
            ("art_demo21", "explorable-suma.json"),
            ("art_demo22", "ordena-codigo.json"),
            ("art_demo23", "encuentra-bug.json"),
        ],
    ),
    (
        "top_demo3",
        "Funciones y algoritmos",
        "La pila de llamadas, trazas y la burbuja.",
        [
            ("art_demo31", "pila-funciones.json"),
            ("art_demo32", "traza-tabla.json"),
            ("art_demo33", "simula-burbuja.json"),
        ],
    ),
]
# (artifact, prerequisite). Only prerequisites lock artifacts: "Completa el hueco" after the
# accumulator's trace, and each island opens from the last artifact of the previous one.
DEMO_PREREQUISITES = [
    ("art_demo13", "art_demo11"),
    ("art_demo21", "art_demo13"),
    ("art_demo31", "art_demo23"),
]


def seed_users(session: Session) -> int:
    created = 0
    for user in DEMO_USERS:
        if session.get(User, user.id) is None:
            session.add(User.model_validate(user.model_dump()))
            created += 1
    session.commit()
    return created


def seed_demo_subject(session: Session) -> bool:
    """Creates the demo subject if missing and enrolls the demo students. True if created."""
    created = session.get(Subject, DEMO_SUBJECT.id) is None
    if created:
        # No ORM relationships: flush parents first so the foreign keys hold.
        session.add(Subject.model_validate(DEMO_SUBJECT.model_dump()))
        session.flush()
        for position, (topic_id, title, description, _) in enumerate(DEMO_TOPICS, 1):
            session.add(
                Topic(
                    id=topic_id,
                    subject_id=DEMO_SUBJECT.id,
                    position=position,
                    title=title,
                    description=description,
                )
            )
        session.flush()
        for topic_id, _, _, artifacts in DEMO_TOPICS:
            for position, (artifact_id, file) in enumerate(artifacts, 1):
                artifact = Artifact(id=artifact_id, topic_id=topic_id, position=position)
                apply_document(artifact, json.loads((SEED_DATA / file).read_text()))
                session.add(artifact)
        session.flush()
        for artifact_id, prerequisite_id in DEMO_PREREQUISITES:
            session.add(
                ArtifactPrerequisite(artifact_id=artifact_id, prerequisite_id=prerequisite_id)
            )
    for student_id in DEMO_STUDENTS:
        if session.get(Enrollment, (student_id, DEMO_SUBJECT.id)) is None:
            session.add(Enrollment(user_id=student_id, subject_id=DEMO_SUBJECT.id))
    session.commit()
    return created


def seed(session: Session) -> tuple[int, bool]:
    return seed_users(session), seed_demo_subject(session)


if __name__ == "__main__":
    with Session(get_engine()) as session:
        users, subject = seed(session)
        print(f"demo users created: {users}; demo subject created: {subject}")
