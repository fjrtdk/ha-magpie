"""Tests for the Magpie reload button."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.components.button import DATA_COMPONENT as BUTTON_DATA
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry


async def test_button_reloads_entry(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Pressing the button reloads the config entry."""
    entity_ids = hass.states.async_entity_ids("button")
    assert len(entity_ids) == 1
    entity_id = entity_ids[0]

    entity = hass.data[BUTTON_DATA].get_entity(entity_id)
    assert entity is not None
    assert entity.unique_id == f"{setup_magpie.entry_id}_button_reload"
    assert entity.translation_key == "reload"

    reload_mock = AsyncMock(return_value=True)
    with patch.object(type(hass.config_entries), "async_reload", new=reload_mock):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    reload_mock.assert_awaited_once_with(setup_magpie.entry_id)
