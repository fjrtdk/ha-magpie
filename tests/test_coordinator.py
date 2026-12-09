"""Tests for the Magpie coordinator."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.magpie.client import MagpieClient
from custom_components.magpie.const import DEFAULT_KEY, DEFAULT_URL, DOMAIN
from custom_components.magpie.coordinator import MagpieCoordinator, QuotaWindow


@pytest.mark.asyncio
async def test_coordinator_data_refresh(hass: HomeAssistant, mock_gateway, mock_config_entry):
    """Test coordinator data refresh."""
    mock_config_entry.add_to_hass(hass)
    
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    
    await coordinator.async_refresh()
    
    assert coordinator.data is not None
    assert coordinator.data.reachable is True
    assert coordinator.data.version is not None
    assert coordinator.data.latency_ms is not None
    assert len(coordinator.data.models) > 0


@pytest.mark.asyncio
async def test_coordinator_chat_model_ids(hass: HomeAssistant, mock_gateway, mock_config_entry):
    """Test extracting chat model IDs."""
    mock_config_entry.add_to_hass(hass)
    
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    
    await coordinator.async_refresh()
    
    chat_ids = coordinator.chat_model_ids
    assert isinstance(chat_ids, list)
    assert len(chat_ids) > 0


@pytest.mark.asyncio
async def test_quota_windows(hass: HomeAssistant, mock_gateway, mock_config_entry):
    """Test quota window generation."""
    mock_config_entry.add_to_hass(hass)
    
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    
    await coordinator.async_refresh()
    
    windows = coordinator.quota_windows()
    
    assert isinstance(windows, list)
    assert all(isinstance(w, QuotaWindow) for w in windows)
    assert all(w.key for w in windows)  # All must have keys
    assert all(w.provider for w in windows)  # All must have provider


@pytest.mark.asyncio
async def test_quota_window_stability(hass: HomeAssistant, mock_gateway, mock_config_entry):
    """Test that quota window keys are stable."""
    mock_config_entry.add_to_hass(hass)
    
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    coordinator = MagpieCoordinator(hass, mock_config_entry, client)
    
    await coordinator.async_refresh()
    windows1 = coordinator.quota_windows()
    
    # Refresh again
    await coordinator.async_refresh()
    windows2 = coordinator.quota_windows()
    
    # Keys should be identical
    keys1 = {w.key for w in windows1}
    keys2 = {w.key for w in windows2}
    
    assert keys1 == keys2
