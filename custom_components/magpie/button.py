"""Button platform for the Magpie integration."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MagpieCoordinator
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Magpie button platform."""
    coordinator: MagpieCoordinator = entry.runtime_data
    async_add_entities([MagpieReloadButton(coordinator, entry)])


class MagpieReloadButton(MagpieEntity, ButtonEntity):
    """Reload the Magpie config entry."""

    _attr_translation_key = "reload"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: MagpieCoordinator, entry: ConfigEntry) -> None:
        """Initialize the button."""
        MagpieEntity.__init__(self, coordinator, entry)

    @property
    def unique_id(self) -> str:
        """Return the stable unique id.

        MagpieEntity.build_unique_id is a helper method, so the entity property is
        built from it explicitly.
        """
        return MagpieEntity.build_unique_id(self, "button", "reload")

    async def async_press(self) -> None:
        """Reload the integration."""
        _LOGGER.debug("Reloading Magpie entry %s on demand", self.entry.entry_id)
        await self.hass.config_entries.async_reload(self.entry.entry_id)
