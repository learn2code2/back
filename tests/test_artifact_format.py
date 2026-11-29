import copy
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.artifact import validate_document
from tests.conftest import login_as

EXAMPLES = sorted(Path("app/seed_data").glob("*.json"))


def example(name: str) -> dict:
    return json.loads(Path(f"app/seed_data/{name}.json").read_text())


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_examples_are_valid(path: Path) -> None:
    assert validate_document(json.loads(path.read_text())) == []


def test_shape_errors_name_the_place() -> None:
    doc = example("pregunta")
    doc["screens"][0]["objects"][0]["visible"] = "yes"
    doc["screens"][0]["objects"].append({"id": "x1", "type": "widget", "zone": "main"})
    errors = validate_document(doc)
    assert any(e.startswith("screens[0].objects[0]") for e in errors)
    assert any("widget" in e for e in errors)


def test_cross_references() -> None:
    doc = example("encuentra-bug")
    bug = next(o for o in doc["screens"][0]["objects"] if o["type"] == "find_bug")
    bug["bugLine"] = 99
    doc["screens"][0]["steps"].append(
        {"id": "sx", "changes": [{"object": "nope", "property": "value", "value": 1}]}
    )
    errors = validate_document(doc)
    assert any("bugLine" in e for e in errors)
    assert any("nope doesn't exist" in e for e in errors)


def test_step_values_follow_the_object_model() -> None:
    doc = example("pregunta")
    first = doc["screens"][0]["objects"][0]
    doc["screens"][0]["steps"].append(
        {"id": "sx", "changes": [{"object": first["id"], "property": "visible", "value": "no"}]}
    )
    assert any("sx" in e and "value" in e for e in validate_document(doc))


def test_theory_limits_only_when_enforced() -> None:
    doc = example("traza-acumulador")  # theory with a question in it
    assert validate_document(doc) == []
    errors = validate_document(doc, enforce_kind=True)
    assert any("choice is interactive" in e for e in errors)
    practice = copy.deepcopy(doc) | {"kind": "practice"}
    assert validate_document(practice, enforce_kind=True) == []


def test_schema_endpoint(client: TestClient) -> None:
    schema = client.get("/schema").json()
    assert schema["title"] == "ArtifactDocument"
    assert "screens" in schema["properties"]


def test_validate_endpoint(client: TestClient) -> None:
    assert client.post("/artifacts/validate", json={"document": {}}).status_code == 401
    login_as(client, "usr_demoteacher")
    ok = client.post("/artifacts/validate", json={"document": example("pregunta")}).json()
    assert ok == {"valid": True, "errors": []}
    bad = client.post("/artifacts/validate", json={"document": {"format": "x"}}).json()
    assert not bad["valid"] and bad["errors"]
