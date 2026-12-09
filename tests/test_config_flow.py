"""Tests for the Magpie config flow and options flow."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector

from custom_components.magpie import _async_update_listener
from custom_components.magpie.client import MagpieClient
from custom_components.magpie.const import (
    DEFAULT_KEY,
    DEFAULT_SCAN_INTERVAL,
    CONF_API_KEY,
    CONF_CHAT_MODEL,
    CONF_EMBEDDING_MODEL,
    CONF_ENABLE_USAGE,
    CONF_IMAGE_MODEL,
    CONF_LLM_HASS_API,
    CONF_MAX_TOKENS,
    CONF_PROMPT,
    CONF_ROUTING_GROUP,
    CONF_SCAN_INTERVAL,
    CONF_STT_MODEL,
    CONF_TEMPERATURE,
    CONF_TOP_P,
    CONF_TTS_MODEL,
    CONF_TTS_VOICE,
    CONF_URL,
    CONF_VISION_MODEL,
    DEFAULT_URL,
    DOMAIN,
)

PROBES = Path(__file__).parent.parent / "docs" / "probes"
BASE_URL = "http://gateway.example.test:3425"
TEST_KEY = "test-key"

ALL_OPTION_KEYS = {
    CONF_CHAT_MODEL,
    CONF_ROUTING_GROUP,
    CONF_VISION_MODEL,
    CONF_IMAGE_MODEL,
    CONF_EMBEDDING_MODEL,
    CONF_TTS_MODEL,
    CONF_TTS_VOICE,
    CONF_STT_MODEL,
    CONF_PROMPT,
    CONF_TEMPERATURE,
    CONF_TOP_P,
    CONF_MAX_TOKENS,
    CONF_SCAN_INTERVAL,
    CONF_ENABLE_USAGE,
    CONF_LLM_HASS_API,
}

MODEL_KEYS = (
    CONF_CHAT_MODEL,
    CONF_ROUTING_GROUP,
    CONF_VISION_MODEL,
    CONF_IMAGE_MODEL,
    CONF_EMBEDDING_MODEL,
    CONF_TTS_MODEL,
    CONF_STT_MODEL,
)


def load_probe(name: str) -> Any:
    """Return a recorded gateway response."""
    return json.loads((PROBES / name).read_text())


def field(schema: vol.Schema, key: str) -> Any:
    """Return the schema entry for `key`."""
    for marker, value in schema.schema.items():
        if marker.schema == key:
            return value
    raise AssertionError(f"{key} is missing from the form schema")


def marker(schema: vol.Schema, key: str) -> vol.Marker:
    """Return the voluptuous marker for `key`."""
    for candidate in schema.schema:
        if candidate.schema == key:
            return candidate
    raise AssertionError(f"{key} is missing from the form schema")


def mock_hello(aioclient_mock, url: str = BASE_URL, **kwargs: Any) -> None:
    """Register the liveness probe."""
    kwargs.setdefault("json", {"name": "magpie", "version": "0.1.6012"})
    aioclient_mock.get(f"{url}/api/hello", **kwargs)


def mock_models(aioclient_mock, url: str = BASE_URL, **kwargs: Any) -> None:
    """Register the model catalog (no query matcher: answers any kind)."""
    kwargs.setdefault("json", load_probe("models_all.json"))
    aioclient_mock.get(f"{url}/v1/models", **kwargs)


async def async_start_user_flow(hass: HomeAssistant) -> dict[str, Any]:
    """Open the user step and assert it renders."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert not result["errors"]
    return result


