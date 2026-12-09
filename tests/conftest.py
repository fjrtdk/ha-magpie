"""Shared fixtures for the magpie integration test suite.

Probe payloads in docs/probes/ are real responses captured from a live
Magpie gateway, so fixtures stay faithful to the wire format.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.magpie.const import (
    CONF_API_KEY,
    CONF_URL,
    DEFAULT_KEY,
    DEFAULT_URL,
    DOMAIN,
)

pytest_plugins = "pytest_homeassistant_custom_component"

PROBES = Path(__file__).parent.parent / "docs" / "probes"


def load_probe(name: str) -> Any:
    """Return a probe payload by file name (e.g. 'hello.json')."""
    return json.loads((PROBES / name).read_text())


def usage_7d() -> dict[str, Any]:
    """The captured usage payload relabelled to the 7-day window."""
    payload = load_probe("usage.json")
    payload["period"] = "7d"
    return payload


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components in every test."""
    yield


@pytest.fixture
def mock_gateway(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Register the Magpie gateway endpoints with real probe payloads."""
    aioclient_mock.get(f"{DEFAULT_URL}/api/hello", json=load_probe("hello.json"))
    aioclient_mock.get(f"{DEFAULT_URL}/v1/models", json=load_probe("models_all.json"))
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/models?kind=all", json=load_probe("models_all.json")
    )
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/models?kind=chat", json=load_probe("models_all.json")
    )
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/magpie/quotas", json=load_probe("quotas.json")
    )
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/magpie/usage?period=7d", json=usage_7d()
    )
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/magpie/usage?period=30d", json=load_probe("usage.json")
    )
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/magpie/route?session=test_session",
        json=load_probe("route_real.json"),
    )
    return aioclient_mock


@pytest.fixture
def config_data() -> dict[str, Any]:
    """Minimal config entry data pointing at the default local gateway."""
    return {CONF_URL: DEFAULT_URL, CONF_API_KEY: DEFAULT_KEY}


@pytest.fixture
def mock_config_entry(config_data: dict[str, Any]) -> MockConfigEntry:
    """A config entry that has not been added to hass yet."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Magpie Gateway",
        data=config_data,
        options={},
        entry_id="01MAGPIETESTENTRY0000000",
        version=1,
    )


@pytest.fixture
async def setup_magpie(
    hass: HomeAssistant,
    mock_gateway: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> MockConfigEntry:
    """Set the entry up end to end against the mocked gateway."""
    # The conversation platform needs the `homeassistant` component's exposed
    # entities; without it HA logs a setup failure and silently skips the
    # conversation and ai_task platforms.
    assert await async_setup_component(hass, "homeassistant", {})
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry
