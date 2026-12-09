"""Magpie custom integration for Home Assistant."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv

from .client import (
    MagpieApiError,
    MagpieCannotConnect,
    MagpieClient,
    MagpieInvalidAuth,
)
from .const import (
    CONF_API_KEY,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
    config_entry_value,
)
from .coordinator import MagpieCoordinator

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Type alias for the config entry with coordinator data
MagpieConfigEntry = ConfigEntry[MagpieCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: MagpieConfigEntry) -> bool:
    """Set up Magpie from a config entry.
    
    Args:
        hass: Home Assistant instance
        entry: Config entry
        
    Returns:
        True if setup succeeded
        
    Raises:
        ConfigEntryAuthFailed: If authentication failed
        ConfigEntryNotReady: If the gateway is not reachable
    """
    url = config_entry_value(entry, CONF_URL)
    api_key = config_entry_value(entry, CONF_API_KEY)

    _LOGGER.debug("Setting up Magpie at %s", url)

    # Create client
    client = MagpieClient(hass, url, api_key)

    # Test connection
    try:
        await client.async_hello()
    except MagpieInvalidAuth as e:
        raise ConfigEntryAuthFailed(str(e)) from e
    except MagpieCannotConnect as e:
        raise ConfigEntryNotReady(str(e)) from e
    except MagpieApiError as e:
        raise ConfigEntryNotReady(f"Gateway error: {e}") from e

    # Create coordinator
    coordinator = MagpieCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    # Store coordinator in entry
    entry.runtime_data = coordinator

    # Forward platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Register services
    try:
        from . import services

        await services.async_setup_services(hass)
    except ImportError:
        _LOGGER.debug("Services module not yet available")

    # Listen for options changes
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: MagpieConfigEntry) -> bool:
    """Unload a Magpie config entry.
    
    Args:
        hass: Home Assistant instance
        entry: Config entry
        
    Returns:
        True if unload succeeded
    """
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        # Remove services when last entry is unloaded
        all_entries = hass.config_entries.async_entries(DOMAIN)
        if len(all_entries) <= 1:
            try:
                from . import services

                await services.async_unload_services(hass)
            except ImportError:
                pass

    return unload_ok


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the domain services once, before any entry is set up.

    Registering at domain level (rather than per entry) is what the HA
    quality scale's action-setup rule asks for; the per-entry call stays as
    a safety net and is idempotent.
    """
    from .services import async_setup_services

    await async_setup_services(hass)
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: MagpieConfigEntry
) -> None:
    """Handle a config entry update.

    Only the connection settings (gateway URL, API key) need a reload: they
    build the client. Every other option (models, routing group, prompt,
    sampling, usage polling) is read live from the entry, so picking a model on
    the dashboard must not tear down and rebuild every Magpie entity. The scan
    interval is applied to the running coordinator.
    """
    coordinator = entry.runtime_data
    client = coordinator.client

    url = str(config_entry_value(entry, CONF_URL) or "").rstrip("/")
    api_key = config_entry_value(entry, CONF_API_KEY)
    if url != client.url or (api_key or None) != (client.api_key or None):
        _LOGGER.debug("Reloading Magpie entry: connection settings changed")
        await hass.config_entries.async_reload(entry.entry_id)
        return

    interval = timedelta(
        seconds=config_entry_value(entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    if coordinator.update_interval != interval:
        _LOGGER.debug("Magpie scan interval changed to %s", interval)
        coordinator.update_interval = interval
