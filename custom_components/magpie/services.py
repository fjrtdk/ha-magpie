"""Services for the Magpie integration.

All four services are registered once for the whole domain, not per config
entry, and every gateway call goes through the shared MagpieClient so the auth
header, timeout and error mapping stay in one place.
"""
from __future__ import annotations

import base64
import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant.components.camera import async_get_image as async_get_camera_image
from homeassistant.components.persistent_notification import (
    async_create as async_create_notification,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    area_registry as ar,
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.util import dt as dt_util

from .client import MagpieError
from .const import (
    CONF_CHAT_MODEL,
    CONF_EMBEDDING_MODEL,
    CONF_IMAGE_MODEL,
    CONF_MAX_TOKENS,
    CONF_ROUTING_GROUP,
    CONF_TEMPERATURE,
    CONF_VISION_MODEL,
    DOMAIN,
    config_entry_value,
)
from .coordinator import MagpieCoordinator
from .image import GeneratedImage, async_store_generated_image

_LOGGER = logging.getLogger(__name__)

SERVICE_SUGGEST_AUTOMATIONS = "suggest_automations"
SERVICE_ANALYZE_CAMERA = "analyze_camera"
SERVICE_GENERATE_IMAGE = "generate_image"
SERVICE_GENERATE_EMBEDDING = "generate_embedding"

SERVICES = (
    SERVICE_SUGGEST_AUTOMATIONS,
    SERVICE_ANALYZE_CAMERA,
    SERVICE_GENERATE_IMAGE,
    SERVICE_GENERATE_EMBEDDING,
)

# hass.data key marking that the domain services are registered
DATA_SERVICES = f"{DOMAIN}_services"

ATTR_PROMPT = "prompt"
ATTR_NOTIFY = "notify"
ATTR_MAX_ENTITIES = "max_entities"
ATTR_SIZE = "size"
ATTR_TEXT = "text"

DEFAULT_MAX_ENTITIES = 100
MAX_ENTITIES_LIMIT = 500
DEFAULT_AUTOMATION_TEMPERATURE = 0.2

# Three backtick characters, used to strip markdown fences from model output
FENCE = chr(96) * 3

AUTOMATION_SYSTEM_PROMPT = (
    "You are a Home Assistant automation author. Write one automation in the "
    "Home Assistant YAML configuration format: a top level mapping with "
    "'alias', optionally 'description', and 'triggers', 'conditions' and "
    "'actions' (or the legacy 'trigger', 'condition', 'action' keys). Only "
    "reference entities listed in the supplied home summary. Answer with YAML "
    "only: no prose and no markdown code fences."
)

VISION_SYSTEM_PROMPT = (
    "You describe images from a Home Assistant camera. Answer the question "
    "about the image directly and briefly. If the image does not contain what "
    "was asked about, say so."
)

SUGGEST_AUTOMATIONS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_PROMPT, default=""): cv.string,
        vol.Optional(ATTR_NOTIFY, default=False): cv.boolean,
        vol.Optional(ATTR_MAX_ENTITIES, default=DEFAULT_MAX_ENTITIES): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_ENTITIES_LIMIT)
        ),
    }
)

ANALYZE_CAMERA_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_ENTITY_ID): cv.entity_ids,
        vol.Optional(ATTR_PROMPT, default=""): cv.string,
    }
)

GENERATE_IMAGE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROMPT): cv.string,
        vol.Optional(ATTR_SIZE): cv.string,
    }
)

