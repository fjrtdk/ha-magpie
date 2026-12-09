"""Tests for the Magpie speech-to-text platform."""
from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResultState,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

import custom_components.magpie as magpie
from custom_components.magpie.const import CONF_STT_MODEL, DEFAULT_URL, DOMAIN
from custom_components.magpie.stt import MagpieSTTEntity

TRANSCRIPTION_URL = f"{DEFAULT_URL}/v1/audio/transcriptions"
UNIQUE_ID = "{entry_id}_stt_transcription"
AUDIO = b"RIFF....WAVEfmt "


@pytest.fixture
def stt_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forward only the STT platform of the integration."""
    monkeypatch.setattr(magpie, "PLATFORMS", [Platform.STT])


@pytest.fixture
def stt_options(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> MockConfigEntry:
    """Configure the STT model before setup."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_STT_MODEL: "whisper-1"}
    )
    return mock_config_entry


def _metadata(language: str = "en") -> SpeechMetadata:
    return SpeechMetadata(
        language=language,
        format=AudioFormats.WAV,
        codec=AudioCodecs.PCM,
        bit_rate=AudioBitRates.BITRATE_16,
        sample_rate=AudioSampleRates.SAMPLERATE_16000,
        channel=AudioChannels.CHANNEL_MONO,
    )


async def _stream(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _entity(hass: HomeAssistant, entry: MockConfigEntry) -> MagpieSTTEntity:
    """Return the STT entity registered under its stable unique ID."""
    entity_id = er.async_get(hass).async_get_entity_id(
        "stt", DOMAIN, UNIQUE_ID.format(entry_id=entry.entry_id)
    )
    assert entity_id is not None, "STT entity was not registered"
    entity = hass.data["stt"].get_entity(entity_id)
    assert isinstance(entity, MagpieSTTEntity)
    return entity


def _form_fields(form) -> dict[str, str]:
    """Flatten aiohttp's multipart FormData into name -> value/filename."""
    fields: dict[str, str] = {}
    for headers, _params, value in form._fields:  # noqa: SLF001 - test-only
        fields[headers["name"]] = headers.get("filename") or (
            value.decode() if isinstance(value, bytes) else str(value)
        )
    return fields


async def test_stt_entity_setup(
    hass: HomeAssistant, stt_only: None, stt_options: MockConfigEntry, mock_gateway
) -> None:
    """The STT entity registers once, on the gateway device, with English support."""
    await _setup(hass, stt_options)
    entity = _entity(hass, stt_options)

    assert entity.supported_languages == ["en"]
    assert entity.supported_formats == [AudioFormats.WAV]
    assert entity.supported_codecs == [AudioCodecs.PCM]
    assert entity.device_info["identifiers"] == {(DOMAIN, stt_options.entry_id)}


async def test_stt_transcribes_stream(
    hass: HomeAssistant,
    stt_only: None,
    stt_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """The collected stream is posted as a wav file and the transcript returned."""
    mock_gateway.post(TRANSCRIPTION_URL, json={"text": "turn on the lights"})
    await _setup(hass, stt_options)

    result = await _entity(hass, stt_options).async_process_audio_stream(
        _metadata(), _stream(AUDIO[:6], AUDIO[6:])
    )

    assert result.result is SpeechResultState.SUCCESS
    assert result.text == "turn on the lights"

    method, url, form, _headers = mock_gateway.mock_calls[-1]
    assert method == "POST"
    assert str(url) == TRANSCRIPTION_URL
    fields = _form_fields(form)
    assert fields["model"] == "whisper-1"
    assert fields["language"] == "en"
    assert fields["file"] == "audio.wav"


async def test_stt_empty_stream_reports_error(
    hass: HomeAssistant,
    stt_only: None,
    stt_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """An empty stream is reported as an error without calling the gateway."""
    await _setup(hass, stt_options)
    before = len(mock_gateway.mock_calls)

    result = await _entity(hass, stt_options).async_process_audio_stream(
        _metadata(), _stream()
    )

    assert result.result is SpeechResultState.ERROR
    assert result.text is None
    assert len(mock_gateway.mock_calls) == before


async def test_stt_missing_transcript_reports_error(
    hass: HomeAssistant,
    stt_only: None,
    stt_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """A gateway response without text is an error, not a crash."""
    mock_gateway.post(TRANSCRIPTION_URL, json={"text": ""})
    await _setup(hass, stt_options)

    result = await _entity(hass, stt_options).async_process_audio_stream(
        _metadata(), _stream(AUDIO)
    )

    assert result.result is SpeechResultState.ERROR


async def test_stt_falls_back_to_gateway_transcription_model(
    hass: HomeAssistant,
    stt_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """Without a configured model the first transcription model on the gateway is used."""
    mock_gateway.post(TRANSCRIPTION_URL, json={"text": "hello"})
    mock_config_entry.add_to_hass(hass)
    await _setup(hass, mock_config_entry)

    transcription_models = [
        model.id
        for model in mock_config_entry.runtime_data.data.models
        if model.kind == "transcription"
    ]
    assert transcription_models, "the gateway probe reports transcription models"

    await _entity(hass, mock_config_entry).async_process_audio_stream(
        _metadata(), _stream(AUDIO)
    )

    assert _form_fields(mock_gateway.mock_calls[-1][2])["model"] == (
        transcription_models[0]
    )


async def test_stt_without_any_transcription_model_raises(
    hass: HomeAssistant,
    stt_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """With no configured model and none on the gateway, transcription fails."""
    mock_config_entry.add_to_hass(hass)
    await _setup(hass, mock_config_entry)
    mock_config_entry.runtime_data.data.models = []

    with pytest.raises(HomeAssistantError, match="No STT model configured"):
        await _entity(hass, mock_config_entry).async_process_audio_stream(
            _metadata(), _stream(AUDIO)
        )


async def test_stt_failure_raises_home_assistant_error(
    hass: HomeAssistant,
    stt_only: None,
    stt_options: MockConfigEntry,
    mock_gateway: AiohttpClientMocker,
) -> None:
    """A gateway error surfaces as HomeAssistantError."""
    mock_gateway.post(TRANSCRIPTION_URL, status=500, text="stt backend down")
    await _setup(hass, stt_options)

    with pytest.raises(HomeAssistantError, match="Speech-to-text failed"):
        await _entity(hass, stt_options).async_process_audio_stream(
            _metadata(), _stream(AUDIO)
        )