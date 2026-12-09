"""Text-to-speech platform for the Magpie integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.tts import TextToSpeechEntity, TtsAudioType
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .client import MagpieError
from .const import CONF_TTS_MODEL, CONF_TTS_VOICE, config_entry_value
from .coordinator import MagpieCoordinator
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = [DEFAULT_LANGUAGE]
SUPPORTED_OPTIONS = ["voice", "speed"]
AUDIO_FORMAT = "mp3"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Magpie text-to-speech entity."""
    coordinator: MagpieCoordinator = entry.runtime_data
    async_add_entities([MagpieTTSEntity(coordinator, entry)])


class MagpieTTSEntity(MagpieEntity, TextToSpeechEntity):
    """Text-to-speech engine backed by the Magpie gateway."""

    _attr_default_language = DEFAULT_LANGUAGE
    _attr_supported_languages = SUPPORTED_LANGUAGES
    _attr_supported_options = SUPPORTED_OPTIONS
    _attr_translation_key = "speech"
    _attr_should_poll = False

    def __init__(self, coordinator: MagpieCoordinator, entry: ConfigEntry) -> None:
        """Initialize the TTS entity."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = MagpieEntity.build_unique_id(self, "tts", "speech")

    @property
    def unique_id(self) -> str:
        """Return the stable unique ID.

        MagpieEntity.build_unique_id is a builder helper that shadows the
        Entity.unique_id property, so the property is restored here.
        """
        return self._attr_unique_id

    @property
    def _model(self) -> str:
        """Return the configured TTS model, else the first speech model offered."""
        configured = config_entry_value(self.entry, CONF_TTS_MODEL, None)
        if configured:
            return configured

        data = self.coordinator.data
        for model in data.models if data else []:
            if model.kind == "speech":
                return model.id

        raise HomeAssistantError(
            "No TTS model configured and the gateway reports no speech models"
        )

    async def async_get_tts_audio(
        self,
        message: str | Any,
        language: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> TtsAudioType:
        """Generate speech for the message and return ("mp3", bytes)."""
        text, options = _normalize_request(message, options)

        voice = options.get("voice") or config_entry_value(
            self.entry, CONF_TTS_VOICE, None
        )
        speed = _as_float(options.get("speed"))

        try:
            audio = await self.coordinator.client.async_speech(
                text=text,
                model=self._model,
                voice=voice,
                response_format=AUDIO_FORMAT,
                speed=speed,
            )
        except MagpieError as err:
            raise HomeAssistantError(f"Text-to-speech failed: {err}") from err

        if not audio:
            raise HomeAssistantError("Text-to-speech returned no audio")

        return AUDIO_FORMAT, audio


def _normalize_request(
    message: str | Any, options: dict[str, Any] | None
) -> tuple[str, dict[str, Any]]:
    """Accept both a plain message and a TextToSpeechInput-style request object."""
    if isinstance(message, str):
        return message, options or {}

    text = getattr(message, "message", None)
    if not isinstance(text, str):
        raise HomeAssistantError("Text-to-speech request carries no message")

    return text, getattr(message, "options", None) or options or {}


def _as_float(value: Any) -> float | None:
    """Coerce a service option to float, ignoring unusable values."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        _LOGGER.debug("Ignoring invalid TTS speed option: %r", value)
        return None