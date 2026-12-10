"""Tests for the Magpie AI Task platform."""
from __future__ import annotations

import base64
import json

import pytest
import voluptuous as vol
from homeassistant.components import ai_task, conversation, image
from homeassistant.components.ai_task import AITaskEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from voluptuous_openapi import UNSUPPORTED

from custom_components.magpie.ai_task import MagpieAITaskEntity, async_setup_entry
from custom_components.magpie.client import MagpieClient
from custom_components.magpie.const import (
    CONF_CHAT_MODEL,
    DEFAULT_KEY,
    DEFAULT_URL,
    DOMAIN,
)
from custom_components.magpie.coordinator import MagpieCoordinator

CHAT_URL = f"{DEFAULT_URL}/v1/chat/completions"
IMAGE_URL = f"{DEFAULT_URL}/v1/images/generations"
VISION_MODEL = "auto/deepseek-v4.1-flash"
CONVERSATION_ID = "test-conversation"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"magpie-test-image"


def _chat_response(message: dict) -> dict:
    """Build an OpenAI-style chat completion payload."""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": VISION_MODEL,
        "choices": [
            {"index": 0, "message": message, "finish_reason": "stop"}
        ],
        "usage": {},
    }


def _chat_log(hass: HomeAssistant, *content) -> conversation.ChatLog:
    """Build a chat log with the given content."""
    return conversation.ChatLog(hass, CONVERSATION_ID, content=list(content))


def _request_body(aioclient_mock) -> dict:
    """Return the JSON body of the last mocked request."""
    data = aioclient_mock.mock_calls[-1][2]
    if isinstance(data, (bytes, bytearray, str)):
        return json.loads(data)
    return data


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, mock_gateway, mock_config_entry
) -> MagpieCoordinator:
    """Return a refreshed coordinator talking to the mocked gateway."""
    mock_config_entry.add_to_hass(hass)
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    await coordinator.async_refresh()
    assert coordinator.data is not None
    return coordinator


@pytest.fixture
async def entity(
    hass: HomeAssistant, coordinator: MagpieCoordinator, mock_config_entry
) -> MagpieAITaskEntity:
    """Return an AI Task entity wired to the coordinator."""
    entity = MagpieAITaskEntity(coordinator, mock_config_entry)
    entity.hass = hass
    return entity


async def test_entity_identity_and_features(
    entity: MagpieAITaskEntity, mock_config_entry
) -> None:
    """The entity has a stable unique_id, device info and the right features."""
    assert entity.unique_id == f"{mock_config_entry.entry_id}_ai_task"
    assert entity.has_entity_name is True

    device_info = entity.device_info
    assert device_info["identifiers"] == {(DOMAIN, mock_config_entry.entry_id)}
    assert device_info["name"] == "Magpie Gateway"

    assert entity.available is True

    features = entity.supported_features
    assert features & AITaskEntityFeature.GENERATE_DATA
    assert features & AITaskEntityFeature.GENERATE_IMAGE
    assert features & AITaskEntityFeature.SUPPORT_ATTACHMENTS


async def test_async_setup_entry_adds_entity(
    hass: HomeAssistant,
    coordinator: MagpieCoordinator,
    mock_config_entry,
) -> None:
    """Setting up the platform adds exactly one AI Task entity."""
    mock_config_entry.runtime_data = coordinator
    added: list[MagpieAITaskEntity] = []

    def _add_entities(entities, update_before_add=False):
        added.extend(entities)

    await async_setup_entry(hass, mock_config_entry, _add_entities)

    assert len(added) == 1
    assert isinstance(added[0], MagpieAITaskEntity)
    assert added[0].coordinator is coordinator


async def test_generate_data_returns_text(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    aioclient_mock,
) -> None:
    """A plain generate data task returns the model text."""
    aioclient_mock.post(
        CHAT_URL,
        json=_chat_response({"role": "assistant", "content": "Hello from Magpie"}),
    )
    task = ai_task.GenDataTask(name="Greeting", instructions="Say hello")
    chat_log = _chat_log(
        hass,
        conversation.SystemContent("You are terse."),
        conversation.UserContent("hi"),
    )

    result = await entity._async_generate_data(task, chat_log)

    assert result.conversation_id == CONVERSATION_ID
    assert result.data == "Hello from Magpie"

    body = _request_body(aioclient_mock)
    assert body["model"] == entity.chat_model
    assert body["messages"][0] == {"role": "system", "content": "You are terse."}
    assert {"role": "user", "content": "hi"} in body["messages"]
    assert "tools" not in body
    assert "tool_choice" not in body


async def test_generate_data_structured_returns_json(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    aioclient_mock,
) -> None:
    """A structured generate data task returns the tool call arguments as JSON."""
    arguments = {"temperature": 21.5, "unit": "C"}
    aioclient_mock.post(
        CHAT_URL,
        json=_chat_response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "structure",
                            "arguments": json.dumps(arguments),
                        },
                    }
                ],
            }
        ),
    )
    structure = vol.Schema(
        {
            vol.Required("temperature"): float,
            vol.Required("unit"): str,
        }
    )
    task = ai_task.GenDataTask(
        name="Weather", instructions="Report the temperature", structure=structure
    )
    chat_log = _chat_log(hass, conversation.UserContent("What is the temperature?"))

    result = await entity._async_generate_data(task, chat_log)

    assert json.loads(json.dumps(result.data)) == arguments

    body = _request_body(aioclient_mock)
    assert body["tool_choice"] == {
        "type": "function",
        "function": {"name": "structure"},
    }
    tool = body["tools"][0]
    assert tool["type"] == "function"
    assert tool["function"]["name"] == "structure"
    parameters = tool["function"]["parameters"]
    assert parameters["type"] == "object"
    assert set(parameters["properties"]) == {"temperature", "unit"}
    assert set(parameters["required"]) == {"temperature", "unit"}


