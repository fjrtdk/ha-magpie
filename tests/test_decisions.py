"""Tests for AI Task decisions ("evaluate"), added in Home Assistant 2027.1."""
from __future__ import annotations

import importlib
import json
from dataclasses import dataclass, field
from enum import IntFlag
from pathlib import Path
from typing import Any

import pytest
from homeassistant.components import ai_task as ha_ai_task
from homeassistant.components import conversation
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.magpie import ai_task as magpie_ai_task
from custom_components.magpie.client import MagpieClient
from custom_components.magpie.const import (
    CONF_CHAT_MODEL,
    DEFAULT_KEY,
    DEFAULT_URL,
)
from custom_components.magpie.coordinator import MagpieCoordinator
from custom_components.magpie.decisions import (
    DecisionsError,
    build_prompt,
    build_schema,
    parse_answers,
)

CHAT_URL = f"{DEFAULT_URL}/v1/chat/completions"
VISION_MODEL = "auto/deepseek-v4.1-flash"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"magpie-test-image"

QUESTIONS: dict[str, Any] = {
    "door": {"type": "noul", "instructions": "Is the front door open?"},
    "mood": {
        "type": "choice",
        "instructions": "How is the room?",
        "criteria": {"cosy": "warm and lit", "cold": "cold and dark"},
    },
    "risk": {
        "type": "score",
        "instructions": "How risky is it?",
        "criteria": ["none", "low", "high"],
    },
}


# --- Simulated Home Assistant 2027.1 ---------------------------------------------


class FakeFeature(IntFlag):
    """AITaskEntityFeature as Home Assistant 2027.1 defines it."""

    GENERATE_DATA = 1
    SUPPORT_ATTACHMENTS = 2
    GENERATE_IMAGE = 4
    EVALUATE = 8


class OldFeature(IntFlag):
    """AITaskEntityFeature before Decisions existed."""

    GENERATE_DATA = 1
    SUPPORT_ATTACHMENTS = 2
    GENERATE_IMAGE = 4


@dataclass(slots=True)
class FakeEvaluationTask:
    """Mirror of ai_task.EvaluationTask."""

    name: str
    questions: dict[str, Any]
    state: Any = None
    attachments: list[Any] | None = None


@dataclass(slots=True)
class FakeNoulAnswer:
    noul: float
    type: str = field(default="noul", init=False)


@dataclass(slots=True)
class FakeChoiceAnswer:
    choice: str
    probabilities: dict[str, float]
    type: str = field(default="choice", init=False)


@dataclass(slots=True)
class FakeScoreAnswer:
    score: float
    probabilities: list[float]
    type: str = field(default="score", init=False)


@dataclass(slots=True)
class FakeEvaluationTaskResult:
    answers: dict[str, Any]


_NEW_NAMES = {
    "EvaluationTask": FakeEvaluationTask,
    "EvaluationTaskResult": FakeEvaluationTaskResult,
    "NoulAnswer": FakeNoulAnswer,
    "ChoiceAnswer": FakeChoiceAnswer,
    "ScoreAnswer": FakeScoreAnswer,
}


@pytest.fixture
def ha_with_decisions(monkeypatch: pytest.MonkeyPatch):
    """Reload the platform as if Home Assistant 2027.1 shipped Decisions."""
    monkeypatch.setattr(ha_ai_task, "AITaskEntityFeature", FakeFeature)
    for name, value in _NEW_NAMES.items():
        monkeypatch.setattr(ha_ai_task, name, value, raising=False)
    module = importlib.reload(magpie_ai_task)
    yield module
    monkeypatch.undo()
    importlib.reload(magpie_ai_task)


@pytest.fixture
def ha_without_decisions(monkeypatch: pytest.MonkeyPatch):
    """Reload the platform as if Home Assistant had no Decisions at all."""
    monkeypatch.setattr(ha_ai_task, "AITaskEntityFeature", OldFeature)
    for name in _NEW_NAMES:
        monkeypatch.delattr(ha_ai_task, name, raising=False)
    module = importlib.reload(magpie_ai_task)
    yield module
    monkeypatch.undo()
    importlib.reload(magpie_ai_task)


def _chat_response(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
    }


def _tool_call(arguments: Any) -> dict[str, Any]:
    return _chat_response(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "structure",
                        "arguments": arguments
                        if isinstance(arguments, str)
                        else json.dumps(arguments),
                    },
                }
            ],
        }
    )


