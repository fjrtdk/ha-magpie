"""Decision (evaluate) tasks for the Magpie AI Task entity.

Home Assistant 2027.1 added "Decisions": typed questions that a model answers
with probabilities. Magpie has no verified decisions endpoint, so the questions
are put to the chat model as one forced tool call and the answer is checked and
normalised here. This module is pure Python (no Home Assistant types), so it
imports on every Home Assistant version.

Question types (``EvaluationQuestion``):

* ``noul``   - probability of "yes" (0..1)
* ``choice`` - ``criteria`` maps each option to its description
* ``score``  - ``criteria`` lists the levels, lowest first

The model reports probabilities only; the chosen option (argmax) and the
expected level index are computed here so they always agree with the
distribution.
"""
from __future__ import annotations

import json
import math
from typing import Any

from .tool_schema import sanitize_schema

DECISIONS_SYSTEM_PROMPT = (
    "You answer typed decision questions about the supplied state. Answer every "
    "question by calling the provided tool exactly once, with calibrated "
    "probabilities between 0 and 1. For a choice or score question give a "
    "probability for each option or level; they must add up to 1. Do not answer "
    "in prose."
)


class DecisionsError(ValueError):
    """The model's answer to a decisions task is missing or invalid."""


def _probability_schema() -> dict[str, Any]:
    return {"type": "number", "minimum": 0, "maximum": 1}


def _question_schema(question: dict[str, Any]) -> dict[str, Any]:
    """JSON schema of the answer to one question."""
    kind = question["type"]
    if kind == "noul":
        return {
            "type": "object",
            "properties": {"probability": _probability_schema()},
            "required": ["probability"],
        }
    if kind == "choice":
        options = list(question["criteria"])
        return {
            "type": "object",
            "properties": {
                "probabilities": {
                    "type": "object",
                    "properties": {option: _probability_schema() for option in options},
                    "required": options,
                }
            },
            "required": ["probabilities"],
        }
    if kind == "score":
        levels = len(question["criteria"])
        return {
            "type": "object",
            "properties": {
                "probabilities": {
                    "type": "array",
                    "items": _probability_schema(),
                    "minItems": levels,
                    "maxItems": levels,
                }
            },
            "required": ["probabilities"],
        }
    raise DecisionsError(f"Unsupported question type: {kind!r}")


def build_schema(questions: dict[str, Any]) -> dict[str, Any]:
    """Return the JSON-safe tool schema: one property per question id."""
    schema = {
        "type": "object",
        "properties": {qid: _question_schema(q) for qid, q in questions.items()},
        "required": list(questions),
    }
    return sanitize_schema(schema)


def build_prompt(questions: dict[str, Any], state: Any) -> str:
    """Return the user message: the state followed by the questions."""
    lines: list[str] = []
    if state is not None:
        text = state if isinstance(state, str) else json.dumps(state, default=str)
        lines += ["State:", text, ""]
    lines.append("Questions:")
    for qid, question in questions.items():
        kind = question["type"]
        lines.append(f"- id: {qid}")
        lines.append(f"  type: {kind}")
        lines.append(f"  instructions: {question['instructions']}")
        if kind == "noul":
            lines.append("  answer: probability that the answer is yes")
        elif kind == "choice":
            lines.append("  options:")
            lines += [f"    {opt}: {desc}" for opt, desc in question["criteria"].items()]
        else:
            lines.append("  levels (probability for each, lowest first):")
            lines += [f"    {i}: {desc}" for i, desc in enumerate(question["criteria"])]
    return "\n".join(lines)


def _number(value: Any, what: str) -> float:
    """Return `value` as a finite float >= 0, else raise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DecisionsError(f"{what} is not a number")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise DecisionsError(f"{what} is not a valid probability")
    return number


def _normalised(values: list[float], what: str) -> list[float]:
    total = sum(values)
    if total <= 0:
        raise DecisionsError(f"{what} has no probability mass")
    return [value / total for value in values]


def parse_answers(text: str, questions: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Validate the model's JSON and return plain answer dicts per question id.

    Each answer is ``{"type": "noul", "noul": p}``,
    ``{"type": "choice", "choice": option, "probabilities": {option: p}}`` or
    ``{"type": "score", "score": expected_index, "probabilities": [p, ...]}``.
    Raises `DecisionsError` for anything missing, malformed or unexpected.
    """
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as err:
        raise DecisionsError("Magpie returned invalid JSON for the decisions") from err
    if not isinstance(data, dict):
        raise DecisionsError("Magpie returned decisions that are not a JSON object")
    unexpected = set(data) - set(questions)
    if unexpected:
        raise DecisionsError(f"Magpie answered unknown questions: {sorted(unexpected)}")

    answers: dict[str, dict[str, Any]] = {}
    for qid, question in questions.items():
        raw = data.get(qid)
        if not isinstance(raw, dict):
            raise DecisionsError(f"Magpie gave no answer for question {qid!r}")
        kind = question["type"]
        if kind == "noul":
            probability = _number(raw.get("probability"), f"{qid}: probability")
            if probability > 1:
                raise DecisionsError(f"{qid}: probability is above 1")
            answers[qid] = {"type": "noul", "noul": probability}
        elif kind == "choice":
            given = raw.get("probabilities")
            options = list(question["criteria"])
            if not isinstance(given, dict) or set(given) != set(options):
                raise DecisionsError(f"{qid}: probabilities do not match the options")
            weights = _normalised(
                [_number(given[o], f"{qid}: {o}") for o in options], qid
            )
            best = max(range(len(options)), key=lambda i: (weights[i], -i))
            answers[qid] = {
                "type": "choice",
                "choice": options[best],
                "probabilities": dict(zip(options, weights, strict=True)),
            }
        else:
            given = raw.get("probabilities")
            levels = len(question["criteria"])
            if not isinstance(given, list) or len(given) != levels:
                raise DecisionsError(f"{qid}: expected {levels} level probabilities")
            weights = _normalised(
                [_number(v, f"{qid}: level {i}") for i, v in enumerate(given)], qid
            )
            answers[qid] = {
                "type": "score",
                "score": sum(index * weight for index, weight in enumerate(weights)),
                "probabilities": weights,
            }
    return answers
