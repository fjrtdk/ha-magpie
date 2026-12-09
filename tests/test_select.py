"""Tests for the Magpie select platform."""
from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID, ATTR_OPTION, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.magpie as magpie
from custom_components.magpie.const import (
    CONF_CHAT_MODEL,
    CONF_ROUTING_GROUP,
    DOMAIN,
)
from custom_components.magpie.select import NONE_OPTION

CHAT_UNIQUE_ID = "{entry_id}_select_chat_model"
GROUP_UNIQUE_ID = "{entry_id}_select_routing_group"


@pytest.fixture
def select_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Forward only the select platform of the integration."""
    monkeypatch.setattr(magpie, "PLATFORMS", [Platform.SELECT])


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry, template: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "select", DOMAIN, template.format(entry_id=entry.entry_id)
    )
    assert entity_id is not None, f"select entity {template} was not registered"
    return entity_id


async def _select(
    hass: HomeAssistant, entity_id: str, option: str
) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_selects_expose_gateway_options(
    hass: HomeAssistant,
    select_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """Both selects list what the gateway reports and start unset / at (none)."""
    await _setup(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data

    chat_id = _entity_id(hass, mock_config_entry, CHAT_UNIQUE_ID)
    group_id = _entity_id(hass, mock_config_entry, GROUP_UNIQUE_ID)

    chat_options = hass.states.get(chat_id).attributes["options"]
    group_options = hass.states.get(group_id).attributes["options"]

    assert chat_options == list(coordinator.chat_model_ids)
    assert chat_options, "the gateway reports chat models"
    assert group_options == [NONE_OPTION, *coordinator.routing_group_ids]
    assert len(group_options) > 1

    # Nothing configured yet: no chat model chosen, no routing group.
    assert hass.states.get(chat_id).state == "unknown"
    assert hass.states.get(group_id).state == NONE_OPTION


async def test_select_chat_model_persists_option(
    hass: HomeAssistant,
    select_only: None,
    mock_config_entry: MockConfigEntry,
    config_data: dict,
    mock_gateway,
) -> None:
    """Selecting a chat model is stored in the entry options, not in data."""
    await _setup(hass, mock_config_entry)
    chat_id = _entity_id(hass, mock_config_entry, CHAT_UNIQUE_ID)
    option = hass.states.get(chat_id).attributes["options"][0]

    await _select(hass, chat_id, option)

    assert mock_config_entry.options[CONF_CHAT_MODEL] == option
    assert mock_config_entry.data == config_data
    assert hass.states.get(chat_id).state == option


async def test_select_routing_group_persists_option(
    hass: HomeAssistant,
    select_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """Selecting a routing group is stored in the entry options."""
    await _setup(hass, mock_config_entry)
    group_id = _entity_id(hass, mock_config_entry, GROUP_UNIQUE_ID)
    option = hass.states.get(group_id).attributes["options"][1]

    await _select(hass, group_id, option)

    assert mock_config_entry.options[CONF_ROUTING_GROUP] == option
    assert hass.states.get(group_id).state == option


async def test_select_none_routing_group_clears_option(
    hass: HomeAssistant,
    select_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """Choosing (none) clears the stored routing group."""
    await _setup(hass, mock_config_entry)
    group_id = _entity_id(hass, mock_config_entry, GROUP_UNIQUE_ID)
    option = hass.states.get(group_id).attributes["options"][1]
    await _select(hass, group_id, option)

    await _select(hass, group_id, NONE_OPTION)

    assert mock_config_entry.options[CONF_ROUTING_GROUP] == ""
    assert hass.states.get(group_id).state == NONE_OPTION


async def test_select_rejects_unknown_option(
    hass: HomeAssistant,
    select_only: None,
    mock_config_entry: MockConfigEntry,
    mock_gateway,
) -> None:
    """An option the gateway does not offer is refused and not persisted."""
    from homeassistant.exceptions import HomeAssistantError

    await _setup(hass, mock_config_entry)
    chat_id = _entity_id(hass, mock_config_entry, CHAT_UNIQUE_ID)

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: chat_id, ATTR_OPTION: "not-a-model"},
            blocking=True,
        )

    assert CONF_CHAT_MODEL not in mock_config_entry.options