GOOD_ANSWER = {
    "door": {"probability": 0.8},
    "mood": {"probabilities": {"cosy": 0.9, "cold": 0.1}},
    "risk": {"probabilities": [0.5, 0.25, 0.25]},
}


async def _entity(hass: HomeAssistant, module, mock_gateway, mock_config_entry):
    mock_config_entry.add_to_hass(hass)
    coordinator = MagpieCoordinator(
        hass, mock_config_entry, MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    )
    await coordinator.async_refresh()
    entity = module.MagpieAITaskEntity(coordinator, mock_config_entry)
    entity.hass = hass
    return entity


def _body(aioclient_mock) -> dict[str, Any]:
    data = aioclient_mock.mock_calls[-1][2]
    return json.loads(data) if isinstance(data, (bytes, bytearray, str)) else data


# --- Feature flag and method guards ----------------------------------------------


async def test_feature_flag_set_when_ha_has_decisions(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry
) -> None:
    """With Decisions in Home Assistant the entity advertises EVALUATE."""
    module = ha_with_decisions
    assert module.HAS_EVALUATE is True
    entity = await _entity(hass, module, mock_gateway, mock_config_entry)
    flags = entity.supported_features
    assert flags & FakeFeature.EVALUATE
    # The existing features are kept.
    assert flags & FakeFeature.GENERATE_DATA
    assert flags & FakeFeature.GENERATE_IMAGE
    assert flags & FakeFeature.SUPPORT_ATTACHMENTS
    assert "_async_evaluate" in vars(module.MagpieAITaskEntity)


async def test_feature_flag_absent_when_ha_lacks_decisions(
    hass: HomeAssistant, ha_without_decisions, mock_gateway, mock_config_entry
) -> None:
    """On older Home Assistant the module loads without flag or method."""
    module = ha_without_decisions
    assert module.HAS_EVALUATE is False
    entity = await _entity(hass, module, mock_gateway, mock_config_entry)
    assert entity.supported_features == (
        OldFeature.GENERATE_DATA
        | OldFeature.GENERATE_IMAGE
        | OldFeature.SUPPORT_ATTACHMENTS
    )
    assert not entity.supported_features & 8
    assert "_async_evaluate" not in vars(module.MagpieAITaskEntity)


async def test_installed_home_assistant_is_handled(
    hass: HomeAssistant, mock_gateway, mock_config_entry
) -> None:
    """Whatever Home Assistant is installed, the guard matches what it ships."""
    has_flag = hasattr(ha_ai_task.AITaskEntityFeature, "EVALUATE")
    has_types = hasattr(ha_ai_task, "EvaluationTask")
    assert magpie_ai_task.HAS_EVALUATE is (has_flag and has_types)
    assert ("_async_evaluate" in vars(magpie_ai_task.MagpieAITaskEntity)) is (
        magpie_ai_task.HAS_EVALUATE
    )
    entity = await _entity(hass, magpie_ai_task, mock_gateway, mock_config_entry)
    advertised = bool(entity.supported_features & 8)
    assert advertised is magpie_ai_task.HAS_EVALUATE


# --- Producing a decision result ---------------------------------------------------


async def test_evaluate_returns_answers_from_structured_response(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry
) -> None:
    """A forced tool call becomes typed answers, computed from the probabilities."""
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    mock_gateway.post(CHAT_URL, json=_tool_call(GOOD_ANSWER))
    task = FakeEvaluationTask(
        name="Room", questions=QUESTIONS, state={"door": "open", "temp": 17}
    )

    result = await entity._async_evaluate(task)

    assert isinstance(result, FakeEvaluationTaskResult)
    assert set(result.answers) == {"door", "mood", "risk"}
    door = result.answers["door"]
    assert isinstance(door, FakeNoulAnswer)
    assert door.noul == pytest.approx(0.8)
    mood = result.answers["mood"]
    assert isinstance(mood, FakeChoiceAnswer)
    assert mood.choice == "cosy"
    assert mood.probabilities == pytest.approx({"cosy": 0.9, "cold": 0.1})
    risk = result.answers["risk"]
    assert isinstance(risk, FakeScoreAnswer)
    assert risk.probabilities == pytest.approx([0.5, 0.25, 0.25])
    assert risk.score == pytest.approx(0.25 + 0.5)  # 0*0.5 + 1*0.25 + 2*0.25

    body = _body(mock_gateway)
    json.dumps(body)
    assert body["tool_choice"] == {"type": "function", "function": {"name": "structure"}}
    parameters = body["tools"][0]["function"]["parameters"]
    assert set(parameters["properties"]) == {"door", "mood", "risk"}
    assert parameters["required"] == ["door", "mood", "risk"]
    assert body["model"] == entity.chat_model
    user_text = body["messages"][-1]["content"]
    assert "Is the front door open?" in user_text
    assert '"temp": 17' in user_text
    assert "cosy: warm and lit" in user_text
    assert "2: high" in user_text


