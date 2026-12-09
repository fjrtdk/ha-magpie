"""Tests for the Magpie conversation agent."""
from __future__ import annotations

import json
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.components import conversation
from homeassistant.components.conversation import ConversationEntityFeature
from homeassistant.components.conversation.const import DATA_COMPONENT
from homeassistant.components.conversation.models import ConversationInput
from homeassistant.const import Platform
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import intent
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
    AiohttpClientMocker,
)

from custom_components.magpie.const import DEFAULT_URL, DOMAIN

CHAT_URL = f"{DEFAULT_URL}/v1/chat/completions"


class MagpieTestIntentHandler(intent.IntentHandler):
    """Intent used to prove the tool call round trip."""

    intent_type = "TestIntent"
    description = "Report the state of a named thing"
    slot_schema = {vol.Optional("name"): cv.string}

    def __init__(self) -> None:
        """Initialize the handler."""
        self.calls: list[dict[str, Any]] = []

    async def async_handle(self, intent_obj: intent.Intent) -> intent.IntentResponse:
        """Handle the intent."""
        self.calls.append(intent_obj.slots)
        response = intent.IntentResponse(language=intent_obj.language)
        response.async_set_speech("The kitchen light is on")
        return response


def _completion(text: str) -> dict[str, Any]:
    """Return a non-streamed chat completion payload."""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "auto/deepseek-v4.1-flash",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def _tool_call_completion() -> dict[str, Any]:
    """Return a completion that asks for the TestIntent tool."""
    return {
        "id": "chatcmpl-tool",
        "object": "chat.completion",
        "created": 0,
        "model": "auto/deepseek-v4.1-flash",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "TestIntent",
                                "arguments": json.dumps({"name": "kitchen"}),
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }


def _sse(*chunks: dict[str, Any]) -> str:
    """Render chat completion chunks as an SSE body."""
    lines = [f"data: {json.dumps(chunk)}\n\n" for chunk in chunks]
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


def _chunk(delta: dict[str, Any], finish_reason: str | None = None) -> dict[str, Any]:
    """Return one streaming chunk."""
    return {
        "id": "chatcmpl-stream",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "auto/deepseek-v4.1-flash",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


def _user_input(entity: conversation.ConversationEntity, text: str) -> ConversationInput:
    """Build a conversation input addressed to the entity."""
    return ConversationInput(
        text=text,
        context=Context(),
        conversation_id=None,
        device_id=None,
        satellite_id=None,
        language="en",
        agent_id=entity.entity_id,
        extra_system_prompt=None,
    )


@pytest.fixture
async def setup_conversation(
    hass: HomeAssistant,
    mock_gateway: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> MockConfigEntry:
    """Set the entry up with only the conversation platform forwarded."""
    assert await async_setup_component(hass, "homeassistant", {})
    monkeypatch.setattr(
        "custom_components.magpie.PLATFORMS", [Platform.CONVERSATION]
    )
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


def _get_entity(
    hass: HomeAssistant, entry: MockConfigEntry
) -> conversation.ConversationEntity:
    """Return the Magpie conversation entity."""
    expected_unique_id = f"{entry.entry_id}_conversation_chat"
    entities = [
        entity
        for entity in hass.data[DATA_COMPONENT].entities
        if entity.unique_id == expected_unique_id
    ]
    assert len(entities) == 1
    return entities[0]


async def test_entity_setup(
    hass: HomeAssistant,
    setup_conversation: MockConfigEntry,
) -> None:
    """The agent is created with the contract's unique id and device info."""
    entity = _get_entity(hass, setup_conversation)

    assert entity.unique_id == f"{setup_conversation.entry_id}_conversation_chat"
    assert entity.device_info["identifiers"] == {
        (DOMAIN, setup_conversation.entry_id)
    }
    assert entity.supported_features & ConversationEntityFeature.CONTROL
    assert entity.available is True
    assert entity.supported_languages == "*"


async def test_process_returns_response(
    hass: HomeAssistant,
    setup_conversation: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A plain prompt returns the gateway's answer."""
    aioclient_mock.post(CHAT_URL, json=_completion("Hello from Magpie"))
    entity = _get_entity(hass, setup_conversation)

    result = await entity.async_process(_user_input(entity, "hello"))

    assert (
        result.response.speech["plain"]["speech"] == "Hello from Magpie"
    )
    assert result.response.response_type == intent.IntentResponseType.ACTION_DONE

    method, url, data, _headers = aioclient_mock.mock_calls[-1]
    assert method == "POST"
    assert str(url) == CHAT_URL
    assert data["model"]
    assert data["messages"][0]["role"] == "system"
    assert "home assistant" in data["messages"][0]["content"].lower()
    assert data["messages"][-1] == {"role": "user", "content": "hello"}
    assert "tools" in data


async def test_streaming_response(
    hass: HomeAssistant,
    setup_conversation: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """SSE chunks are assembled into one answer."""
    aioclient_mock.post(
        CHAT_URL,
        text=_sse(
            _chunk({"role": "assistant", "content": "Hello"}),
            _chunk({"content": " from"}),
            _chunk({"content": " Magpie"}),
            _chunk({}, finish_reason="stop"),
        ),
        headers={"Content-Type": "text/event-stream"},
    )
    entity = _get_entity(hass, setup_conversation)

    result = await entity.async_process(_user_input(entity, "hello"))

    assert result.response.speech["plain"]["speech"] == "Hello from Magpie"


async def test_tool_call_round_trip(
    hass: HomeAssistant,
    setup_conversation: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A tool call runs the registered intent and the answer is returned."""
    handler = MagpieTestIntentHandler()
    intent.async_register(hass, handler)

    payloads: list[dict[str, Any]] = []

    async def _respond(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        payloads.append(data)
        has_tool_result = any(
            message.get("role") == "tool" for message in data["messages"]
        )
        body = (
            _completion("The kitchen light is on")
            if has_tool_result
            else _tool_call_completion()
        )
        return AiohttpClientMockResponse(method, url, json=body)

    aioclient_mock.post(CHAT_URL, side_effect=_respond)
    entity = _get_entity(hass, setup_conversation)

    result = await entity.async_process(_user_input(entity, "is the kitchen light on?"))

    assert len(handler.calls) == 1
    assert handler.calls[0]["name"]["value"] == "kitchen"
    assert result.response.speech["plain"]["speech"] == "The kitchen light is on"

    tool_messages = [
        message
        for message in payloads[-1]["messages"]
        if message.get("role") == "tool"
    ]
    assert len(tool_messages) == 1
    assert "kitchen light is on" in tool_messages[0]["content"]

    assistant_with_tools = [
        message
        for message in payloads[-1]["messages"]
        if message.get("role") == "assistant" and message.get("tool_calls")
    ]
    assert assistant_with_tools[0]["tool_calls"][0]["function"]["name"] == "TestIntent"