GENERATE_EMBEDDING_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TEXT): cv.string,
    }
)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _async_get_entry_and_coordinator(
    hass: HomeAssistant,
) -> tuple[ConfigEntry, MagpieCoordinator]:
    """Return the first loaded Magpie config entry and its coordinator."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator = getattr(entry, "runtime_data", None)
        if isinstance(coordinator, MagpieCoordinator):
            return entry, coordinator
    raise HomeAssistantError(
        "No Magpie gateway is loaded; set up the Magpie integration first"
    )


def _model_of_kind(coordinator: MagpieCoordinator, *kinds: str) -> str | None:
    """Return the id of the first model of one of the given kinds."""
    data = coordinator.data
    if data is None:
        return None
    for model in data.models:
        if (model.kind or "") in kinds:
            return model.id
    return None


def _chat_model(entry: ConfigEntry, coordinator: MagpieCoordinator) -> str:
    """Pick the chat model for a service call."""
    model = config_entry_value(entry, CONF_ROUTING_GROUP) or config_entry_value(
        entry, CONF_CHAT_MODEL
    )
    if model:
        return str(model)
    data = coordinator.data
    if data is not None:
        if data.chat_models:
            return data.chat_models[0]
        if data.routing_groups:
            return data.routing_groups[0]
    raise ServiceValidationError(
        "No chat model is configured for the Magpie gateway; set one in the "
        "integration options"
    )


def _vision_model(entry: ConfigEntry, coordinator: MagpieCoordinator) -> str:
    """Pick the vision model for a service call."""
    model = config_entry_value(entry, CONF_VISION_MODEL)
    if model:
        return str(model)
    return _chat_model(entry, coordinator)


def _image_model(entry: ConfigEntry, coordinator: MagpieCoordinator) -> str | None:
    """Pick the image model for a service call."""
    model = config_entry_value(entry, CONF_IMAGE_MODEL)
    if model:
        return str(model)
    return _model_of_kind(coordinator, "image", "image-generation")


def _embedding_model(entry: ConfigEntry, coordinator: MagpieCoordinator) -> str:
    """Pick the embedding model for a service call."""
    model = config_entry_value(entry, CONF_EMBEDDING_MODEL)
    if model:
        return str(model)
    fallback = _model_of_kind(coordinator, "embedding", "embeddings")
    if fallback:
        return fallback
    raise ServiceValidationError(
        "No embedding model is configured for the Magpie gateway; set one in "
        "the integration options"
    )


def _message_text(response: dict[str, Any]) -> str:
    """Extract the assistant text from an OpenAI-style completion response."""
    choices = response.get("choices") or []
    if choices:
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and part.get("type") in (None, "text")
            ]
            return "".join(parts)
    for key in ("output_text", "text"):
        text = response.get(key)
        if isinstance(text, str):
            return text
    return ""


def _strip_fences(text: str) -> str:
    """Remove a surrounding markdown code fence from model output."""
    stripped = text.strip()
    if not stripped.startswith(FENCE):
        return stripped
    lines = stripped.splitlines()[1:]
    while lines and lines[-1].strip().startswith(FENCE):
        lines.pop()
    return "\n".join(lines).strip()


def _describe_home(hass: HomeAssistant, max_entities: int) -> str:
    """Build a compact textual summary of the home for the chat model."""
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    area_registry = ar.async_get(hass)

    states = hass.states.async_all()
    lines: list[str] = []

    area_names = sorted(area.name for area in area_registry.async_list_areas())
    if area_names:
        lines.append("Areas: " + ", ".join(area_names))

    domain_counts: dict[str, int] = {}
    for state in states:
        domain_counts[state.domain] = domain_counts.get(state.domain, 0) + 1
    if domain_counts:
        lines.append(
            "Entity domains: "
            + ", ".join(
                f"{domain}={count}" for domain, count in sorted(domain_counts.items())
            )
        )

    lines.append("Entities:")
    listed = 0
    for state in sorted(states, key=lambda item: item.entity_id):
        if listed >= max_entities:
            lines.append(f"... {len(states) - listed} more entities not listed")
            break
        entity_entry = entity_registry.async_get(state.entity_id)
        if entity_entry is not None and (
            entity_entry.hidden_by or entity_entry.disabled_by
        ):
            continue
        area = None
        if entity_entry is not None:
            if entity_entry.area_id:
                area = area_registry.async_get_area(entity_entry.area_id)
            elif entity_entry.device_id:
                device = device_registry.async_get(entity_entry.device_id)
                if device is not None and device.area_id:
                    area = area_registry.async_get_area(device.area_id)
        area_name = f", {area.name}" if area is not None else ""
        lines.append(f"- {state.entity_id} ({state.name}{area_name}) = {state.state}")
        listed += 1

    return "\n".join(lines)


def _write_bytes(path: str, content: bytes) -> None:
    """Write bytes to disk (executor job)."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(content)


def _magpie_image_entity_id(hass: HomeAssistant) -> str | None:
    """Return the entity_id of the Magpie image entity, if it is loaded."""
    entity_registry = er.async_get(hass)
    for entry in entity_registry.entities.values():
        if entry.platform != DOMAIN or entry.domain != "image":
            continue
        if entry.entity_id in hass.states.async_entity_ids("image"):
            return entry.entity_id
    return None