async def test_evaluate_normalises_and_picks_the_most_likely_choice(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry
) -> None:
    """Percent-style numbers are normalised, and the choice is the argmax."""
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    mock_gateway.post(
        CHAT_URL,
        json=_tool_call(
            {
                "door": {"probability": 0},
                "mood": {"probabilities": {"cosy": 20, "cold": 60}},
                "risk": {"probabilities": [0, 0, 1]},
            }
        ),
    )

    result = await entity._async_evaluate(
        FakeEvaluationTask(name="Room", questions=QUESTIONS, state="x")
    )

    assert result.answers["mood"].choice == "cold"
    assert result.answers["mood"].probabilities == pytest.approx(
        {"cosy": 0.25, "cold": 0.75}
    )
    assert result.answers["risk"].score == pytest.approx(2.0)


async def test_evaluate_accepts_bare_json_content(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry
) -> None:
    """A model that answers with bare JSON instead of a tool call still works."""
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    mock_gateway.post(
        CHAT_URL,
        json=_chat_response({"role": "assistant", "content": json.dumps(GOOD_ANSWER)}),
    )
    result = await entity._async_evaluate(
        FakeEvaluationTask(name="Room", questions=QUESTIONS, state="x")
    )
    assert result.answers["door"].noul == pytest.approx(0.8)


async def test_evaluate_with_image_attachment_uses_the_vision_model(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry, tmp_path
) -> None:
    """Image attachments are sent as image_url parts to a vision-capable model."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHAT_MODEL: VISION_MODEL}
    )
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    mock_gateway.post(
        CHAT_URL, json=_tool_call({"door": {"probability": 0.1}})
    )
    path = tmp_path / "door.png"
    path.write_bytes(PNG_BYTES)
    attachment = conversation.Attachment(
        media_content_id="media-source://image/1", mime_type="image/png", path=path
    )
    questions = {"door": QUESTIONS["door"]}

    result = await entity._async_evaluate(
        FakeEvaluationTask(name="Door", questions=questions, attachments=[attachment])
    )

    assert result.answers["door"].noul == pytest.approx(0.1)
    parts = _body(mock_gateway)["messages"][-1]["content"]
    assert parts[-1]["type"] == "image_url"
    assert parts[-1]["image_url"]["url"].startswith("data:image/png;base64,")


# --- Errors ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (_tool_call("this is not json"), "invalid JSON"),
        (_tool_call("[1, 2]"), "not a JSON object"),
        (_tool_call({"door": {"probability": 0.5}}), "no answer for question"),
        (_tool_call({**GOOD_ANSWER, "extra": {}}), "unknown questions"),
        (_tool_call({**GOOD_ANSWER, "door": {"probability": 7}}), "above 1"),
        (_tool_call({**GOOD_ANSWER, "door": {"probability": "high"}}), "not a number"),
        (
            _tool_call({**GOOD_ANSWER, "mood": {"probabilities": {"cosy": 1}}}),
            "do not match",
        ),
        (
            _tool_call({**GOOD_ANSWER, "risk": {"probabilities": [1, 0]}}),
            "level probabilities",
        ),
        (
            _tool_call({**GOOD_ANSWER, "risk": {"probabilities": [0, 0, 0]}}),
            "no probability mass",
        ),
        (
            _tool_call({**GOOD_ANSWER, "risk": {"probabilities": [-1, 1, 1]}}),
            "valid probability",
        ),
        (_chat_response({"role": "assistant", "content": "I think yes."}), "invalid JSON"),
        (_chat_response({"role": "assistant", "content": ""}), "did not return"),
        ({"choices": []}, "empty chat response"),
    ],
)
async def test_evaluate_bad_response_raises(
    hass: HomeAssistant,
    ha_with_decisions,
    mock_gateway,
    mock_config_entry,
    response: dict[str, Any],
    message: str,
) -> None:
    """A missing, non-JSON or invalid answer is a HomeAssistantError."""
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    mock_gateway.post(CHAT_URL, json=response)

    with pytest.raises(HomeAssistantError, match=message):
        await entity._async_evaluate(
            FakeEvaluationTask(name="Room", questions=QUESTIONS, state="x")
        )


async def test_evaluate_rejects_non_image_attachments(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry, tmp_path
) -> None:
    """Only images are supported; anything else fails before calling the gateway."""
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    path = tmp_path / "doc.txt"
    path.write_text("hello")
    attachment = conversation.Attachment(
        media_content_id="media-source://x/1", mime_type="text/plain", path=path
    )
    mock_gateway.post(CHAT_URL, json=_tool_call(GOOD_ANSWER))
    calls_before = len(mock_gateway.mock_calls)

    with pytest.raises(HomeAssistantError, match="image attachments"):
        await entity._async_evaluate(
            FakeEvaluationTask(name="x", questions=QUESTIONS, attachments=[attachment])
        )
    assert len(mock_gateway.mock_calls) == calls_before


async def test_evaluate_rejects_images_for_a_text_only_model(
    hass: HomeAssistant, ha_with_decisions, mock_gateway, mock_config_entry, tmp_path
) -> None:
    """A model without image input cannot be asked about an image."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHAT_MODEL: "group/does-not-exist"}
    )
    entity = await _entity(hass, ha_with_decisions, mock_gateway, mock_config_entry)
    path = tmp_path / "door.png"
    path.write_bytes(PNG_BYTES)
    attachment = conversation.Attachment(
        media_content_id="media-source://image/1", mime_type="image/png", path=path
    )

    with pytest.raises(HomeAssistantError, match="does not accept image"):
        await entity._async_evaluate(
            FakeEvaluationTask(name="x", questions=QUESTIONS, attachments=[attachment])
        )