async def test_user_flow_creates_entry(hass: HomeAssistant, aioclient_mock) -> None:
    """A reachable Magpie gateway creates an entry keyed on the bare URL."""
    # The key is forwarded as a bearer token on every probe.
    auth = {"Authorization": f"Bearer {TEST_KEY}"}
    mock_hello(aioclient_mock, headers=auth)
    mock_models(aioclient_mock, headers=auth)

    result = await async_start_user_flow(hass)
    schema = result["data_schema"]
    assert marker(schema, CONF_URL).default() == DEFAULT_URL
    assert marker(schema, CONF_API_KEY).default() == ""

    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_URL: f"{BASE_URL}/", CONF_API_KEY: TEST_KEY},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Magpie (gateway.example.test:3425)"
    assert result["data"] == {CONF_URL: BASE_URL, CONF_API_KEY: TEST_KEY}
    assert result["result"].unique_id == BASE_URL

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].options == {}

    # Both probes were sent, in order: liveness, then the chat catalog.
    assert [(call[0], str(call[1])) for call in aioclient_mock.mock_calls] == [
        ("GET", f"{BASE_URL}/api/hello"),
        ("GET", f"{BASE_URL}/v1/models?kind=chat"),
    ]
    assert all(
        call[3]["Authorization"] == f"Bearer {TEST_KEY}"
        for call in aioclient_mock.mock_calls
    )


async def test_user_flow_accepts_empty_key(hass: HomeAssistant, aioclient_mock) -> None:
    """The API key is optional: a blank key is stored as an empty string."""
    mock_hello(aioclient_mock)
    mock_models(aioclient_mock)

    result = await async_start_user_flow(hass)
    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_URL: BASE_URL, CONF_API_KEY: ""}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_URL: BASE_URL, CONF_API_KEY: ""}


