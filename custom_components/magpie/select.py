"""Select platform for the Magpie integration."""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CHAT_MODEL, CONF_ROUTING_GROUP, config_entry_value
from .coordinator import MagpieCoordinator
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

NONE_OPTION = "(none)"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Magpie select entities."""
    coordinator: MagpieCoordinator = entry.runtime_data
    async_add_entities(
        [
            MagpieChatModelSelect(coordinator, entry),
            MagpieRoutingGroupSelect(coordinator, entry),
        ]
    )


class MagpieSelectEntity(MagpieEntity, SelectEntity):
    """Base class for Magpie selects that persist their value in the entry options."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_should_poll = False

    #: Option stored in the config entry when this option is selected.
    _option_key: str

    def __init__(self, coordinator: MagpieCoordinator, entry: ConfigEntry) -> None:
        """Initialize the select entity."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = MagpieEntity.build_unique_id(
            self, "select", self._option_key
        )

    @property
    def unique_id(self) -> str:
        """Return the stable unique ID.

        MagpieEntity.build_unique_id is a builder helper that shadows the
        Entity.unique_id property, so the property is restored here.
        """
        return self._attr_unique_id

    async def async_added_to_hass(self) -> None:
        """Follow entry updates: options are applied live, without a reload."""
        await super().async_added_to_hass()
        self.async_on_remove(self.entry.add_update_listener(self._async_entry_updated))

    async def _async_entry_updated(
        self, hass: HomeAssistant, entry: ConfigEntry
    ) -> None:
        """Show the stored option again after the entry's options changed."""
        self.async_write_ha_state()

    @property
    def options(self) -> list[str]:
        """Return the selectable options."""
        raise NotImplementedError

    @property
    def current_option(self) -> str | None:
        """Return the option currently stored in the config entry."""
        return self._stored_option

    @property
    def _stored_option(self) -> str | None:
        """Return the raw value persisted in the config entry."""
        return config_entry_value(self.entry, self._option_key, None)

    async def async_select_option(self, option: str) -> None:
        """Persist the selected option in the config entry options."""
        if option not in self.options:
            raise HomeAssistantError(f"Unsupported option for {self.entity_id}: {option}")

        value = self._to_stored(option)
        if value == (self._stored_option or ""):
            return

        self.hass.config_entries.async_update_entry(
            self.entry,
            options={**self.entry.options, self._option_key: value},
        )
        # Saving options no longer reloads the entry, so publish the new state.
        self.async_write_ha_state()

    def _to_stored(self, option: str) -> str:
        """Translate a UI option into the value stored in the entry options."""
        return option


class MagpieChatModelSelect(MagpieSelectEntity):
    """Select the chat model used by the conversation agent."""

    _attr_translation_key = "chat_model"
    _option_key = CONF_CHAT_MODEL

    @property
    def options(self) -> list[str]:
        """Return the chat models reported by the gateway."""
        return list(self.coordinator.chat_model_ids)

    @property
    def current_option(self) -> str | None:
        """Return the configured chat model, if it is still offered."""
        stored = self._stored_option
        return stored if stored in self.options else None


class MagpieRoutingGroupSelect(MagpieSelectEntity):
    """Select the Magpie routing group used for chat requests."""

    _attr_translation_key = "routing_group"
    _option_key = CONF_ROUTING_GROUP

    @property
    def options(self) -> list[str]:
        """Return the routing groups reported by the gateway."""
        return [NONE_OPTION, *self.coordinator.routing_group_ids]

    @property
    def current_option(self) -> str | None:
        """Return the configured routing group, or the "(none)" option."""
        stored = self._stored_option
        if stored and stored in self.options:
            return stored
        return NONE_OPTION

    def _to_stored(self, option: str) -> str:
        """Store an empty string when no routing group is selected."""
        return "" if option == NONE_OPTION else option