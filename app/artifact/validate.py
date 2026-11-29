"""Validation of artifact documents (ARTIFACT_SPEC.md §8).

`validate_document` returns readable errors (empty list: valid). First the shape, with the
Pydantic models; then what a schema can't say: unique ids, references between objects,
solutions that make sense and, with `enforce_kind`, the limits of theory artifacts.
"""

import re
from typing import Any

from pydantic import ValidationError

from app.artifact.models import (
    INTERACTIVE_TYPES,
    LAYOUT_ZONES,
    OBJECT_MODELS,
    SOLVABLE_TYPES,
    THEORY_ACTIONS,
    THEORY_EVENTS,
    ArtifactDocument,
    Screen,
    property_names,
)

KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")


def location(loc: tuple[Any, ...]) -> str:
    path = ""
    for part in loc:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path or "document"


def shape_errors(error: ValidationError) -> list[str]:
    return [f"{location(e['loc'])}: {e['msg']}" for e in error.errors(include_url=False)]


def validate_document(document: Any, *, enforce_kind: bool = False) -> list[str]:
    if not isinstance(document, dict):
        return ["the document is not a JSON object"]
    try:
        doc = ArtifactDocument.model_validate(document, strict=True)
    except ValidationError as error:
        return shape_errors(error)

    errors: list[str] = [] if doc.title.strip() else ["title: must not be blank"]
    screen_ids: set[str] = set()
    object_ids: set[str] = set()
    for index, screen in enumerate(doc.screens):
        where = f"screens[{index}] ({screen.id})"
        if screen.id in screen_ids:
            errors.append(f"{where}: repeated screen id")
        screen_ids.add(screen.id)
        for obj in screen.objects:
            if obj.id in object_ids:
                errors.append(f"{where}: object id {obj.id} is repeated in the artifact")
            object_ids.add(obj.id)
        check_screen(screen, where, errors)
        if enforce_kind and doc.kind == "theory":
            check_theory_screen(screen, where, errors)

    for screen in doc.screens:
        for rule in screen.rules:
            for action in rule.do:
                if action.screen is not None and action.screen not in screen_ids:
                    errors.append(
                        f"{screen.id}: go_to_screen to {action.screen}, which doesn't exist"
                    )
    if enforce_kind and doc.kind == "theory" and doc.hints:
        errors.append("hints: only practice artifacts have hints")
    return errors


def check_misconception(value: str | None, where: str, errors: list[str]) -> None:
    if value is not None and not KEBAB.match(value):
        errors.append(f'{where}: misconception "{value}" must be kebab-case')


