"""Tests for the Magpie image entity."""
from __future__ import annotations

from datetime import timedelta

from homeassistant.components.image.const import DATA_COMPONENT as IMAGE_DATA
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.magpie.image import GeneratedImage, async_store_generated_image

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x01" * 16


def _image_entity_id(hass: HomeAssistant) -> str:
    """Return the single image entity of the integration."""
    entity_ids = hass.states.async_entity_ids("image")
    assert len(entity_ids) == 1
    return entity_ids[0]


async def test_image_entity_has_no_image_before_generation(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Before the first generation the entity has no image and no timestamp."""
    entity_id = _image_entity_id(hass)
    state = hass.states.get(entity_id)
    assert state.state == "unknown"

    entity = hass.data[IMAGE_DATA].get_entity(entity_id)
    assert entity is not None
    assert entity.unique_id == f"{setup_magpie.entry_id}_image_latest"
    assert entity.content_type == "image/png"
    assert await entity.async_image() is None
    assert entity.image_last_updated is None


async def test_image_entity_serves_stored_bytes(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """A stored image is served as bytes and dated."""
    entity_id = _image_entity_id(hass)
    entity = hass.data[IMAGE_DATA].get_entity(entity_id)
    created = dt_util.utcnow() - timedelta(seconds=5)

    async_store_generated_image(
        hass,
        GeneratedImage(
            content=PNG_BYTES,
            content_type="image/png",
            prompt="a test image",
            model="test/image",
            created=created,
        ),
    )
    await hass.async_block_till_done()

    assert await entity.async_image() == PNG_BYTES
    assert entity.image_last_updated == created