# --------------------------------------------------------------------------
# service handlers
# --------------------------------------------------------------------------


async def _async_suggest_automations(call: ServiceCall) -> ServiceResponse:
    """Suggest a Home Assistant automation for the current home."""
    hass = call.hass
    entry, coordinator = _async_get_entry_and_coordinator(hass)
    prompt = str(call.data.get(ATTR_PROMPT) or "").strip()
    max_entities = int(call.data.get(ATTR_MAX_ENTITIES, DEFAULT_MAX_ENTITIES))
    notify = bool(call.data.get(ATTR_NOTIFY, False))

    model = _chat_model(entry, coordinator)
    home_summary = _describe_home(hass, max_entities)
    instruction = prompt or (
        "Suggest one useful automation for this home that is not obviously "
        "already configured."
    )
    messages = [
        {"role": "system", "content": AUTOMATION_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": "\n".join(
                [
                    "Home summary:",
                    home_summary,
                    "",
                    f"Request: {instruction}",
                    "",
                    "Return only the YAML automation.",
                ]
            ),
        },
    ]

    temperature = config_entry_value(entry, CONF_TEMPERATURE)
    if temperature is None:
        temperature = DEFAULT_AUTOMATION_TEMPERATURE
    max_tokens = config_entry_value(entry, CONF_MAX_TOKENS)

    try:
        response = await coordinator.client.async_chat_completion(
            model=model,
            messages=messages,
            temperature=float(temperature),
            max_tokens=int(max_tokens) if max_tokens else None,
        )
    except MagpieError as err:
        raise HomeAssistantError(
            f"Magpie could not suggest an automation: {err}"
        ) from err

    yaml_text = _strip_fences(_message_text(response))
    if not yaml_text:
        raise HomeAssistantError("Magpie returned an empty automation suggestion")

    if notify:
        async_create_notification(
            hass,
            yaml_text,
            title="Magpie automation suggestion",
            notification_id=f"{DOMAIN}_automation_suggestion",
        )

    return {"yaml": yaml_text, "model": model}


async def _async_analyze_camera(call: ServiceCall) -> ServiceResponse:
    """Analyze a camera snapshot with the vision model."""
    hass = call.hass
    entry, coordinator = _async_get_entry_and_coordinator(hass)
    entity_ids = call.data[ATTR_ENTITY_ID]
    if isinstance(entity_ids, str):
        entity_ids = [entity_ids]
    if not entity_ids:
        raise ServiceValidationError("Select a camera entity to analyze")

    entity_id = entity_ids[0]
    if hass.states.get(entity_id) is None:
        raise ServiceValidationError(f"Entity {entity_id} does not exist")
    if not entity_id.startswith("camera."):
        raise ServiceValidationError(f"Entity {entity_id} is not a camera")

    prompt = str(call.data.get(ATTR_PROMPT) or "").strip()
    if not prompt:
        prompt = "Describe what is visible in this image."

    try:
        image = await async_get_camera_image(hass, entity_id)
    except (HomeAssistantError, KeyError) as err:
        raise HomeAssistantError(
            f"Could not get an image from {entity_id}: {err}"
        ) from err

    content_type = image.content_type or "image/jpeg"
    encoded = base64.b64encode(image.content).decode("ascii")
    data_url = f"data:{content_type};base64,{encoded}"
    model = _vision_model(entry, coordinator)

    messages = [
        {"role": "system", "content": VISION_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        },
    ]

    try:
        response = await coordinator.client.async_chat_completion(
            model=model, messages=messages
        )
    except MagpieError as err:
        raise HomeAssistantError(
            f"Magpie could not analyze {entity_id}: {err}"
        ) from err

    analysis = _message_text(response).strip()
    if not analysis:
        raise HomeAssistantError(f"Magpie returned no analysis for {entity_id}")

    return {"analysis": analysis, "model": model, "camera": entity_id}


