"""Constants for the Magpie integration."""
from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "magpie"
NAME = "Magpie"
MANUFACTURER = "Magpie"

# Prodesk's Magpie (LAN access needs an API key). Never 127.0.0.1: from inside
# Home Assistant that is Home Assistant itself, not the machine running Magpie.
DEFAULT_URL = "http://192.168.28.20:3525"
DEFAULT_KEY = "home-assistant"
DEFAULT_SCAN_INTERVAL = 60  # seconds
MODELS_REFRESH_INTERVAL = 600  # seconds

# Config entry keys
CONF_URL = "url"
CONF_API_KEY = "api_key"
CONF_CHAT_MODEL = "chat_model"
CONF_ROUTING_GROUP = "routing_group"
CONF_PROMPT = "prompt"
CONF_TEMPERATURE = "temperature"
CONF_TOP_P = "top_p"
CONF_MAX_TOKENS = "max_tokens"
CONF_LLM_HASS_API = "llm_hass_api"
CONF_VISION_MODEL = "vision_model"
CONF_IMAGE_MODEL = "image_model"
CONF_EMBEDDING_MODEL = "embedding_model"
CONF_TTS_MODEL = "tts_model"
CONF_TTS_VOICE = "tts_voice"
CONF_STT_MODEL = "stt_model"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_ENABLE_USAGE = "enable_usage"

# Default system prompt for HA voice assistant
DEFAULT_PROMPT = """You are a helpful Home Assistant voice assistant. \
You have access to control smart home devices and can answer questions about their status. \
Be concise and natural in your responses. When controlling devices, confirm the action briefly. \
If you need clarification, ask the user clearly."""

# Platforms
PLATFORMS = [
    Platform.AI_TASK,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CONVERSATION,
    Platform.IMAGE,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.STT,
    Platform.TTS,
]


def config_entry_value(entry, key: str, default=None):
    """Get a config value from options or data, with fallback.
    
    Options take precedence over data (they are the updated values).
    """
    return entry.options.get(key, entry.data.get(key, default))


def slug(value: str) -> str:
    """Convert a value to a stable slug for unique_id fragments.
    
    Lowercased, non-alphanumeric characters replaced with underscores.
    """
    if not value:
        return "default"
    # Lowercase and replace non-alphanumeric with underscore
    result = ""
    for char in value.lower():
        if char.isalnum():
            result += char
        elif char in ("-", "_"):
            result += "_"
        else:
            if result and result[-1] != "_":
                result += "_"
    # Strip leading/trailing underscores
    return result.strip("_") or "default"

# Values accepted by CONF_LLM_HASS_API.
LLM_HASS_API_ASSIST = "assist"
LLM_HASS_API_NONE = "none"