def check_screen(screen: Screen, where: str, errors: list[str]) -> None:
    by_id = {obj.id: obj for obj in screen.objects}
    zones = LAYOUT_ZONES[screen.layout]

    def is_ref(object_id: str | None, object_type: str | None = None) -> bool:
        obj = by_id.get(object_id or "")
        return obj is not None and (object_type is None or obj.type == object_type)

    for obj in screen.objects:
        at = f"{where} object {obj.id}"
        inside = getattr(obj, "in_", None)
        if inside is None and obj.zone not in zones:
            errors.append(
                f'{at}.zone: "{obj.zone}" is not a zone of {screen.layout} ({", ".join(zones)})'
            )
        for i, known in enumerate(getattr(obj, "knownErrors", None) or []):
            check_misconception(known.misconception, f"{at}.knownErrors[{i}]", errors)

        match obj.type:
            case "code":
                for i, binding in enumerate(obj.bindings):
                    if not is_ref(binding.object):
                        errors.append(
                            f"{at}.bindings[{i}]: object {binding.object} is not on the screen"
                        )
                if obj.output is not None and not is_ref(obj.output, "console"):
                    errors.append(f"{at}.output: {obj.output} is not a console of the screen")
                for blank_id in PLACEHOLDER.findall(obj.source):
                    if not is_ref(blank_id, "blank"):
                        errors.append(
                            f"{at}.source: placeholder {{{{{blank_id}}}}} has no blank object"
                        )
            case "choice":
                correct = sum(1 for option in obj.options if option.correct)
                if len(obj.options) < 2:
                    errors.append(f"{at}: needs at least 2 options")
                if not correct:
                    errors.append(f"{at}: no option is correct")
                if not obj.multiple and correct > 1:
                    errors.append(f"{at}: {correct} correct options but multiple is false")
                ids = [option.id for option in obj.options]
                if len(set(ids)) != len(ids):
                    errors.append(f"{at}: option ids must be unique")
                for i, option in enumerate(obj.options):
                    check_misconception(option.misconception, f"{at}.options[{i}]", errors)
            case "blank":
                if not obj.accepted:
                    errors.append(f"{at}: no accepted answers")
                if obj.in_ is not None:
                    if not is_ref(obj.in_, "code"):
                        errors.append(f"{at}.in: {obj.in_} is not a code object")
                    elif f"{{{{{obj.id}}}}}" not in by_id[obj.in_].source:  # type: ignore[union-attr]
                        errors.append(f"{at}: code {obj.in_} doesn't contain {{{{{obj.id}}}}}")
            case "parsons":
                known_ids = {line.id for line in obj.lines} | {d.id for d in obj.distractors}
                if not obj.solutions:
                    errors.append(f"{at}: no solutions")
                for i, solution in enumerate(obj.solutions):
                    for line_id in solution:
                        if line_id not in known_ids:
                            errors.append(f"{at}.solutions[{i}]: line {line_id} doesn't exist")
                for i, distractor in enumerate(obj.distractors):
                    check_misconception(distractor.misconception, f"{at}.distractors[{i}]", errors)
            case "find_bug":
                if not is_ref(obj.in_, "code"):
                    errors.append(f"{at}.in: {obj.in_} is not a code object")
                else:
                    lines = by_id[obj.in_].source.split("\n")  # type: ignore[index,union-attr]
                    if not 1 <= obj.bugLine <= len(lines):
                        errors.append(f"{at}.bugLine: {obj.bugLine} is outside the code")
            case "flashcard":
                if not obj.front or not obj.back:
                    errors.append(f"{at}: needs front and back")
            case "deck":
                if not obj.cards:
                    errors.append(f"{at}: the deck has no cards")
                ids = [card.id for card in obj.cards]
                if len(set(ids)) != len(ids):
                    errors.append(f"{at}: card ids must be unique")
                for i, card in enumerate(obj.cards):
                    if not card.front:
                        errors.append(f"{at}.cards[{i}]: missing front")
                    if card.options:
                        if len(card.options) < 2:
                            errors.append(f"{at}.cards[{i}]: with options, at least 2")
                        if not any(option.correct for option in card.options):
                            errors.append(f"{at}.cards[{i}]: no option is correct")
                        for j, option in enumerate(card.options):
                            check_misconception(
                                option.misconception, f"{at}.cards[{i}].options[{j}]", errors
                            )
                    elif not card.back:
                        errors.append(f"{at}.cards[{i}]: without options it needs a back")
            case "control":
                if obj.target is not None:
                    target = by_id.get(obj.target)
                    if target is None:
                        errors.append(f"{at}.target: {obj.target} doesn't exist")
                    elif obj.variant == "number_list" and target.type != "array":
                        errors.append(f"{at}: number_list needs an array as target")
                    elif obj.variant in ("slider", "number", "text") and target.type != "variable":
                        errors.append(f"{at}: {obj.variant} needs a variable as target")
            case "simulation":
                if not is_ref(obj.on, "array"):
                    errors.append(f"{at}.on: {obj.on} is not an array of the screen")
                if obj.verifier == "expected_states" and not obj.states:
                    errors.append(f"{at}: expected_states needs the list of states")

    step_ids: set[str] = set()
    for i, step in enumerate(screen.steps):
        at = f"{where}.steps[{i}] ({step.id})"
        if step.id in step_ids:
            errors.append(f"{at}: repeated step id")
        step_ids.add(step.id)
        for j, change in enumerate(step.changes):
            obj = by_id.get(change.object)
            if obj is None:
                errors.append(f"{at}.changes[{j}]: object {change.object} doesn't exist")
            elif change.property not in property_names(obj.type):
                errors.append(
                    f"{at}.changes[{j}]: {change.property} is not a property of {obj.type}"
                )
            else:
                check_change_value(obj, change.property, change.value, f"{at}.changes[{j}]", errors)
        if step.waitFor is not None:
            target = by_id.get(step.waitFor)
            if target is None or target.type not in SOLVABLE_TYPES:
                errors.append(
                    f"{at}.waitFor: {step.waitFor} is not an interactive object of the screen"
                )

    for i, rule in enumerate(screen.rules):
        at = f"{where}.rules[{i}]"
        if rule.when.object is not None and rule.when.object not in by_id:
            errors.append(f"{at}.when.object: {rule.when.object} doesn't exist")
        for j, action in enumerate(rule.do):
            if action.object is not None and action.object.split("#")[0] not in by_id:
                errors.append(f"{at}.do[{j}].object: {action.object} doesn't exist")
            if action.step is not None and action.step not in step_ids:
                errors.append(f"{at}.do[{j}].step: {action.step} doesn't exist")


def check_change_value(obj: Any, prop: str, value: Any, where: str, errors: list[str]) -> None:
    """A step may only set a value that the object's own model would accept."""
    data = obj.model_dump(by_alias=True)
    data[prop] = value
    try:
        OBJECT_MODELS[obj.type].model_validate(data, strict=True)
    except ValidationError as error:
        errors.extend(f"{where}.value: {e['msg']}" for e in error.errors(include_url=False))


def check_theory_screen(screen: Screen, where: str, errors: list[str]) -> None:
    """Theory only navigates: no interactive objects, no waitFor, only navigation rules."""
    for obj in screen.objects:
        if obj.type in INTERACTIVE_TYPES:
            errors.append(
                f"{where} object {obj.id}: {obj.type} is interactive, not allowed in theory"
            )
    for step in screen.steps:
        if step.waitFor is not None:
            errors.append(f"{where} step {step.id}: waitFor is not allowed in theory")
    for i, rule in enumerate(screen.rules):
        if rule.when.event not in THEORY_EVENTS:
            errors.append(f"{where}.rules[{i}]: event {rule.when.event} is not allowed in theory")
        for action in rule.do:
            if action.action not in THEORY_ACTIONS:
                errors.append(
                    f"{where}.rules[{i}]: action {action.action} is not allowed in theory"
                )
