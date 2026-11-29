"""The artifact format `classroom-artifact/1` (ARTIFACT_SPEC.md) as Pydantic models.

These models are the single source of truth: `GET /schema` serves their JSON schema, the
validator checks documents against them, and the AI is told the format from them.

Objects are a union discriminated by `type`. Their properties forbid unknown keys, like the
editor's catalog; the items inside list properties (options, lines, cards...) allow extra keys
so older documents keep loading.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

FORMAT = "classroom-artifact/1"

Emphasis = Literal["normal", "highlighted", "dimmed", "correct", "error"]
Layout = Literal["simple", "code-state", "two-columns", "card"]

LAYOUT_ZONES: dict[str, list[str]] = {
    "simple": ["main"],
    "code-state": ["left", "right", "bottom"],
    "two-columns": ["left", "right", "bottom"],
    "card": ["center"],
}

RULE_EVENTS = ["answer", "press", "change", "enter_step", "enter_screen", "hint_requested"]
RULE_ACTIONS = [
    "show",
    "hide",
    "set",
    "highlight",
    "go_to_step",
    "go_to_screen",
    "next",
    "run",
    "generate_trace",
    "give_hint",
    "complete",
]
# What a theory artifact may use (ARTIFACT_SPEC.md "Theory and practice").
THEORY_EVENTS = ["enter_step", "enter_screen"]
THEORY_ACTIONS = ["show", "hide", "set", "highlight", "go_to_step", "go_to_screen", "next"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Item(BaseModel):
    model_config = ConfigDict(extra="allow")


# Items inside list properties


class Hint(Item):
    level: int
    text: str


class KnownError(Item):
    answer: JsonValue = None
    line: int | None = None
    misconception: str | None = None
    feedback: str | None = None


class Annotation(Item):
    line: int
    text: str


class Binding(Item):
    name: str
    object: str


class TestInput(Item):
    name: str
    value: JsonValue = None


class CodeTest(Item):
    inputs: list[TestInput] = []
    expected: JsonValue = None


class Pointer(Item):
    name: str
    index: int


class FrameVariable(Item):
    name: str
    value: JsonValue = None


class Frame(Item):
    function: str
    variables: list[FrameVariable] = []


class Option(Item):
    id: str
    text: str
    correct: bool | None = None
    misconception: str | None = None
    feedback: str | None = None


class ParsonsLine(Item):
    id: str
    text: str
    indent: int = 0


class Distractor(Item):
    id: str
    text: str
    misconception: str | None = None


class Card(Item):
    id: str
    front: str
    back: str | None = None
    options: list[Option] | None = None
    concept: str | None = None


class Source(Item):
    document: str
    page: int | None = None


# Objects


class ObjectBase(Strict):
    id: str = Field(min_length=1)
    zone: str | None = None
    visible: bool = True
    emphasis: Emphasis = "normal"


class InteractiveBase(ObjectBase):
    prompt: str | None = None
    correctFeedback: str | None = None
    hints: list[Hint] | None = None
    knownErrors: list[KnownError] | None = None


class TitleObject(ObjectBase):
    type: Literal["title"]
    content: str = ""


class TextObject(ObjectBase):
    type: Literal["text"]
    content: str = ""


class NoteObject(ObjectBase):
    type: Literal["note"]
    content: str = ""
    variant: Literal["info", "hint", "warning", "success"] = "info"


class ImageObject(ObjectBase):
    type: Literal["image"]
    asset: str = ""
    alt: str = ""


class ArrowObject(ObjectBase):
    type: Literal["arrow"]
    from_: str = Field(default="", alias="from")
    to: str = ""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class CodeObject(ObjectBase):
    type: Literal["code"]
    source: str = ""
    activeLine: int | None = None
    annotations: list[Annotation] = []
    bindings: list[Binding] = []
    output: str | None = None
    tests: list[CodeTest] = []


class VariableObject(ObjectBase):
    type: Literal["variable"]
    name: str = ""
    value: JsonValue = None
    dataType: str | None = None


class ArrayObject(ObjectBase):
    type: Literal["array"]
    name: str = ""
    values: list[JsonValue] = []
    pointers: list[Pointer] = []
    highlighted: list[int] = []


class ConsoleObject(ObjectBase):
    type: Literal["console"]
    lines: list[JsonValue] = []


class StackObject(ObjectBase):
    type: Literal["stack"]
    frames: list[Frame] = []


class TraceTableObject(ObjectBase):
    type: Literal["trace_table"]
    columns: list[str] = []
    rows: list[list[JsonValue]] = []


class ChoiceObject(InteractiveBase):
    type: Literal["choice"]
    multiple: bool = False
    options: list[Option] = []


class BlankObject(InteractiveBase):
    type: Literal["blank"]
    in_: str | None = Field(default=None, alias="in")
    accepted: list[str] = []
    check: Literal["text", "run"] = "text"

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ParsonsObject(InteractiveBase):
    type: Literal["parsons"]
    lines: list[ParsonsLine] = []
    distractors: list[Distractor] = []
    solutions: list[list[str]] = []
    checkIndent: bool = True


class FindBugObject(InteractiveBase):
    type: Literal["find_bug"]
    in_: str | None = Field(default=None, alias="in")
    bugLine: int = 1
    fix: JsonValue = None

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class FlashcardObject(ObjectBase):
    type: Literal["flashcard"]
    front: str = ""
    back: str = ""
    selfAssessment: bool = True


class ControlObject(ObjectBase):
    type: Literal["control"]
    variant: Literal["slider", "number", "text", "number_list", "button"] = "number_list"
    label: str = ""
    target: str | None = None
    min: float | None = None
    max: float | None = None


class SimulationObject(InteractiveBase):
    type: Literal["simulation"]
    on: str | None = None
    operations: list[str] = ["swap"]
    verifier: Literal["bubble_sort", "selection_sort", "insertion_sort", "expected_states"] = (
        "bubble_sort"
    )
    states: list[list[JsonValue]] = []


class DeckObject(ObjectBase):
    type: Literal["deck"]
    cards: list[Card] = []
    shuffle: bool = True
    repeatFailed: bool = True


ArtifactObject = Annotated[
    TitleObject
    | TextObject
    | NoteObject
    | ImageObject
    | ArrowObject
    | CodeObject
    | VariableObject
    | ArrayObject
    | ConsoleObject
    | StackObject
    | TraceTableObject
    | ChoiceObject
    | BlankObject
    | ParsonsObject
    | FindBugObject
    | FlashcardObject
    | ControlObject
    | SimulationObject
    | DeckObject,
    Field(discriminator="type"),
]

OBJECT_MODELS: dict[str, type[ObjectBase]] = {
    model.model_fields["type"].annotation.__args__[0]: model  # type: ignore[union-attr]
    for model in ObjectBase.__subclasses__() + InteractiveBase.__subclasses__()
    if "type" in model.model_fields
}
# Objects the student answers or manipulates: not allowed in theory artifacts.
INTERACTIVE_TYPES = {
    "choice",
    "blank",
    "parsons",
    "find_bug",
    "flashcard",
    "control",
    "simulation",
    "deck",
}
# Objects that can be solved: the target of a step's `waitFor`.
SOLVABLE_TYPES = {
    name for name, model in OBJECT_MODELS.items() if issubclass(model, InteractiveBase)
}
SOLVABLE_TYPES |= {"flashcard", "deck"}


def property_names(object_type: str) -> set[str]:
    """The JSON names of an object type's properties, without id/type/zone."""
    model = OBJECT_MODELS[object_type]
    return {f.alias or name for name, f in model.model_fields.items()} - {"id", "type", "zone"}


