"""Tests for the Magpie text-to-speech platform."""
from __future__ import annotations

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

import custom_components.magpie as magpie
from custom_components.magpie.const import (
    CONF_TTS_MODEL,
    CONF_TTS_VOICE,
    DEFAULT_URL,
    DOMAIN,
)
from custom_components.magpie.tts import MagpieTTSEntity

SPEECH_URL = f"{DEFAULT_URL}/v1/audio/speech"
AUDIO = b"ID3\x03fake-mp3-bytes"
UNIQUE_ID = "{entry_id}_tts_speech"


@pytest.fixture
def tts_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forward only the TTS platform of the integration."""
    monkeypatch.setattr(magpie, "PLATFORMS", [Platform.TTS])


@pytest.fixture
def tts_options(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> MockConfigEntry:
    """Configure the TTS model and voice before setup."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={CONF_TTS_MODEL: "tts-1", CONF_TTS_VOICE: "alloy"},
    )
    return mock_config_entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _entity(hass: HomeAssistant, entry: MockConfigEntry) -> MagpieTTSEntity:
    """Return the TTS entity registered under its stable unique ID."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "tts", DOMAIN, UNIQUE_ID.format(entry_id=entry.entry_id)
    )
    assert entity_id is not None, "TTS entity was not registered"
    entity = hass.data["tts"].get_entity(entity_id)
    assert isinstance(entity, MagpieTTSEntity)
    return entity


async def test_tts_entity_setup(
    hass: HomeAssistant, tts_only: None, tts_options: MockConfigEntry, mock_gateway
) -> None:
    """The TTS entity registers once, on the gateway device, with English support."""
    await _setup(hass, tts_options)
    entity = _entity(hass, tts_options)

    assert entity.default_language == "en"
    assert entity.supported_languages == ["en"]
    assert entity.supported_options == ["voice", "speed"]
    assert entity.device_info["identifiers"] == {(DOMAIN, tts_options.entry_id)}
    assert entity.available is True


async def test_tts_returns_mp3_bytes(
    hass: HomeAssistant,
    tts_only: None,
    tts_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """Audio is fetched from /v1/audio/speech and returned as ("mp3", bytes)."""
    mock_gateway.post(SPEECH_URL, content=AUDIO)
    await _setup(hass, tts_options)

    extension, audio = await _entity(hass, tts_options).async_get_tts_audio(
        "Hello there", "en", {"voice": "nova", "speed": 1.5}
    )

    assert (extension, audio) == ("mp3", AUDIO)
    method, url, payload, _headers = mock_gateway.mock_calls[-1]
    assert method == "POST"
    assert str(url) == SPEECH_URL
    assert payload == {
        "model": "tts-1",
        "input": "Hello there",
        "response_format": "mp3",
        "voice": "nova",
        "speed": 1.5,
    }


async def test_tts_falls_back_to_configured_voice(
    hass: HomeAssistant,
    tts_only: None,
    tts_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """Without a voice option the configured default voice is used, and no speed."""
    mock_gateway.post(SPEECH_URL, content=AUDIO)
    await _setup(hass, tts_options)

    await _entity(hass, tts_options).async_get_tts_audio("Hi", "en", {})

    _method, _url, payload, _headers = mock_gateway.mock_calls[-1]
    assert payload["voice"] == "alloy"
    assert "speed" not in payload


async def test_tts_accepts_request_object(
    hass: HomeAssistant,
    tts_only: None,
    tts_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """A TextToSpeechInput-style request object is accepted as well."""
    mock_gateway.post(SPEECH_URL, content=AUDIO)
    await _setup(hass, tts_options)

    class Request:
        message = "From an object"
        language = "en"
        options = {"voice": "echo"}

    extension, audio = await _entity(hass, tts_options).async_get_tts_audio(Request())

    assert (extension, audio) == ("mp3", AUDIO)
    assert mock_gateway.mock_calls[-1][2]["input"] == "From an object"


async def test_tts_falls_back_to_gateway_speech_model(
    hass: HomeAssistant,
    tts_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """Without a configured model the first speech model on the gateway is used."""
    mock_gateway.post(SPEECH_URL, content=AUDIO)
    mock_config_entry.add_to_hass(hass)
    await _setup(hass, mock_config_entry)

    speech_models = [
        model.id
        for model in mock_config_entry.runtime_data.data.models
        if model.kind == "speech"
    ]
    assert speech_models, "the gateway probe reports speech models"

    await _entity(hass, mock_config_entry).async_get_tts_audio("Hello", "en", {})

    assert mock_gateway.mock_calls[-1][2]["model"] == speech_models[0]


async def test_tts_without_any_speech_model_raises(
    hass: HomeAssistant,
    tts_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """With no configured model and no speech model on the gateway, speech fails."""
    mock_config_entry.add_to_hass(hass)
    await _setup(hass, mock_config_entry)
    mock_config_entry.runtime_data.data.models = []

    with pytest.raises(HomeAssistantError, match="No TTS model configured"):
        await _entity(hass, mock_config_entry).async_get_tts_audio("Hello", "en", {})


async def test_tts_failure_raises_home_assistant_error(
    hass: HomeAssistant,
    tts_only: None,
    tts_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """A gateway error surfaces as HomeAssistantError."""
    mock_gateway.post(SPEECH_URL, status=500, text="speech backend down")
    await _setup(hass, tts_options)

    with pytest.raises(HomeAssistantError, match="Text-to-speech failed"):
        await _entity(hass, tts_options).async_get_tts_audio("Hello", "en", {})