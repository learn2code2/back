from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import app
from app.services import class_results, simulated_class

NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)
STUDENTS = [
    {"id": "usr_a", "name": "Ana López"},
    {"id": "usr_b", "name": "Biel Puig"},
    {"id": "usr_c", "name": "Clara Sanz"},
    {"id": "usr_d", "name": "Dani Ros"},
]
ARTIFACTS = [
    {"id": "art_1", "title": "Acumulador", "room_id": "1-1"},
    {"id": "art_2", "title": "Bucles", "room_id": "1-2"},
]


def ev(user: str, artifact: str, kind: str, minutes_ago: int, **fields):
    return {
        "user_id": user,
        "artifact_id": artifact,
        "type": kind,
        "created_at": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
        **fields,
    }


EVENTS = [
    # Ana: right first time in both
    ev("usr_a", "art_1", "attempt", 50, correct=True),
    ev("usr_a", "art_1", "complete", 49),
    ev("usr_a", "art_2", "attempt", 40, correct=True),
    ev("usr_a", "art_2", "complete", 39),
    # Biel: stuck in art_1, always overwriting the accumulator
    *[
        ev(
            "usr_b",
            "art_1",
            "attempt",
            30 - i,
            correct=False,
            misconception="overwrites-accumulator",
        )
        for i in range(3)
    ],
    ev("usr_b", "art_1", "hint_request", 26),
    # Clara: gets there, but makes the same mistake three times
    *[
        ev(
            "usr_c",
            "art_1",
            "attempt",
            20 - i,
            correct=False,
            misconception="overwrites-accumulator",
        )
        for i in range(3)
    ],
    ev("usr_c", "art_1", "attempt", 16, correct=True),
    ev("usr_c", "art_1", "complete", 15),
    # Dani: did one thing a week ago
    ev("usr_d", "art_1", "attempt", 7 * 24 * 60, correct=True),
]


def compute():
    return class_results.compute("sub_x", STUDENTS, ARTIFACTS, EVENTS, NOW)


def test_student_status() -> None:
    by_id = {s.id: s for s in compute().students}
    assert by_id["usr_a"].status == "on_track" and by_id["usr_a"].completed == 2
    assert by_id["usr_b"].status == "struggling" and by_id["usr_b"].stuck_on == ["art_1"]
    assert by_id["usr_b"].hints == 1
    assert by_id["usr_c"].status == "struggling" and by_id["usr_c"].stuck_on == []
    assert by_id["usr_c"].misconceptions[0].model_dump() == {
        "id": "overwrites-accumulator",
        "count": 3,
    }
    assert by_id["usr_d"].status == "inactive"


def test_artifact_and_class_stats() -> None:
    results = compute()
    art_1 = results.artifacts[0]
    assert (art_1.started, art_1.completed, art_1.completion_rate) == (4, 2, 0.5)
    assert art_1.avg_attempts == 2.5  # Ana 1, Clara 4
    assert art_1.misconceptions[0].model_dump() == {
        "id": "overwrites-accumulator",
        "students": 2,
        "count": 6,
    }
    assert results.artifacts[1].avg_attempts == 1.0
    top = results.misconceptions[0]
    assert (top.id, top.students, top.share, top.artifacts) == (
        "overwrites-accumulator",
        2,
        0.5,
        ["art_1"],
    )


def test_simulated_class_is_realistic_and_deterministic() -> None:
    data = simulated_class.generate()
    assert data == simulated_class.generate()
    students = {s["id"] for s in data["students"]}
    artifacts = {a["id"] for a in data["artifacts"]}
    times = [e["created_at"] for e in data["events"]]
    assert times == sorted(times)
    assert all(e["user_id"] in students and e["artifact_id"] in artifacts for e in data["events"])
    assert {e["type"] for e in data["events"]} <= {
        "attempt",
        "hint_request",
        "self_assessment",
        "step",
        "complete",
    }
    results = class_results.compute(
        data["subject_id"],
        data["students"],
        data["artifacts"],
        data["events"],
        datetime.fromisoformat(data["now"]),
    )
    statuses = {s.status for s in results.students}
    assert statuses == {"on_track", "struggling", "inactive"}
    assert (
        results.misconceptions[0].id == "overwrites-accumulator"
    )  # the pattern the AI should find
    assert any(s.stuck_on for s in results.students)


def test_demo_results_endpoint() -> None:
    client = TestClient(app)
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, demo_login=True)
    try:
        data = client.get("/ai/demo/class-results").json()
        assert len(data["students"]) == 18 and len(data["artifacts"]) == 9
        app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, demo_login=False)
        assert client.get("/ai/demo/class-results").status_code == 404
    finally:
        app.dependency_overrides.clear()
