"""Tests for the Magpie binary sensor platform."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.magpie.const import DEFAULT_URL, DOMAIN
from custom_components.magpie.coordinator import MagpieCoordinator

PROBES = Path(__file__).parent.parent / "docs" / "probes"


def load_probe(name: str) -> Any:
    """Return a probe payload captured from a live gateway."""
    return json.loads((PROBES / name).read_text())


async def test_gateway_reachable(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """The connectivity sensor follows the gateway's own liveness answer."""
    entry = setup_magpie
    state = hass.states.get("binary_sensor.magpie_gateway_reachable")

    assert state is not None
    assert state.state == "on"
    assert state.attributes["device_class"] == "connectivity"

    registry = er.async_get(hass)
    assert registry.async_get("binary_sensor.magpie_gateway_reachable").unique_id == (
        f"{entry.entry_id}_binary_sensor_reachable"
    )


async def test_provider_rate_limit_sensors(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """A provider with headroom is off; a provider it cannot speak for has none."""
    codex = hass.states.get("binary_sensor.magpie_gateway_codex_rate_limit")
    assert codex is not None
    assert codex.state == "off"
    assert codex.attributes["device_class"] == "problem"
    assert codex.attributes["provider"] == "codex"
    assert codex.attributes["resets_at"].startswith("2026-12-13T16:46:38")

    grok = hass.states.get("binary_sensor.magpie_gateway_grok_rate_limit")
    assert grok is not None
    assert grok.state == "off"
    assert grok.attributes["provider"] == "grok"

    # A balance row with no windows and no 429 says nothing about rate limits.
    assert hass.states.get("binary_sensor.magpie_gateway_opencode_zen_rate_limit") is None


async def test_rate_limit_turns_on_when_a_window_is_exhausted(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """remaining <= 0 is the gateway telling us the quota is gone."""
    coordinator: MagpieCoordinator = setup_magpie.runtime_data
    quotas = [
        {
            "provider": "codex",
            "name": "Codex",
            "kind": "subscription",
            "plan": "free",
            "windows": [
                {
                    "name": "30 days",
                    "used": 100,
                    "remaining": 0,
                    "resetsAt": "2026-12-10T00:00:00Z",
                }
            ],
        }
    ]
    coordinator.async_set_updated_data(replace(coordinator.data, quotas=quotas))
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.magpie_gateway_codex_rate_limit")
    assert state is not None
    assert state.state == "on"
    assert state.attributes["provider"] == "codex"
    assert state.attributes["resets_at"] == "2026-12-10T00:00:00+00:00"


async def test_rate_limit_from_a_429_error(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """An error naming a 429 is enough to report the provider as limited."""
    coordinator: MagpieCoordinator = setup_magpie.runtime_data
    quotas = [
        {
            "provider": "acme",
            "name": "Acme",
            "kind": "balance",
            "windows": [],
            "error": "HTTP 429: too many requests, retry later",
        }
    ]
    coordinator.async_set_updated_data(replace(coordinator.data, quotas=quotas))
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.magpie_gateway_acme_rate_limit")
    assert state is not None
    assert state.state == "on"
    assert state.attributes["provider"] == "acme"


async def test_reachable_turns_off_when_hello_fails(
    hass: HomeAssistant, setup_magpie: MockConfigEntry, aioclient_mock
) -> None:
    """A failed /api/hello turns the connectivity sensor off, not unavailable."""
    coordinator: MagpieCoordinator = setup_magpie.runtime_data

    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{DEFAULT_URL}/api/hello",
        exc=aiohttp.ClientConnectionError("gateway went away"),
    )

    await coordinator.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get("binary_sensor.magpie_gateway_reachable")
    assert state is not None
    assert state.state == "off"
    assert state.state != "unavailable"


async def test_provider_sensors_are_added_and_removed(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Provider sensors appear with the payload and go away with it."""
    coordinator: MagpieCoordinator = setup_magpie.runtime_data
    registry = er.async_get(hass)

    coordinator.async_set_updated_data(replace(coordinator.data, quotas=[]))
    await hass.async_block_till_done()

    assert hass.states.get("binary_sensor.magpie_gateway_codex_rate_limit") is None
    assert (
        registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            f"{setup_magpie.entry_id}_binary_sensor_rate_limit_codex",
        )
        is None
    )
