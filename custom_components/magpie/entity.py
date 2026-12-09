"""Base entity for the Magpie integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, NAME
from .coordinator import MagpieCoordinator

_LOGGER = logging.getLogger(__name__)


def async_remove_orphaned_entities(
    hass: Any, entry: Any, prefix: str, valid_keys: set[str]
) -> None:
    """Remove registry entries of dynamic entities that no longer exist.

    Dynamic entities (quota sensors, provider rate-limit sensors) are only
    tracked for the lifetime of one platform setup, so a window that
    disappeared while Home Assistant was off would otherwise leave a dead
    registry entry behind on every restart.
    """
    registry = er.async_get(hass)
    for reg_entry in list(registry.entities.values()):
        if reg_entry.config_entry_id != entry.entry_id:
            continue
        unique_id = reg_entry.unique_id or ""
        if not unique_id.startswith(prefix):
            continue
        if unique_id[len(prefix) :] in valid_keys:
            continue
        _LOGGER.debug("Removing orphaned entity %s", reg_entry.entity_id)
        registry.async_remove(reg_entry.entity_id)


class MagpieEntity(CoordinatorEntity[MagpieCoordinator]):
    """Base entity for Magpie integration."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MagpieCoordinator, entry):
        """Initialize the entity.
        
        Args:
            coordinator: The Magpie coordinator
            entry: The config entry
        """
        super().__init__(coordinator)
        self.entry = entry

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the gateway device."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.entry.entry_id)},
            manufacturer=MANUFACTURER,
            model="Gateway",
            name=NAME + " Gateway",
            sw_version=self.coordinator.data.version if self.coordinator.data else None,
        )

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        return self.coordinator.last_update_success

    def build_unique_id(self, *parts: str) -> str:
        """Build a stable unique_id (not the Entity.unique_id property).
        
        Args:
            *parts: Parts to join with the entry ID
            
        Returns:
            Stable unique ID
        """
        all_parts = [self.entry.entry_id, *parts]
        return "_".join(all_parts)