# Steps and rules


class Change(Strict):
    object: str
    property: str
    value: JsonValue = None


class Step(Strict):
    id: str = Field(min_length=1)
    changes: list[Change] = []
    narration: str | None = None
    waitFor: str | None = None
    origin: Literal["manual", "trace"] | None = None


class When(Strict):
    event: Literal["answer", "press", "change", "enter_step", "enter_screen", "hint_requested"]
    object: str | None = None
    if_: JsonValue = Field(default=None, alias="if")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Action(Item):
    action: Literal[
        "show",
        "hide",
        "set",
        "highlight",
        "go_to_step",
        "go_to_screen",
        "next",
        "run",
        "generate_trace",
        "give_hint",
        "complete",
    ]
    object: str | None = None
    property: str | None = None
    value: JsonValue = None
    step: str | None = None
    screen: str | None = None
    emphasis: Emphasis | None = None


class Rule(Strict):
    when: When
    do: list[Action] = []


class Screen(Strict):
    id: str = Field(min_length=1)
    layout: Layout
    objects: list[ArtifactObject] = []
    steps: list[Step] = []
    rules: list[Rule] = []


class ArtifactDocument(Strict):
    """A whole artifact: what the player loads and the editor saves."""

    format: Literal["classroom-artifact/1"]
    id: str | None = None
    title: str = Field(min_length=1)
    kind: Literal["theory", "practice"]
    concepts: list[str] | None = None
    language: str | None = None
    locale: Literal["ca", "es", "en"] | None = None
    completion: Literal["all_screens", "all_interactives_solved", "last_screen"] | None = None
    hints: list[Hint] | None = None
    sources: list[Source] | None = None
    screens: list[Screen] = Field(min_length=1)


def json_schema() -> dict[str, Any]:
    return ArtifactDocument.model_json_schema(by_alias=True)
