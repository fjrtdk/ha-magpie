"""Checks that the package metadata matches the published Home Assistant rules."""
from __future__ import annotations

import json
from pathlib import Path

from homeassistant.components.sensor import SensorDeviceClass

from custom_components.magpie.ai_task import MagpieAITaskEntity
from custom_components.magpie.sensor import SENSOR_DESCRIPTIONS

ROOT = Path(__file__).parent.parent
PACKAGE = ROOT / "custom_components" / "magpie"

# Ids from homeassistant/components/homeassistant/strings.json on core dev,
# 10 Dec 2026. The first entry is the primary category.
EXPECTED_CATEGORIES = [
    "ai_voice.ai_models",
    "ai_voice.voice_assistants",
    "ai_voice.speech",
]


def test_manifest_categories_are_documented_ai_voice_ids() -> None:
    """Marketplace browsing uses these ids. HACS fails on an unknown one."""
    manifest = json.loads((PACKAGE / "manifest.json").read_text())
    assert manifest["categories"] == EXPECTED_CATEGORIES
    assert manifest["quality_scale"] == "bronze"
    assert manifest["requirements"] == []


def test_static_icons_live_in_icons_json() -> None:
    """Translation-key icons are in icons.json. Device classes keep theirs."""
    icons = json.loads((PACKAGE / "icons.json").read_text())
    strings = json.loads((PACKAGE / "strings.json").read_text())
    by_key = {description.key: description for description in SENSOR_DESCRIPTIONS}

    assert by_key["latency"].icon is None
    assert by_key["latency"].device_class is SensorDeviceClass.DURATION
    assert by_key["cost"].icon is None
    assert by_key["cost"].device_class is SensorDeviceClass.MONETARY
    assert "_attr_icon" not in MagpieAITaskEntity.__dict__

    sensor_icons = icons["entity"]["sensor"]
    assert "latency" not in sensor_icons
    assert "cost" not in sensor_icons
    assert sensor_icons["model_count"]["default"] == "mdi:format-list-bulleted"
    assert sensor_icons["routing_group_count"]["default"] == "mdi:call-split"
    assert sensor_icons["daily_tokens"]["default"] == "mdi:counter"
    assert sensor_icons["version"]["default"] == "mdi:information-outline"
    assert icons["entity"]["ai_task"]["ai_task"]["default"] == "mdi:robot-happy"

    for platform, entries in icons["entity"].items():
        assert platform in strings["entity"]
        for key in entries:
            assert key in strings["entity"][platform]
