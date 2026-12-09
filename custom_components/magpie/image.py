"""Image platform for the Magpie integration."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import MagpieCoordinator
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0

# hass.data key holding the last image produced by magpie.generate_image
DATA_GENERATED_IMAGE = "generated_image"
# fallback hass.data key, used only when hass.data[DOMAIN] is not a dict
DATA_STORE_KEY = f"{DOMAIN}_image_store"

# Signal fired whenever a new image lands in the store
SIGNAL_IMAGE_UPDATED = f"{DOMAIN}_image_updated"


@dataclass(frozen=True)
class GeneratedImage:
    """An image produced by the Magpie image model."""

    content: bytes
    content_type: str = "image/png"
    prompt: str = ""
    model: str | None = None
    created: datetime | None = None
    path: str | None = None


@callback
def async_get_store(hass: HomeAssistant) -> dict[str, Any]:
    """Return the shared Magpie storage dict, creating it when needed."""
    data = hass.data.get(DOMAIN)
    if isinstance(data, dict):
        return data
    if data is None:
        data = {}
        hass.data[DOMAIN] = data
        return data
    # Something else already owns hass.data[DOMAIN] and it is not a dict;
    # keep our own namespace instead of clobbering it.
    return hass.data.setdefault(DATA_STORE_KEY, {})


@callback
def async_get_generated_image(hass: HomeAssistant) -> GeneratedImage | None:
    """Return the most recently generated image, if any."""
    image = async_get_store(hass).get(DATA_GENERATED_IMAGE)
    return image if isinstance(image, GeneratedImage) else None


@callback
def async_store_generated_image(hass: HomeAssistant, image: GeneratedImage) -> None:
    """Store a freshly generated image and notify the image entity."""
    async_get_store(hass)[DATA_GENERATED_IMAGE] = image
    async_dispatcher_send(hass, SIGNAL_IMAGE_UPDATED)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Magpie image platform."""
    coordinator: MagpieCoordinator = entry.runtime_data
    async_add_entities([MagpieGeneratedImageEntity(coordinator, entry)])


class MagpieGeneratedImageEntity(MagpieEntity, ImageEntity):
    """The most recently generated Magpie image."""

    _attr_content_type = "image/png"
    _attr_translation_key = "latest"

    def __init__(self, coordinator: MagpieCoordinator, entry: ConfigEntry) -> None:
        """Initialize the entity."""
        MagpieEntity.__init__(self, coordinator, entry)
        ImageEntity.__init__(self, coordinator.hass)

    @property
    def unique_id(self) -> str:
        """Return the stable unique id.

        MagpieEntity.build_unique_id is a helper method, so the entity property is
        built from it explicitly.
        """
        return MagpieEntity.build_unique_id(self, "image", "latest")

    @property
    def content_type(self) -> str:
        """Return the content type of the stored image."""
        image = async_get_generated_image(self.hass)
        return image.content_type if image else "image/png"

    @property
    def image_last_updated(self) -> datetime | None:
        """Return when the stored image was created."""
        image = async_get_generated_image(self.hass)
        return image.created if image else None

    async def async_added_to_hass(self) -> None:
        """Subscribe to new images."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_IMAGE_UPDATED, self._handle_new_image
            )
        )

    @callback
    def _handle_new_image(self) -> None:
        """Write state after a new image was stored."""
        self.async_write_ha_state()

    async def async_image(self) -> bytes | None:
        """Return the bytes of the latest generated image."""
        image = async_get_generated_image(self.hass)
        if image is None:
            return None
        return image.content