# --- Pure helpers -----------------------------------------------------------------------


def test_build_schema_is_json_safe_for_unusual_question_ids() -> None:
    """Any question id and option name ends up as a plain JSON property."""
    questions = {
        "área 1 / ünï": {"type": "noul", "instructions": "?"},
        "x": {"type": "choice", "instructions": "?", "criteria": {"a b": "d", "c.d": "e"}},
    }
    schema = build_schema(questions)
    json.dumps(schema)
    assert set(schema["properties"]) == set(questions)
    options = schema["properties"]["x"]["properties"]["probabilities"]
    assert set(options["properties"]) == {"a b", "c.d"}
    assert options["required"] == ["a b", "c.d"]


def test_build_prompt_includes_state_questions_and_options() -> None:
    """The prompt carries everything the model needs."""
    prompt = build_prompt(QUESTIONS, {"a": 1})
    assert '"a": 1' in prompt
    assert "id: risk" in prompt
    assert "0: none" in prompt and "cold: cold and dark" in prompt
    assert "State:" not in build_prompt(QUESTIONS, None)


def test_parse_answers_ties_pick_the_first_option() -> None:
    """Equal probabilities choose the first option, deterministically."""
    answers = parse_answers(
        json.dumps(
            {
                "door": {"probability": 1},
                "mood": {"probabilities": {"cosy": 0.5, "cold": 0.5}},
                "risk": {"probabilities": [1, 1, 1]},
            }
        ),
        QUESTIONS,
    )
    assert answers["mood"]["choice"] == "cosy"
    assert answers["risk"]["score"] == pytest.approx(1.0)


def test_parse_answers_rejects_unsupported_question_type() -> None:
    """An unknown question type is an error, not a silent skip."""
    with pytest.raises(DecisionsError):
        build_schema({"q": {"type": "weird", "instructions": "?"}})


def test_manifest_and_pyproject_are_0_1_3() -> None:
    """The version is bumped in both places."""
    root = Path(__file__).parent.parent
    manifest = json.loads((root / "custom_components" / "magpie" / "manifest.json").read_text())
    assert manifest["version"] == "0.1.3"
    assert 'version = "0.1.3"' in (root / "pyproject.toml").read_text()
