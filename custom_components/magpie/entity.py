"""Base entity for the Magpie integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant, callback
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


@callback
def async_migrate_unique_ids(
    hass: HomeAssistant,
    entry: Any,
    platform_domain: str,
    prefix: str,
    renames: dict[str, str],
) -> None:
    """Move registry entries from legacy unique_ids to their new ids.

    `renames` maps the legacy id suffix to the new one (both appended to
    `prefix`). An entity keeps its entity_id, history and customisations; an
    entry is only moved when the target id is not taken yet.
    """
    registry = er.async_get(hass)
    for legacy, new in renames.items():
        if legacy == new:
            continue
        entity_id = registry.async_get_entity_id(
            platform_domain, DOMAIN, f"{prefix}{legacy}"
        )
        if entity_id is None:
            continue
        reg_entry = registry.async_get(entity_id)
        if reg_entry is None or reg_entry.config_entry_id != entry.entry_id:
            continue
        if registry.async_get_entity_id(platform_domain, DOMAIN, f"{prefix}{new}"):
            continue
        _LOGGER.debug("Migrating unique_id of %s to the new quota key", entity_id)
        registry.async_update_entity(entity_id, new_unique_id=f"{prefix}{new}")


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
