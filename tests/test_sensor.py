"""Tests for the Magpie sensor platform."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.magpie.const import CONF_ENABLE_USAGE, DEFAULT_URL, DOMAIN
from custom_components.magpie.coordinator import MagpieCoordinator, QuotaWindow
from custom_components.magpie.sensor import _window_unit

PROBES = Path(__file__).parent.parent / "docs" / "probes"


def load_probe(name: str) -> Any:
    """Return a probe payload captured from a live gateway."""
    return json.loads((PROBES / name).read_text())


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> MagpieCoordinator:
    """Add the entry to hass and set it up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


@pytest.fixture
def usage_entry(config_data: dict[str, Any], mock_gateway) -> MockConfigEntry:
    """An entry that also polls /v1/magpie/usage."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Magpie Gateway",
        data=config_data,
        options={CONF_ENABLE_USAGE: True},
        entry_id="01MAGPIETESTUSAGE00000000",
        version=1,
    )


def _quota_states(
    hass: HomeAssistant, entry_id: str
) -> list[tuple[str, str, float | None]]:
    """Collect (provider, window, remaining) for every quota sensor."""
    registry = er.async_get(hass)
    prefix = f"{entry_id}_sensor_quota_"
    values: list[tuple[str, str, float | None]] = []

    for registry_entry in registry.entities.values():
        if registry_entry.platform != DOMAIN or registry_entry.domain != "sensor":
            continue
        if not registry_entry.unique_id.startswith(prefix):
            continue
        state = hass.states.get(registry_entry.entity_id)
        assert state is not None
        remaining = None if state.state == "unknown" else round(float(state.state), 1)
        values.append(
            (state.attributes["provider"], state.attributes["window"], remaining)
        )

    return values


def _expected_quota_values() -> list[tuple[str, str, float | None]]:
    """The windows quotas.json says the gateway is reporting."""
    expected: list[tuple[str, str, float | None]] = []
    for item in load_probe("quotas.json")["data"]:
        if item.get("kind") == "balance":
            expected.append((item["provider"], "balance", None))
            continue
        windows = item.get("windows") or []
        if not windows and item.get("error"):
            # A failed provider is still surfaced, as an error window.
            expected.append((item["provider"], "error", None))
            continue
        for window in windows:
            remaining = window.get("remaining")
            expected.append(
                (
                    item["provider"],
                    window["name"],
                    None if remaining is None else round(float(remaining), 1),
                )
            )
    return expected


async def test_static_sensors(hass: HomeAssistant, setup_magpie: MockConfigEntry) -> None:
    """Latency, model counts and version come straight from the coordinator."""
    entry = setup_magpie
    models = load_probe("models_all.json")["data"]
    chat_models = [model for model in models if "kind" not in model]
    routing_groups = [
        model
        for model in chat_models
        if "routing group" in (model.get("magpie_label") or "").lower()
    ]

    registry = er.async_get(hass)

    latency = hass.states.get("sensor.magpie_gateway_latency")
    assert latency is not None
    assert float(latency.state) >= 0
    assert latency.attributes["unit_of_measurement"] == "ms"
    assert latency.attributes["device_class"] == "duration"
    assert (
        registry.async_get("sensor.magpie_gateway_latency").entity_category
        == "diagnostic"
    )

    count = hass.states.get("sensor.magpie_gateway_model_count")
    assert count is not None
    assert int(float(count.state)) == len(models)
    assert count.attributes["chat_models"] == len(chat_models)
    assert "device_class" not in count.attributes
    assert (
        registry.async_get("sensor.magpie_gateway_model_count").entity_category
        == "diagnostic"
    )

    groups = hass.states.get("sensor.magpie_gateway_routing_group_count")
    assert groups is not None
    assert int(float(groups.state)) == len(routing_groups)

    # Usage polling is off by default: tokens stay unknown, cost does not exist.
    tokens = hass.states.get("sensor.magpie_gateway_daily_tokens")
    assert tokens is not None
    assert tokens.state == "unknown"
    assert hass.states.get("sensor.magpie_gateway_estimated_cost") is None

    # Version is diagnostic and disabled by default: registered, not running.
    version_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_sensor_version"
    )
    assert version_id is not None
    version_entry = registry.async_get(version_id)
    assert version_entry is not None
    assert version_entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(version_id) is None


async def test_unique_ids_follow_the_contract(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Every entity carries entry_id + platform + key."""
    entry = setup_magpie
    registry = er.async_get(hass)

    for key in ("latency", "model_count", "routing_group_count"):
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_sensor_{key}"
        )
        assert entity_id is not None, key


