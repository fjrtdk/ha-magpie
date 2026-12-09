"""Tests for the Magpie client."""
from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.magpie.client import (
    MagpieCannotConnect,
    MagpieClient,
    MagpieInvalidAuth,
    MagpieModel,
    MagpieModelNotFound,
)
from custom_components.magpie.const import DEFAULT_KEY, DEFAULT_URL


@pytest.mark.asyncio
async def test_client_hello(hass: HomeAssistant, mock_gateway):
    """Test the hello endpoint."""
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    result = await client.async_hello()
    
    assert result["name"] == "magpie"
    assert "version" in result


@pytest.mark.asyncio
async def test_client_get_models(hass: HomeAssistant, mock_gateway):
    """Test fetching models."""
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    models = await client.async_get_models("chat")
    
    assert isinstance(models, list)
    assert len(models) > 0
    assert all(isinstance(m, MagpieModel) for m in models)
    assert all(m.id for m in models)


@pytest.mark.asyncio
async def test_client_model_from_payload():
    """Test MagpieModel creation from payload."""
    payload = {
        "id": "auto/test-model",
        "display_name": "Test Model",
        "kind": None,
        "owned_by": "test",
        "context_window": 4096,
        "max_output_tokens": 2048,
        "tool_call": True,
        "reasoning": False,
        "modalities": {"input": ["text"], "output": ["text"]},
        "free": False,
    }
    
    model = MagpieModel.from_payload(payload)
    
    assert model.id == "auto/test-model"
    assert model.display_name == "Test Model"
    assert model.is_chat is True
    assert model.supports_tools is True
    assert model.supports_vision is False


@pytest.mark.asyncio
async def test_client_quotas(hass: HomeAssistant, mock_gateway):
    """Test fetching quotas."""
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    quotas = await client.async_quotas()
    
    assert "data" in quotas
    assert isinstance(quotas["data"], list)
    assert len(quotas["data"]) > 0


@pytest.mark.asyncio
async def test_client_usage(hass: HomeAssistant, mock_gateway):
    """Test fetching usage."""
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    usage = await client.async_usage("7d")
    
    assert "period" in usage
    assert usage["period"] == "7d"
    assert "calls" in usage


@pytest.mark.asyncio
async def test_client_route(hass: HomeAssistant, mock_gateway):
    """Test fetching route information."""
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    route = await client.async_route("test_session")
    
    assert "route" in route
    assert "session" in route