async def test_user_flow_aborts_on_non_magpie_gateway(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Something that is not Magpie must never become an entry."""
    mock_hello(aioclient_mock, json={"name": "omniroute", "version": "9.9.9"})

    result = await async_start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: BASE_URL}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_response"
    assert hass.config_entries.async_entries(DOMAIN) == []
    # The model catalog is never asked for once /api/hello is wrong.
    assert len(aioclient_mock.mock_calls) == 1


async def test_user_flow_cannot_connect(hass: HomeAssistant, aioclient_mock) -> None:
    """A dead gateway keeps the form open with a cannot_connect error."""
    mock_hello(aioclient_mock, exc=aiohttp.ClientConnectionError("connection refused"))

    result = await async_start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: BASE_URL}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_user_flow_invalid_auth(hass: HomeAssistant, aioclient_mock) -> None:
    """A rejected key is reported as invalid_auth, not as a broken gateway."""
    mock_hello(
        aioclient_mock, status=401, json={"error": {"type": "invalid_request_error"}}
    )

    result = await async_start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: BASE_URL, CONF_API_KEY: "bad"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_user_flow_invalid_response_when_models_fail(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """A gateway that cannot list chat models is not usable."""
    mock_hello(aioclient_mock)
    mock_models(aioclient_mock, status=500, json={"error": {"type": "api_error"}})

    result = await async_start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: BASE_URL}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_response"}


async def test_user_flow_aborts_already_configured(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """The same gateway (trailing slash or not) cannot be added twice."""
    mock_hello(aioclient_mock)
    mock_models(aioclient_mock)

    result = await async_start_user_flow(hass)
    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_URL: BASE_URL}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY

    result = await async_start_user_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: f"{BASE_URL}/"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_options_flow_renders_from_catalog(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """The options form offers every catalog model and every documented field."""
    mock_models(aioclient_mock, url=DEFAULT_URL)
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    schema = result["data_schema"]
    assert {m.schema for m in schema.schema} == ALL_OPTION_KEYS

    for key in MODEL_KEYS:
        assert isinstance(field(schema, key), selector.SelectSelector), key

    chat_options = field(schema, CONF_CHAT_MODEL).config["options"]
    values = [
        option["value"] if isinstance(option, dict) else option
        for option in chat_options
    ]
    assert "" in values  # "let the gateway decide"
    # Every chat-capable id, routing aliases and groups included.
    assert "auto/deepseek-v4.1-flash" in values
    assert "group/laguna-xs-s-2-1" in values
    assert "workbuddy-ai/workbuddy-tts" not in values

    routing_options = field(schema, CONF_ROUTING_GROUP).config["options"]
    routing_values = [
        option["value"] if isinstance(option, dict) else option
        for option in routing_options
    ]
    assert "group/laguna-xs-s-2-1" in routing_values

    image_values = [
        option["value"] if isinstance(option, dict) else option
        for option in field(schema, CONF_IMAGE_MODEL).config["options"]
    ]
    assert "openrouter/google/gemini-nano-banana-3" in image_values

    assert isinstance(field(schema, CONF_PROMPT), selector.TemplateSelector)
    assert isinstance(field(schema, CONF_TEMPERATURE), selector.NumberSelector)
    assert field(schema, CONF_TEMPERATURE).config["max"] == 2
    assert field(schema, CONF_TOP_P).config["max"] == 1
    assert field(schema, CONF_MAX_TOKENS).config["max"] == 32768
    assert field(schema, CONF_SCAN_INTERVAL).config["min"] == 10
    assert field(schema, CONF_SCAN_INTERVAL).config["max"] == 3600
    assert isinstance(field(schema, CONF_ENABLE_USAGE), selector.BooleanSelector)
    assert field(schema, CONF_LLM_HASS_API).config["options"] == ["assist", "none"]
    assert marker(schema, CONF_LLM_HASS_API).default() == "assist"


async def test_options_flow_saves_without_reload(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Saving options updates entry.options but does not reload the entry.

    Only the connection settings (URL, API key) need a reload; models, prompt
    and the rest are read live. The scan interval is applied to the running
    coordinator instead.
    """
    mock_models(aioclient_mock, url=DEFAULT_URL)
    mock_config_entry.add_to_hass(hass)

    async def _fake_setup(hass: HomeAssistant, entry) -> bool:
        """Stand-in setup that only registers the real update listener."""
        entry.runtime_data = SimpleNamespace(
            client=MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY),
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))
        return True

    with patch("custom_components.magpie.async_setup_entry", _fake_setup):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    user_input = {
        CONF_CHAT_MODEL: "auto/deepseek-v4.1-flash",
        CONF_ROUTING_GROUP: "",
        CONF_VISION_MODEL: "auto/deepseek-v4.1-flash",
        CONF_IMAGE_MODEL: "openrouter/google/gemini-nano-banana-3",
        CONF_EMBEDDING_MODEL: "",
        CONF_TTS_MODEL: "workbuddy-ai/workbuddy-tts",
        CONF_TTS_VOICE: "alloy",
        CONF_STT_MODEL: "",
        CONF_PROMPT: "  Be brief.  ",
        CONF_TEMPERATURE: 0.35,
        CONF_TOP_P: 0.9,
        CONF_MAX_TOKENS: 512,
        CONF_SCAN_INTERVAL: 120,
        CONF_ENABLE_USAGE: True,
        CONF_LLM_HASS_API: "none",
    }

    with patch.object(
        hass.config_entries, "async_reload", AsyncMock(return_value=True)
    ) as reload_mock:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], user_input=user_input
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    reload_mock.assert_not_awaited()
    assert mock_config_entry.runtime_data.update_interval == timedelta(seconds=120)

    options = mock_config_entry.options
    assert options[CONF_CHAT_MODEL] == "auto/deepseek-v4.1-flash"
    assert options[CONF_VISION_MODEL] == "auto/deepseek-v4.1-flash"
    assert options[CONF_IMAGE_MODEL] == "openrouter/google/gemini-nano-banana-3"
    assert options[CONF_TTS_MODEL] == "workbuddy-ai/workbuddy-tts"
    assert options[CONF_TTS_VOICE] == "alloy"
    assert options[CONF_PROMPT] == "Be brief."
    assert options[CONF_TEMPERATURE] == 0.35
    assert options[CONF_TOP_P] == 0.9
    assert options[CONF_MAX_TOKENS] == 512
    assert options[CONF_SCAN_INTERVAL] == 120
    assert options[CONF_ENABLE_USAGE] is True
    assert options[CONF_LLM_HASS_API] == "none"
    # Blank selections are not stored, so config_entry_value() falls back.
    assert CONF_ROUTING_GROUP not in options
    assert CONF_EMBEDDING_MODEL not in options
    assert CONF_STT_MODEL not in options
    # The immutable data is untouched.
    assert mock_config_entry.data[CONF_URL] == DEFAULT_URL