async def test_usage_sensors(
    hass: HomeAssistant, usage_entry: MockConfigEntry
) -> None:
    """Daily tokens and cost are read from the usage payload, never invented."""
    await _setup(hass, usage_entry)
    usage = load_probe("usage.json")
    bucket = usage["series"][-1]

    tokens = hass.states.get("sensor.magpie_gateway_daily_tokens")
    assert tokens is not None
    assert float(tokens.state) == bucket["input"] + bucket["output"]
    assert tokens.attributes["input"] == bucket["input"]
    assert tokens.attributes["output"] == bucket["output"]
    assert tokens.attributes["date"] == bucket["time"]

    cost = hass.states.get("sensor.magpie_gateway_estimated_cost")
    assert cost is not None
    assert float(cost.state) == pytest.approx(usage["cost"])
    assert cost.attributes["unit_of_measurement"] == "$"
    assert cost.attributes["device_class"] == "monetary"
    assert cost.attributes["period"] == "7d"


async def test_no_cost_sensor_without_a_cost_field(
    hass: HomeAssistant, usage_entry: MockConfigEntry, mock_gateway
) -> None:
    """Without a cost field there is no cost sensor — no estimate is made."""
    usage = load_probe("usage.json")
    usage.pop("cost")

    mock_gateway.clear_requests()
    mock_gateway.get(f"{DEFAULT_URL}/api/hello", json=load_probe("hello.json"))
    mock_gateway.get(
        f"{DEFAULT_URL}/v1/models?kind=all", json=load_probe("models_all.json")
    )
    mock_gateway.get(
        f"{DEFAULT_URL}/v1/magpie/quotas", json=load_probe("quotas.json")
    )
    mock_gateway.get(f"{DEFAULT_URL}/v1/magpie/usage?period=7d", json=usage)

    await _setup(hass, usage_entry)

    assert hass.states.get("sensor.magpie_gateway_daily_tokens") is not None
    assert hass.states.get("sensor.magpie_gateway_estimated_cost") is None