async def _async_generate_image(call: ServiceCall) -> ServiceResponse:
    """Generate an image and expose it on the Magpie image entity."""
    hass = call.hass
    entry, coordinator = _async_get_entry_and_coordinator(hass)
    prompt = str(call.data[ATTR_PROMPT]).strip()
    if not prompt:
        raise ServiceValidationError("A prompt is required to generate an image")

    size = call.data.get(ATTR_SIZE)
    model = _image_model(entry, coordinator)

    try:
        response = await coordinator.client.async_generate_image(
            prompt=prompt,
            model=model,
            size=str(size) if size else None,
        )
    except MagpieError as err:
        raise HomeAssistantError(f"Magpie could not generate an image: {err}") from err

    items = response.get("data") or []
    if not items:
        raise HomeAssistantError("Magpie returned no image")
    item = items[0] if isinstance(items[0], dict) else {}
    encoded = item.get("b64_json")
    if not encoded:
        raise HomeAssistantError(
            "Magpie returned an image without inline data; only base64 image "
            "responses are supported"
        )

    try:
        content = base64.b64decode(encoded)
    except (ValueError, TypeError) as err:
        raise HomeAssistantError("Magpie returned undecodable image data") from err

    created = dt_util.utcnow()
    path = hass.config.path(
        "magpie",
        "generated_images",
        f"{created.strftime('%Y%m%dT%H%M%S%f')}.png",
    )
    await hass.async_add_executor_job(_write_bytes, path, content)

    async_store_generated_image(
        hass,
        GeneratedImage(
            content=content,
            content_type="image/png",
            prompt=prompt,
            model=model,
            created=created,
            path=path,
        ),
    )

    return {
        "image": path,
        "entity_id": _magpie_image_entity_id(hass),
        "content_type": "image/png",
        "size_bytes": len(content),
        "model": model,
    }


async def _async_generate_embedding(call: ServiceCall) -> ServiceResponse:
    """Create an embedding vector for a piece of text."""
    hass = call.hass
    entry, coordinator = _async_get_entry_and_coordinator(hass)
    text = str(call.data[ATTR_TEXT]).strip()
    if not text:
        raise ServiceValidationError("Text is required to create an embedding")

    model = _embedding_model(entry, coordinator)

    try:
        response = await coordinator.client.async_embeddings(input=text, model=model)
    except MagpieError as err:
        raise HomeAssistantError(
            f"Magpie could not create an embedding: {err}"
        ) from err

    items = response.get("data") or []
    embedding = (
        items[0].get("embedding") if items and isinstance(items[0], dict) else None
    )
    if not embedding:
        raise HomeAssistantError("Magpie returned no embedding vector")

    return {
        "embedding": list(embedding),
        "dimensions": len(embedding),
        "model": model,
    }


# --------------------------------------------------------------------------
# registration
# --------------------------------------------------------------------------


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register the Magpie services once for the whole domain.

    Every service is registered with its name written out literally: hassfest
    (and static linters) only recognise async_register calls whose service
    argument is a constant, so a loop over a mapping would look unregistered.
    """
    data = hass.data.setdefault(DATA_SERVICES, {})
    if data.get("registered"):
        return

    if not hass.services.has_service(DOMAIN, "suggest_automations"):
        hass.services.async_register(
            DOMAIN,
            "suggest_automations",
            _async_suggest_automations,
            schema=SUGGEST_AUTOMATIONS_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    if not hass.services.has_service(DOMAIN, "analyze_camera"):
        hass.services.async_register(
            DOMAIN,
            "analyze_camera",
            _async_analyze_camera,
            schema=ANALYZE_CAMERA_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    if not hass.services.has_service(DOMAIN, "generate_image"):
        hass.services.async_register(
            DOMAIN,
            "generate_image",
            _async_generate_image,
            schema=GENERATE_IMAGE_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )
    if not hass.services.has_service(DOMAIN, "generate_embedding"):
        hass.services.async_register(
            DOMAIN,
            "generate_embedding",
            _async_generate_embedding,
            schema=GENERATE_EMBEDDING_SCHEMA,
            supports_response=SupportsResponse.OPTIONAL,
        )

    data["registered"] = True
    _LOGGER.debug("Registered Magpie services: %s", ", ".join(SERVICES))


async def async_unload_services(hass: HomeAssistant) -> None:
    """Remove the Magpie services."""
    data = hass.data.get(DATA_SERVICES)
    if not isinstance(data, dict) or not data.get("registered"):
        return

    for name in SERVICES:
        if hass.services.has_service(DOMAIN, name):
            hass.services.async_remove(DOMAIN, name)

    data["registered"] = False
    _LOGGER.debug("Unregistered Magpie services")
