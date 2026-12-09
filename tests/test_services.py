"""Tests for the Magpie domain services."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components.camera import Camera
from homeassistant.components.camera.const import DATA_COMPONENT as CAMERA_DATA
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.magpie.const import DEFAULT_URL, DOMAIN
from custom_components.magpie.image import async_get_generated_image
from custom_components.magpie.services import (
    SERVICE_ANALYZE_CAMERA,
    SERVICE_GENERATE_EMBEDDING,
    SERVICE_GENERATE_IMAGE,
    SERVICE_SUGGEST_AUTOMATIONS,
    async_setup_services,
)

CHAT_URL = f"{DEFAULT_URL}/v1/chat/completions"
IMAGES_URL = f"{DEFAULT_URL}/v1/images/generations"
EMBEDDINGS_URL = f"{DEFAULT_URL}/v1/embeddings"

FENCE = chr(96) * 3

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
PNG_B64 = base64.b64encode(PNG_BYTES).decode("ascii")
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 12

AUTOMATION_YAML = (
    "alias: Hallway light\n"
    "triggers:\n"
    "  - trigger: state\n"
    "    entity_id: binary_sensor.door\n"
    "actions:\n"
    "  - action: light.turn_on"
)


def _completion(content: str) -> dict:
    """Return an OpenAI-style completion payload."""
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }


def _last_body(mock: AiohttpClientMocker, url: str) -> dict:
    """Return the JSON body of the last request to url."""
    for call in reversed(mock.mock_calls):
        request_url, data = str(call[1]), call[2]
        if request_url == url:
            if isinstance(data, dict):
                return data
            if isinstance(data, (bytes, str)):
                return json.loads(data)
    raise AssertionError(f"no call to {url}")


class _DemoCamera(Camera):
    """A camera that returns a fixed snapshot."""

    _attr_name = "Demo"
    _attr_unique_id = "demo_camera"

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes:
        return JPEG_BYTES


async def test_services_register_once(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Every service is registered, and registering twice is a no-op."""
    for service in (
        SERVICE_SUGGEST_AUTOMATIONS,
        SERVICE_ANALYZE_CAMERA,
        SERVICE_GENERATE_IMAGE,
        SERVICE_GENERATE_EMBEDDING,
    ):
        assert hass.services.has_service(DOMAIN, service)

    # Registering again must not raise (already-registered service) or duplicate
    await async_setup_services(hass)
    await async_setup_services(hass)
    assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_IMAGE)


async def test_suggest_automations_returns_yaml(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The chat model answer is returned as bare YAML."""
    hass.states.async_set("light.kitchen", "on", {"friendly_name": "Kitchen"})
    aioclient_mock.post(
        CHAT_URL, json=_completion(FENCE + "yaml\n" + AUTOMATION_YAML + "\n" + FENCE)
    )

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_SUGGEST_AUTOMATIONS,
        {"prompt": "lights on when the door opens"},
        blocking=True,
        return_response=True,
    )

    assert response["yaml"] == AUTOMATION_YAML
    assert response["model"]
    body = _last_body(aioclient_mock, CHAT_URL)
    assert body["model"] == response["model"]
    assert "light.kitchen" in body["messages"][1]["content"]
    assert "lights on when the door opens" in body["messages"][1]["content"]


async def test_suggest_automations_notifies(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """notify=true publishes a persistent notification."""
    aioclient_mock.post(CHAT_URL, json=_completion(AUTOMATION_YAML))

    with patch(
        "custom_components.magpie.services.async_create_notification"
    ) as notification:
        response = await hass.services.async_call(
            DOMAIN,
            SERVICE_SUGGEST_AUTOMATIONS,
            {"notify": True},
            blocking=True,
            return_response=True,
        )

    assert response["yaml"] == AUTOMATION_YAML
    notification.assert_called_once()
    assert notification.call_args[0][1] == AUTOMATION_YAML


async def test_analyze_camera_sends_image(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The snapshot is sent to the vision model as a data URL."""
    assert await async_setup_component(hass, "camera", {})
    await hass.data[CAMERA_DATA].async_add_entities([_DemoCamera()])
    await hass.async_block_till_done()
    assert hass.states.get("camera.demo") is not None

    aioclient_mock.post(CHAT_URL, json=_completion("A person is at the door."))

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_ANALYZE_CAMERA,
        {"entity_id": "camera.demo", "prompt": "Is anyone there?"},
        blocking=True,
        return_response=True,
    )

    assert response["analysis"] == "A person is at the door."
    assert response["camera"] == "camera.demo"

    body = _last_body(aioclient_mock, CHAT_URL)
    parts = body["messages"][1]["content"]
    assert parts[0]["text"] == "Is anyone there?"
    data_url = parts[1]["image_url"]["url"]
    assert data_url.startswith("data:image/")
    assert base64.b64encode(JPEG_BYTES).decode("ascii") in data_url


async def test_analyze_camera_rejects_non_camera(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """A non-camera entity is rejected with a validation error."""
    hass.states.async_set("light.kitchen", "on")

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_ANALYZE_CAMERA,
            {"entity_id": "light.kitchen"},
            blocking=True,
            return_response=True,
        )


async def test_generate_image_stores_result(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A generated image is stored, written to disk and exposed to the entity."""
    aioclient_mock.post(
        IMAGES_URL, json={"created": 1, "data": [{"b64_json": PNG_B64}]}
    )

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GENERATE_IMAGE,
        {"prompt": "a lighthouse", "size": "512x512"},
        blocking=True,
        return_response=True,
    )

    assert response["image"].endswith(".png")
    assert Path(response["image"]).read_bytes() == PNG_BYTES
    assert response["size_bytes"] == len(PNG_BYTES)
    assert response["entity_id"] is not None

    stored = async_get_generated_image(hass)
    assert stored is not None
    assert stored.content == PNG_BYTES
    assert stored.prompt == "a lighthouse"

    body = _last_body(aioclient_mock, IMAGES_URL)
    assert body["prompt"] == "a lighthouse"
    assert body["size"] == "512x512"


async def test_generate_embedding_returns_vector(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The embedding vector is returned with its dimension count."""
    aioclient_mock.post(
        EMBEDDINGS_URL,
        json={"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}], "model": "emb"},
    )

    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GENERATE_EMBEDDING,
        {"text": "hello world"},
        blocking=True,
        return_response=True,
    )

    assert response["embedding"] == [0.1, 0.2, 0.3]
    assert response["dimensions"] == 3
    body = _last_body(aioclient_mock, EMBEDDINGS_URL)
    assert body["input"] == "hello world"


async def test_generate_embedding_rejects_empty_text(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """An empty text is rejected before any gateway call."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GENERATE_EMBEDDING,
            {"text": "   "},
            blocking=True,
            return_response=True,
        )


async def test_gateway_failure_raises_home_assistant_error(
    hass: HomeAssistant,
    setup_magpie: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A gateway error surfaces as HomeAssistantError."""
    aioclient_mock.post(
        EMBEDDINGS_URL,
        status=502,
        json={"error": {"message": "upstream exploded", "type": "upstream"}},
    )

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GENERATE_EMBEDDING,
            {"text": "hello"},
            blocking=True,
            return_response=True,
        )