async def test_quota_sensors_match_the_payload(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """One sensor per quota window, with the gateway's own numbers."""
    entry = setup_magpie
    actual = _quota_states(hass, entry.entry_id)
    expected = _expected_quota_values()

    def sort_key(value: tuple[str, str, float | None]) -> tuple[str, str, float]:
        return (value[0], value[1], -1.0 if value[2] is None else value[2])

    assert sorted(actual, key=sort_key) == sorted(expected, key=sort_key)

    grok = hass.states.get("sensor.magpie_gateway_grok_7_days_account11")
    assert grok is not None
    assert grok.state == "100"
    assert grok.attributes["unit_of_measurement"] == "%"
    assert grok.attributes["provider"] == "grok"
    assert grok.attributes["remaining"] == 100
    assert grok.attributes["limit"] == 100
    assert grok.attributes["resets_at"].startswith("2026-12-15T10:50:20")

    registry = er.async_get(hass)
    grok_unique_id = registry.async_get("sensor.magpie_gateway_grok_7_days_account11").unique_id
    assert grok_unique_id.startswith(f"{entry.entry_id}_sensor_quota_grok_")
    assert grok_unique_id.endswith("_7_days")
    # The account is named in the entity, but only as a digest in the unique_id.
    assert grok.attributes["friendly_name"] == "Magpie Gateway Grok 7 days (account11)"
    assert "account11" not in grok_unique_id and "example" not in grok_unique_id


async def test_balance_window_is_unknown_with_its_error(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """A balance the gateway cannot report stays unknown and carries the reason."""
    balance = hass.states.get("sensor.magpie_gateway_opencode_zen_balance")
    assert balance is not None
    assert balance.state == "unknown"
    assert balance.attributes["remaining"] is None
    assert balance.attributes["limit"] is None
    assert "OpenCode" in balance.attributes["error"]
    assert balance.attributes.get("unit_of_measurement") is None


async def test_quota_sensors_follow_the_payload(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Windows that disappear are removed; new windows are added."""
    entry = setup_magpie
    coordinator: MagpieCoordinator = entry.runtime_data
    registry = er.async_get(hass)
    all_items = load_probe("quotas.json")["data"]

    assert len(_quota_states(hass, entry.entry_id)) == len(_expected_quota_values())

    grok_only = [item for item in all_items if item["provider"] == "grok"]
    coordinator.async_set_updated_data(replace(coordinator.data, quotas=grok_only))
    await hass.async_block_till_done()

    assert _quota_states(hass, entry.entry_id) == [("grok", "7 days", 100.0)]
    assert hass.states.get("sensor.magpie_gateway_codex_30_days_account5") is None

    extra = {
        "provider": "acme",
        "name": "Acme",
        "kind": "subscription",
        "windows": [
            {
                "name": "hourly",
                "used": 40,
                "remaining": 60,
                "resetsAt": "2026-12-09T18:00:00Z",
            }
        ],
    }
    coordinator.async_set_updated_data(
        replace(coordinator.data, quotas=[*grok_only, extra])
    )
    await hass.async_block_till_done()

    assert sorted(_quota_states(hass, entry.entry_id)) == [
        ("acme", "hourly", 60.0),
        ("grok", "7 days", 100.0),
    ]
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{entry.entry_id}_sensor_quota_acme_default_hourly"
        )
        == "sensor.magpie_gateway_acme_hourly"
    )


async def test_window_unit_uses_the_window_unit_when_not_a_percentage(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Percent-like windows report %, resource windows report their own unit."""
    coordinator: MagpieCoordinator = setup_magpie.runtime_data
    quotas = [
        {
            "provider": "acme",
            "name": "Acme",
            "kind": "subscription",
            "windows": [
                {"name": "Credits", "used": 5, "remaining": 95, "unit": "credits"},
                {
                    "name": "API calls",
                    "used": 10,
                    "remaining": 40,
                    "limit": 50,
                    "unit": "calls",
                },
            ],
        }
    ]
    coordinator.async_set_updated_data(replace(coordinator.data, quotas=quotas))
    await hass.async_block_till_done()

    credits = hass.states.get("sensor.magpie_gateway_acme_credits")
    assert credits is not None
    assert credits.state == "95"
    assert credits.attributes["unit_of_measurement"] == "%"
    assert credits.attributes["limit"] == 100

    calls = hass.states.get("sensor.magpie_gateway_acme_api_calls")
    assert calls is not None
    assert calls.state == "40"
    assert calls.attributes["unit_of_measurement"] == "calls"
    assert calls.attributes["limit"] == 50

    percentage = QuotaWindow(
        key="p:default:credits",
        provider="p",
        name="Credits",
        used=5,
        remaining=95,
        unit="credits",
    )
    resource = QuotaWindow(
        key="p:default:calls",
        provider="p",
        name="API calls",
        used=10,
        remaining=40,
        limit=50,
        unit="calls",
    )

    assert _window_unit(percentage) == "%"
    assert _window_unit(resource) == "calls"
    assert _window_unit(QuotaWindow(key="k", provider="p", name="balance")) is None
