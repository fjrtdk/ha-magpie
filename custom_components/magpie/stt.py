"""Speech-to-text platform for the Magpie integration."""
from __future__ import annotations

import logging
from collections.abc import AsyncIterable

from homeassistant.components.stt import (
    AudioBitRates,
    AudioChannels,
    AudioCodecs,
    AudioFormats,
    AudioSampleRates,
    SpeechMetadata,
    SpeechResult,
    SpeechResultState,
    SpeechToTextEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import MagpieError
from .const import CONF_STT_MODEL, config_entry_value
from .coordinator import MagpieCoordinator
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

SUPPORTED_LANGUAGES = ["en"]
AUDIO_FILENAME = "audio.wav"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Magpie speech-to-text entity."""
    coordinator: MagpieCoordinator = entry.runtime_data
    async_add_entities([MagpieSTTEntity(coordinator, entry)])


class MagpieSTTEntity(MagpieEntity, SpeechToTextEntity):
    """Speech-to-text provider backed by the Magpie gateway."""

    _attr_translation_key = "transcription"
    _attr_should_poll = False

    def __init__(self, coordinator: MagpieCoordinator, entry: ConfigEntry) -> None:
        """Initialize the STT entity."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = MagpieEntity.build_unique_id(self, "stt", "transcription")

    @property
    def unique_id(self) -> str:
        """Return the stable unique ID.

        MagpieEntity.build_unique_id is a builder helper that shadows the
        Entity.unique_id property, so the property is restored here.
        """
        return self._attr_unique_id

    @property
    def supported_languages(self) -> list[str]:
        """Return the supported languages."""
        return SUPPORTED_LANGUAGES

    @property
    def supported_formats(self) -> list[AudioFormats]:
        """Return the supported audio formats."""
        return [AudioFormats.WAV]

    @property
    def supported_codecs(self) -> list[AudioCodecs]:
        """Return the supported audio codecs."""
        return [AudioCodecs.PCM]

    @property
    def supported_bit_rates(self) -> list[AudioBitRates]:
        """Return the supported audio bit rates."""
        return [AudioBitRates.BITRATE_16]

    @property
    def supported_sample_rates(self) -> list[AudioSampleRates]:
        """Return the supported sample rates."""
        return [AudioSampleRates.SAMPLERATE_16000]

    @property
    def supported_channels(self) -> list[AudioChannels]:
        """Return the supported channel layouts."""
        return [AudioChannels.CHANNEL_MONO]

    @property
    def _model(self) -> str:
        """Return the configured STT model, else the first transcription model."""
        configured = config_entry_value(self.entry, CONF_STT_MODEL, None)
        if configured:
            return configured

        data = self.coordinator.data
        for model in data.models if data else []:
            if model.kind == "transcription":
                return model.id

        raise HomeAssistantError(
            "No STT model configured and the gateway reports no transcription models"
        )

    async def async_process_audio_stream(
        self, metadata: SpeechMetadata, stream: AsyncIterable[bytes]
    ) -> SpeechResult:
        """Transcribe an audio stream to text."""
        audio = bytearray()
        async for chunk in stream:
            audio.extend(chunk)

        if not audio:
            _LOGGER.debug("Received an empty audio stream")
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        try:
            response = await self.coordinator.client.async_transcription(
                data=bytes(audio),
                filename=AUDIO_FILENAME,
                model=self._model,
                language=metadata.language,
            )
        except MagpieError as err:
            raise HomeAssistantError(f"Speech-to-text failed: {err}") from err

        text = response.get("text") if isinstance(response, dict) else None
        if not text:
            _LOGGER.debug("Gateway returned no transcript: %s", response)
            return SpeechResult(text=None, result=SpeechResultState.ERROR)

        return SpeechResult(text=text, result=SpeechResultState.SUCCESS)