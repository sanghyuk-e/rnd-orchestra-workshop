"""The four replies a study asks an AI for, and the two shapes each CLI wants them in.

One pydantic model per stage -- design, analysis code, result review, short
summary -- is the only definition. `codex_schema` and `claude_schema` are
derived from it here and nowhere else:

* **codex** (`--output-schema`) is OpenAI strict mode: every object has
  ``additionalProperties: false`` and lists *every* property as required, and
  only a short list of keywords survives. A field with a default must still be
  filled, so an optional one is ``anyOf [..., null]``.
* **claude** (`--json-schema`) takes an ordinary JSON Schema. It is given the
  same schema with references inlined and titles dropped, because the schema
  travels on the command line.

Two rules the tests hold for every model: no ``dict`` field (strict mode has no
form for one), and no ``< > | & ^ % "`` in any description -- a schema text is a
command-line argument, which an npm ``.cmd`` shim on Windows re-reads through
``cmd.exe``, and a tag-shaped placeholder in a prompt is what taught a model to
write its fields as tags in the research edition (see `leak.py`).
"""

from __future__ import annotations

import copy
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

# --- the four replies -----------------------------------------------------------------


class Design(BaseModel):
    """Stage 1: the question made into a study this cohort can answer."""

    feasible: bool = Field(description="True when the cohort's columns can answer the question as asked.")
    question: str = Field(min_length=1, description="The question as this study will answer it, one sentence.")
    closer_question: str = Field(
        default="",
        description="When feasible is false: the nearest question these columns can answer. Otherwise empty.",
    )
    outcome: str = Field(min_length=1, description="The outcome column name, exactly as in the codebook.")
    comparison: str = Field(min_length=1, description="What is compared with what, in one sentence.")
    exposures: list[str] = Field(description="Column names of the exposures or predictors of interest.")
    covariates: list[str] = Field(description="Column names adjusted for, or an empty list.")
    population: str = Field(min_length=1, description="Who is included and who is excluded, and why.")
    method: str = Field(min_length=1, description="The analysis, in one or two sentences.")
    success_criteria: list[str] = Field(description="What result would count as an answer, each checkable.")
    cautions: list[str] = Field(description="What could mislead this analysis, briefly.")


class AnalysisCode(BaseModel):
    """Stage 2: one Python script that carries the design out."""

    script: str = Field(min_length=1, description="The whole Python script, ready to run.")
    explanation: str = Field(min_length=1, description="What the script does, step by step, in plain words.")
    metrics: list[str] = Field(description="The names of the numbers the script saves.")
    figures: list[str] = Field(description="The file names of the figures the script saves, or an empty list.")


class ReviewCheck(BaseModel):
    item: Literal["leakage", "split", "events", "baseline", "confounding", "overclaim"] = Field(
        description="What was checked."
    )
    status: Literal["ok", "problem", "unknown"] = Field(description="What the results show about it.")
    note: str = Field(description="One sentence naming the number or line it rests on.")


class ResultReview(BaseModel):
    """Stage 3: the results looked at before anything is written up."""

    summary: str = Field(min_length=1, description="What the results say, in two or three sentences.")
    checks: list[ReviewCheck] = Field(description="One entry per item checked.")
    recommendation: Literal["write_up", "revise"] = Field(
        description="write_up when the results can be summarised as they are, revise when the method should change."
    )
    revise_note: str = Field(default="", description="When revise: what to change in the analysis. Otherwise empty.")


class ShortSummary(BaseModel):
    """Stage 4: a short write-up whose numbers all come from the saved results."""

    title: str = Field(min_length=1, description="A title for the study.")
    background: str = Field(min_length=1, description="Why the question matters, two or three sentences.")
    methods: str = Field(min_length=1, description="Cohort, outcome, exposures and analysis.")
    results: str = Field(min_length=1, description="The main numbers, each as saved by the script.")
    limitations: str = Field(min_length=1, description="What this analysis cannot show.")
    conclusion: str = Field(min_length=1, description="One or two sentences.")


#: The stages, in order, and what each replies with.
STAGES: dict[str, type[BaseModel]] = {
    "design": Design,
    "code": AnalysisCode,
    "review": ResultReview,
    "summary": ShortSummary,
}

#: Characters no schema text may carry (see the module docstring).
FORBIDDEN_CHARS = set('<>|&^%"')


def stage_of(schema: type[BaseModel]) -> str:
    for name, model in STAGES.items():
        if model is schema:
            return name
    raise KeyError(schema.__name__)


# --- the two shapes -------------------------------------------------------------------

#: What OpenAI strict mode keeps on a schema node.
_STRICT_KEYS = {
    "type", "properties", "required", "additionalProperties", "items", "enum",
    "anyOf", "description", "const", "minimum", "maximum", "minItems", "maxItems",
}


class NotStrict(ValueError):
    """A schema with an open object (a ``dict`` field), which strict mode cannot say."""


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """``schema`` with every ``$ref`` replaced by its definition and ``title`` dropped."""
    root = copy.deepcopy(schema)
    defs = root.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            target = defs[node["$ref"].rsplit("/", 1)[-1]]
            merged = {**target, **{k: v for k, v in node.items() if k != "$ref"}}
            return walk(merged)
        out = {}
        for key, value in node.items():
            if key == "title":
                continue  # the keyword; a *field* called title lives under "properties"
            if key == "properties":
                out[key] = {name: walk(prop) for name, prop in value.items()}
            else:
                out[key] = walk(value)
        return out

    return walk(root)


def codex_schema(model: type[BaseModel]) -> dict[str, Any]:
    """``model`` in OpenAI strict form. Copied and trimmed from rnd-orchestra
    `workers/codex_worker.strict_schema` @ b86d511: no ``$defs`` (inlined), and
    no key/value-pair rewrite for a ``dict`` field -- none is allowed here."""

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(item) for item in node]
        if not isinstance(node, dict):
            return node
        out = {k: v for k, v in node.items() if k in _STRICT_KEYS}
        if out.get("type") == "object" or "properties" in out:
            if node.get("additionalProperties") not in (None, False) or not node.get("properties"):
                raise NotStrict(f"{model.__name__}: an object open to any key")
            out["properties"] = {k: walk(v) for k, v in out["properties"].items()}
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        for key in ("items", "anyOf"):
            if key in out:
                out[key] = walk(out[key])
        return out

    return walk(inline_refs(model.model_json_schema()))


def claude_schema(model: type[BaseModel]) -> dict[str, Any]:
    """``model`` as Claude Code's ``--json-schema`` takes it: refs inlined, no titles."""
    out = inline_refs(model.model_json_schema())
    out.pop("description", None)  # the class docstring is for this file's reader
    return out


def schema_text(schema: dict[str, Any]) -> str:
    """The schema as one compact line of JSON, the way a command line carries it."""
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