async def test_options_flow_falls_back_to_text_fields(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """An unreachable gateway degrades the model pickers to text fields."""
    mock_models(aioclient_mock, url=DEFAULT_URL, exc=aiohttp.ClientConnectionError("down"))
    mock_config_entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    assert not result["errors"]
    schema = result["data_schema"]
    assert {m.schema for m in schema.schema} == ALL_OPTION_KEYS
    for key in MODEL_KEYS:
        assert isinstance(field(schema, key), selector.TextSelector), key


async def test_options_flow_prefills_existing_options(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Stored options are shown back, including a model the catalog dropped."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Magpie",
        data={CONF_URL: DEFAULT_URL, CONF_API_KEY: ""},
        options={
            CONF_CHAT_MODEL: "gone/retired-model",
            CONF_TEMPERATURE: 1.1,
            CONF_MAX_TOKENS: 2048,
            CONF_SCAN_INTERVAL: 300,
            CONF_ENABLE_USAGE: True,
            CONF_LLM_HASS_API: "assist",
        },
    )
    entry.add_to_hass(hass)
    mock_models(aioclient_mock, url=DEFAULT_URL)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    schema = result["data_schema"]

    assert marker(schema, CONF_CHAT_MODEL).default() == "gone/retired-model"
    chat_values = [
        option["value"] if isinstance(option, dict) else option
        for option in field(schema, CONF_CHAT_MODEL).config["options"]
    ]
    assert "gone/retired-model" in chat_values
    assert marker(schema, CONF_TEMPERATURE).default() == 1.1
    assert marker(schema, CONF_MAX_TOKENS).default() == 2048
    assert marker(schema, CONF_SCAN_INTERVAL).default() == 300
    assert marker(schema, CONF_ENABLE_USAGE).default() is True


async def test_reauth_flow_updates_key(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Re-auth keeps the URL, rejects a bad key and stores a good one."""
    mock_config_entry.add_to_hass(hass)
    mock_hello(aioclient_mock, url=DEFAULT_URL, status=401, json={"error": {}})

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_REAUTH,
            "entry_id": mock_config_entry.entry_id,
        },
        data=dict(mock_config_entry.data),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["url"] == DEFAULT_URL

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_API_KEY: "bad"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    mock_hello(aioclient_mock, url=DEFAULT_URL)
    mock_models(aioclient_mock, url=DEFAULT_URL)

    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_API_KEY: "fresh-key"}
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data == {CONF_URL: DEFAULT_URL, CONF_API_KEY: "fresh-key"}


def test_default_url_is_not_loopback() -> None:
    """127.0.0.1 would be Home Assistant itself, so it is never the default."""
    assert DEFAULT_URL == "http://192.168.28.20:3525"
    assert "127.0.0.1" not in DEFAULT_URL


async def test_update_listener_reloads_only_for_connection_changes(
    hass: HomeAssistant, mock_config_entry
) -> None:
    """A new URL or API key reloads the entry; other option changes do not."""
    mock_config_entry.add_to_hass(hass)
    mock_config_entry.runtime_data = SimpleNamespace(
        client=MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY),
        update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
    )

    with patch.object(
        hass.config_entries, "async_reload", AsyncMock(return_value=True)
    ) as reload_mock:
        hass.config_entries.async_update_entry(
            mock_config_entry, options={CONF_CHAT_MODEL: "auto/x"}
        )
        await _async_update_listener(hass, mock_config_entry)
        reload_mock.assert_not_awaited()

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_API_KEY: "rotated"},
        )
        await _async_update_listener(hass, mock_config_entry)
        reload_mock.assert_awaited_once_with(mock_config_entry.entry_id)


NEW_URL = "http://magpie-new.example.test:3525"


async def _start_reconfigure(hass: HomeAssistant, entry) -> dict[str, Any]:
    """Open the reconfigure step of `entry`."""
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    return result


async def test_reconfigure_flow_updates_url_and_key(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """A good URL and key are saved on the same entry, which then reloads."""
    mock_config_entry.add_to_hass(hass)
    original_entry_id = mock_config_entry.entry_id
    result = await _start_reconfigure(hass, mock_config_entry)
    # The form starts from what is stored.
    assert marker(result["data_schema"], CONF_URL).default() == DEFAULT_URL
    assert marker(result["data_schema"], CONF_API_KEY).default() == DEFAULT_KEY

    mock_hello(aioclient_mock, url=NEW_URL)
    mock_models(aioclient_mock, url=NEW_URL)

    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ) as setup_mock:
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            user_input={CONF_URL: f"{NEW_URL}/", CONF_API_KEY: " new-key "},
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.entry_id == original_entry_id
    assert hass.config_entries.async_get_entry(original_entry_id) is mock_config_entry
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1
    assert mock_config_entry.data[CONF_URL] == NEW_URL
    assert mock_config_entry.data[CONF_API_KEY] == "new-key"
    assert mock_config_entry.unique_id == NEW_URL
    # The entry keeps the name the user gave it.
    assert mock_config_entry.title == "Magpie Gateway"
    # The probe was authenticated with the new key.
    assert aioclient_mock.mock_calls[0][3]["Authorization"] == "Bearer new-key"
    # Saving reloads the entry.
    setup_mock.assert_awaited()


async def test_reconfigure_flow_cannot_connect_saves_nothing(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """An unreachable gateway shows cannot_connect and leaves the entry alone."""
    mock_config_entry.add_to_hass(hass)
    before = dict(mock_config_entry.data)
    result = await _start_reconfigure(hass, mock_config_entry)
    mock_hello(aioclient_mock, url=NEW_URL, exc=aiohttp.ClientConnectionError("down"))

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: NEW_URL, CONF_API_KEY: "k"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {"base": "cannot_connect"}
    assert dict(mock_config_entry.data) == before
    assert mock_config_entry.unique_id != NEW_URL


async def test_reconfigure_flow_invalid_auth_saves_nothing(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """A rejected key shows invalid_auth; a corrected key then saves."""
    mock_config_entry.add_to_hass(hass)
    before = dict(mock_config_entry.data)
    result = await _start_reconfigure(hass, mock_config_entry)
    mock_hello(aioclient_mock, url=NEW_URL, status=401, json={"error": {}})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: NEW_URL, CONF_API_KEY: "bad"}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert dict(mock_config_entry.data) == before

    aioclient_mock.clear_requests()
    mock_hello(aioclient_mock, url=NEW_URL)
    mock_models(aioclient_mock, url=NEW_URL)
    with patch(
        "custom_components.magpie.async_setup_entry", AsyncMock(return_value=True)
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], user_input={CONF_URL: NEW_URL, CONF_API_KEY: "good"}
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data[CONF_API_KEY] == "good"


async def test_reconfigure_flow_rejects_url_of_another_entry(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Moving an entry onto a gateway another entry already uses aborts."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    other = MockConfigEntry(
        domain=DOMAIN, data={CONF_URL: NEW_URL, CONF_API_KEY: ""}, unique_id=NEW_URL
    )
    other.add_to_hass(hass)
    mock_config_entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, mock_config_entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: NEW_URL, CONF_API_KEY: ""}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_URL] == DEFAULT_URL


async def test_reconfigure_flow_not_magpie_aborts(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Something that answers /api/hello but is not Magpie aborts the step."""
    mock_config_entry.add_to_hass(hass)
    result = await _start_reconfigure(hass, mock_config_entry)
    mock_hello(aioclient_mock, url=NEW_URL, json={"name": "other"})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={CONF_URL: NEW_URL, CONF_API_KEY: ""}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_response"
    assert mock_config_entry.data[CONF_URL] == DEFAULT_URL