async def test_generate_data_structure_with_unsupported_marker_is_json_safe(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    aioclient_mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HA 2027's `_Unsupported` marker never reaches the request body."""

    class _Unsupported:
        """Same class name as probatio's marker."""

    class Opaque:
        """A schema leaf HA's serializer cannot describe."""

    marker = _Unsupported()
    monkeypatch.setattr(
        llm,
        "selector_serializer",
        lambda schema: marker if schema is Opaque else UNSUPPORTED,
    )
    aioclient_mock.post(
        CHAT_URL,
        json=_chat_response(
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "structure",
                            "arguments": json.dumps({"unit": "C"}),
                        },
                    }
                ],
            }
        ),
    )
    structure = vol.Schema(
        {vol.Required("unit"): str, vol.Optional("opaque"): Opaque}
    )
    task = ai_task.GenDataTask(name="Weather", instructions="Report", structure=structure)
    chat_log = _chat_log(hass, conversation.UserContent("Temperature?"))

    result = await entity._async_generate_data(task, chat_log)

    assert result.data == {"unit": "C"}
    body = _request_body(aioclient_mock)
    json.dumps(body)
    parameters = body["tools"][0]["function"]["parameters"]
    assert "opaque" not in parameters["properties"]


async def test_generate_image_returns_decoded_bytes(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    aioclient_mock,
) -> None:
    """Image generation decodes b64_json into an image.Image."""
    aioclient_mock.post(
        IMAGE_URL,
        json={
            "created": 0,
            "data": [{"b64_json": base64.b64encode(PNG_BYTES).decode("ascii")}],
        },
    )
    task = ai_task.GenImageTask(name="Picture", instructions="Draw a magpie")
    chat_log = _chat_log(hass, conversation.UserContent("A magpie on a wire"))

    generated = await entity.async_generate_image(task, chat_log)

    assert isinstance(generated, image.Image)
    assert generated.content_type == "image/png"
    assert generated.content == PNG_BYTES

    body = _request_body(aioclient_mock)
    assert body["prompt"] == "A magpie on a wire"
    assert body["response_format"] == "b64_json"

    result = await entity._async_generate_image(task, chat_log)

    assert result.image_data == PNG_BYTES
    assert result.mime_type == "image/png"
    assert result.conversation_id == CONVERSATION_ID


async def test_generate_image_without_data_raises(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    aioclient_mock,
) -> None:
    """A gateway response without image data raises a HomeAssistantError."""
    aioclient_mock.post(IMAGE_URL, json={"created": 0, "data": []})
    task = ai_task.GenImageTask(name="Picture", instructions="Draw a magpie")
    chat_log = _chat_log(hass, conversation.UserContent("A magpie"))

    with pytest.raises(HomeAssistantError):
        await entity.async_generate_image(task, chat_log)


async def test_user_message_inlines_image_attachments(
    hass: HomeAssistant,
    mock_gateway,
    mock_config_entry,
    tmp_path,
) -> None:
    """Image attachments become image_url data URLs for vision models."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHAT_MODEL: VISION_MODEL}
    )
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    await coordinator.async_refresh()

    entity = MagpieAITaskEntity(coordinator, mock_config_entry)
    entity.hass = hass
    assert entity.vision_model == VISION_MODEL
    assert entity._supports_vision() is True

    image_path = tmp_path / "snapshot.png"
    image_path.write_bytes(PNG_BYTES)
    attachment = conversation.Attachment(
        media_content_id="media-source://image/1",
        mime_type="image/png",
        path=image_path,
    )
    chat_log = _chat_log(
        hass,
        conversation.UserContent("What is this?", attachments=[attachment]),
    )

    messages = await entity._async_messages(chat_log)

    assert len(messages) == 1
    assert messages[0]["role"] == "user"
    parts = messages[0]["content"]
    assert parts[0] == {"type": "text", "text": "What is this?"}
    assert parts[1]["type"] == "image_url"
    expected = base64.b64encode(PNG_BYTES).decode("ascii")
    assert parts[1]["image_url"]["url"] == f"data:image/png;base64,{expected}"


async def test_user_message_skips_images_for_text_only_model(
    hass: HomeAssistant,
    entity: MagpieAITaskEntity,
    tmp_path,
) -> None:
    """A text-only model receives the attachment as plain text."""
    hass.config_entries.async_update_entry(
        entity.entry, options={CONF_CHAT_MODEL: "auto/deepseek-3.2"}
    )
    assert entity.chat_model == "auto/deepseek-3.2"
    assert entity._supports_vision() is False

    image_path = tmp_path / "snapshot.png"
    image_path.write_bytes(PNG_BYTES)
    attachment = conversation.Attachment(
        media_content_id="media-source://image/2",
        mime_type="image/png",
        path=image_path,
    )
    chat_log = _chat_log(
        hass,
        conversation.UserContent("What is this?", attachments=[attachment]),
    )

    messages = await entity._async_messages(chat_log)

    assert messages[0] == {"role": "user", "content": "What is this?"}
