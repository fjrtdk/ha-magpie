"""Tests for the Magpie diagnostics."""
from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.magpie.const import DEFAULT_KEY, DOMAIN
from custom_components.magpie.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_secrets(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """The api key and account emails never appear in diagnostics."""
    result = await async_get_config_entry_diagnostics(hass, setup_magpie)
    text = json.dumps(result)

    assert result["entry"]["domain"] == DOMAIN
    assert result["entry"]["data"]["api_key"] == "**REDACTED**"
    assert DEFAULT_KEY not in text
    assert "**REDACTED**" in text


async def test_diagnostics_reports_state(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Diagnostics carry gateway, model, quota and usage summaries."""
    result = await async_get_config_entry_diagnostics(hass, setup_magpie)

    gateway = result["gateway"]
    assert gateway["url"]
    assert gateway["reachable"] is True
    assert gateway["version"]
    assert gateway["last_update_success"] is True

    models = result["models"]
    assert models["total"] > 0
    assert models["chat"] > 0
    assert sum(models["by_kind"].values()) == models["total"]

    quotas = result["quotas"]
    assert quotas["items"] > 0
    assert quotas["providers"]
    assert len(quotas["windows"]) == quotas["items"]

    usage = result["usage"]
    assert usage["enabled"] is False
    assert "models_count" in usage["summary"]


async def test_diagnostics_keeps_provider_and_plan(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Quota items keep provider and plan while the account is redacted."""
    result = await async_get_config_entry_diagnostics(hass, setup_magpie)
    windows = result["quotas"]["windows"]
    assert windows

    with_user = [item for item in windows if "user" in item]
    for item in with_user:
        assert item["user"] == "**REDACTED**"
    for item in windows:
        assert item["provider"]
        assert "name" in item
