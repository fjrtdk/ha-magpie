"""Regression tests for the 0.1.1 review findings."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from conftest import load_probe, usage_7d
from homeassistant.const import ATTR_ENTITY_ID, ATTR_OPTION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.magpie.client import (
    MagpieApiError,
    MagpieCannotConnect,
    MagpieClient,
    MagpieModel,
)
from custom_components.magpie.const import (
    CONF_ROUTING_GROUP,
    DEFAULT_KEY,
    DEFAULT_URL,
    DOMAIN,
    slug,
)
from custom_components.magpie.coordinator import MagpieCoordinator

TESTS = Path(__file__).parent
COMPONENT = TESTS.parent / "custom_components" / "magpie"


def _live_models() -> dict[str, Any]:
    """`/v1/models?kind=all` from a live Magpie 0.1.6012 (see tests/fixtures)."""
    return json.loads((TESTS / "fixtures" / "magpie_models_all_0.1.6012.json").read_text())


def _register_gateway(
    mock, *, quotas: Any = None, quotas_exc: Exception | None = None, status: int = 200
) -> None:
    """Register the gateway; `quotas` / `quotas_exc` control /v1/magpie/quotas."""
    mock.get(f"{DEFAULT_URL}/api/hello", json=load_probe("hello.json"))
    models = load_probe("models_all.json")
    for suffix in ("", "?kind=all", "?kind=chat"):
        mock.get(f"{DEFAULT_URL}/v1/models{suffix}", json=models)
    if quotas_exc is not None:
        mock.get(f"{DEFAULT_URL}/v1/magpie/quotas", exc=quotas_exc)
    elif status != 200:
        mock.get(f"{DEFAULT_URL}/v1/magpie/quotas", status=status, json={"error": {}})
    else:
        mock.get(
            f"{DEFAULT_URL}/v1/magpie/quotas",
            json=quotas if quotas is not None else load_probe("quotas.json"),
        )
    mock.get(f"{DEFAULT_URL}/v1/magpie/usage?period=7d", json=usage_7d())


def _entries(hass: HomeAssistant, entry: MockConfigEntry, domain: str, infix: str):
    registry = er.async_get(hass)
    return [
        reg
        for reg in registry.entities.values()
        if reg.config_entry_id == entry.entry_id
        and reg.domain == domain
        and infix in reg.unique_id
    ]


# --- Finding 3: routing groups -------------------------------------------------


def test_live_payload_has_41_routing_groups() -> None:
    """The real Magpie payload parses to its 41 routing groups."""
    models = [MagpieModel.from_payload(m) for m in _live_models()["data"]]
    groups = [m for m in models if m.is_routing_group]
    assert len(models) == 187
    assert len(groups) == 41
    # Only 4 are `group/…`; the other 37 are `auto/…` and only the label tells.
    assert sum(m.id.startswith("group/") for m in groups) == 4
    assert "group/step-5-group" in {m.id for m in groups}
    assert all(m.is_chat for m in groups)
    # Image / embedding / video / speech / transcription entries are never groups.
    assert not any(m.is_routing_group for m in models if m.kind)
    assert sum(m.is_chat for m in models) == 139


async def test_client_parses_live_payload(hass: HomeAssistant, aioclient_mock) -> None:
    """The client turns the real wire payload into 41 routing groups."""
    aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=all", json=_live_models())
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    models = await client.async_get_models("all")
    assert sum(m.is_routing_group for m in models) == 41


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"id": "auto/a", "magpie_label": "A · routing group"}, True),
        ({"id": "auto/a", "magpie_label": "A · Routing Group"}, True),
        ({"id": "auto/a", "magpie_label": "A · ROUTING-GROUP"}, True),
        ({"id": "auto/a", "magpie_label": "A · routing_group"}, True),
        ({"id": "auto/a", "magpie_label": "A\u00a0·\u00a0routing   group"}, True),
        ({"id": "auto/a", "magpieLabel": "A · routing group"}, True),
        ({"id": "auto/a", "magpie": {"label": "A · routing group"}}, True),
        ({"id": "auto/a", "label": "A · routing group"}, True),
        ({"id": "group/a"}, True),
        ({"id": "Group/A", "magpie_label": None}, True),
        ({"id": "auto/a", "routing_group": True}, True),
        ({"id": "auto/a", "is_routing_group": "true"}, True),
        ({"id": "auto/a", "kind": "routing_group"}, True),
        ({"id": "auto/a", "type": "routing-group"}, True),
        # `kind: "chat"` spelled out is still a chat model, and a group.
        ({"id": "auto/a", "kind": "chat", "magpie_label": "A · routing group"}, True),
        # Not groups.
        ({"id": "auto/a", "magpie_label": "A · WorkBuddy AI"}, False),
        ({"id": "auto/a", "magpie_label": "Groupware · Acme"}, False),
        ({"id": "auto/a", "magpie_label": "A · routing groupware"}, False),
        ({"id": "auto/a"}, False),
        ({"id": "auto/a", "routing_group": False}, False),
        ({"id": "x/img", "kind": "image", "magpie_label": "A · routing group"}, False),
        ({"id": "group/emb", "kind": "embedding"}, False),
    ],
)
def test_routing_group_detection_is_robust(payload: dict, expected: bool) -> None:
    """Field variants, casing, nesting and a missing label are all handled."""
    assert MagpieModel.from_payload(payload).is_routing_group is expected


def test_chat_detection_accepts_spelled_out_kind() -> None:
    """`kind: "chat"` is chat; other kinds are not."""
    assert MagpieModel.from_payload({"id": "a", "kind": "chat"}).is_chat
    assert MagpieModel.from_payload({"id": "a", "kind": ""}).is_chat
    assert not MagpieModel.from_payload({"id": "a", "kind": "image"}).is_chat


def test_model_payload_tolerates_odd_fields() -> None:
    """A null or non-dict `modalities` does not break parsing."""
    model = MagpieModel.from_payload({"id": "a", "modalities": None})
    assert model.input_modalities == []
    model = MagpieModel.from_payload({"id": "a", "modalities": ["text"]})
    assert model.output_modalities == []


@pytest.mark.parametrize(
    "body",
    [
        [{"id": "group/a"}, {"id": "auto/b", "magpie_label": "B · routing group"}],
        {"models": [{"id": "group/a"}, {"id": "auto/b", "magpie_label": "B · routing group"}]},
        {"data": [{"id": "group/a"}, {"id": "auto/b", "magpie_label": "B · routing group"}]},
    ],
)
async def test_client_accepts_model_list_envelopes(
    hass: HomeAssistant, aioclient_mock, body: Any
) -> None:
    """A bare list or a `models` envelope reads like the `data` envelope."""
    aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=all", json=body)
    models = await MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY).async_get_models("all")
    assert [m.id for m in models if m.is_routing_group] == ["group/a", "auto/b"]


async def test_client_parses_json_without_json_content_type(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """A proxy that serves JSON as text/plain must not read as zero models."""
    aioclient_mock.get(
        f"{DEFAULT_URL}/v1/models?kind=all",
        text=json.dumps(_live_models()),
        headers={"Content-Type": "text/plain"},
    )
    models = await MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY).async_get_models("all")
    assert sum(m.is_routing_group for m in models) == 41


@pytest.mark.parametrize("body", ["<html>proxy error</html>", {"unexpected": True}])
async def test_client_unrecognised_models_body_is_an_error(
    hass: HomeAssistant, aioclient_mock, body: Any
) -> None:
    """A body without a model list raises instead of silently meaning "0 models"."""
    if isinstance(body, str):
        aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=all", text=body)
    else:
        aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=all", json=body)
    with pytest.raises(MagpieApiError):
        await MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY).async_get_models("all")


async def test_empty_model_list_is_valid(hass: HomeAssistant, aioclient_mock) -> None:
    """An empty `data` list is a real answer (for example kind=rerank)."""
    aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=rerank", json={"data": []})
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    assert await client.async_get_models("rerank") == []


async def test_coordinator_exposes_41_routing_groups(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """The coordinator surfaces the groups of the real payload."""
    _register_gateway(aioclient_mock)
    aioclient_mock.get(f"{DEFAULT_URL}/v1/models?kind=all", json=_live_models())
    mock_config_entry.add_to_hass(hass)
    coordinator = MagpieCoordinator(
        hass, mock_config_entry, MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    )
    await coordinator.async_refresh()
    assert len(coordinator.routing_group_ids) == 41


# --- Finding 6: log level ------------------------------------------------------


async def test_connection_failure_is_not_logged_as_error(
    hass: HomeAssistant, aioclient_mock, mock_config_entry, caplog
) -> None:
    """An unreachable gateway is logged below ERROR by the client and coordinator."""
    aioclient_mock.get(f"{DEFAULT_URL}/api/hello", exc=aiohttp.ClientConnectionError("down"))
    mock_config_entry.add_to_hass(hass)
    client = MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)

    with caplog.at_level(logging.DEBUG, logger="custom_components.magpie"):
        with pytest.raises(MagpieCannotConnect):
            await client.async_hello()
        coordinator = MagpieCoordinator(hass, mock_config_entry, client)
        await coordinator.async_refresh()

    # HA's DataUpdateCoordinator logs one ERROR per outage itself (it reuses the
    # integration's logger); only records emitted by this integration count.
    records = [
        r
        for r in caplog.records
        if r.name.startswith("custom_components.magpie")
        and "custom_components" in r.pathname
    ]
    assert records, "the failure should still be visible at debug level"
    assert not [r for r in records if r.levelno >= logging.ERROR]
    assert coordinator.last_update_success is False


# --- Finding 1: quotas survive a failed fetch ------------------------------------


async def test_failed_quota_fetch_keeps_entities_and_last_quotas(
    hass: HomeAssistant, aioclient_mock, setup_magpie: MockConfigEntry
) -> None:
    """A failed quota fetch keeps the last quotas and every quota entity."""
    entry = setup_magpie
    coordinator: MagpieCoordinator = entry.runtime_data
    sensors = _entries(hass, entry, "sensor", "_sensor_quota_")
    limits = _entries(hass, entry, "binary_sensor", "_binary_sensor_rate_limit_")
    assert sensors and limits
    quotas_before = coordinator.data.quotas
    assert coordinator.data.quotas_fresh is True

    aioclient_mock.clear_requests()
    _register_gateway(aioclient_mock, quotas_exc=aiohttp.ClientConnectionError("blip"))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert coordinator.last_update_success is True
    assert coordinator.data.quotas == quotas_before
    assert coordinator.data.quotas_fresh is False
    assert _entries(hass, entry, "sensor", "_sensor_quota_") == sensors
    assert _entries(hass, entry, "binary_sensor", "_binary_sensor_rate_limit_") == limits
    for reg in sensors:
        assert hass.states.get(reg.entity_id) is not None


async def test_http_error_on_quotas_also_keeps_entities(
    hass: HomeAssistant, aioclient_mock, setup_magpie: MockConfigEntry
) -> None:
    """A 500 from the quota endpoint is handled like a connection failure."""
    entry = setup_magpie
    sensors = _entries(hass, entry, "sensor", "_sensor_quota_")
    aioclient_mock.clear_requests()
    _register_gateway(aioclient_mock, status=500)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _entries(hass, entry, "sensor", "_sensor_quota_") == sensors


async def test_successful_fetch_removes_stale_quota_entities(
    hass: HomeAssistant, aioclient_mock, setup_magpie: MockConfigEntry
) -> None:
    """Stale entities are still removed once a fetch succeeds without them."""
    entry = setup_magpie
    assert _entries(hass, entry, "sensor", "_sensor_quota_")
    aioclient_mock.clear_requests()
    _register_gateway(aioclient_mock, quotas={"data": []})
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert entry.runtime_data.data.quotas_fresh is True
    assert _entries(hass, entry, "sensor", "_sensor_quota_") == []
    assert _entries(hass, entry, "binary_sensor", "_binary_sensor_rate_limit_") == []


async def test_failed_quota_fetch_at_startup_removes_nothing(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Entities registered earlier survive a restart where quotas fail first."""
    _register_gateway(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    before = _entries(hass, mock_config_entry, "sensor", "_sensor_quota_")
    assert before

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    aioclient_mock.clear_requests()
    _register_gateway(aioclient_mock, quotas_exc=aiohttp.ClientConnectionError("blip"))
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert _entries(hass, mock_config_entry, "sensor", "_sensor_quota_") == before


# --- Finding 4: names with the account, ids without raw emails -----------------


async def test_quota_sensor_names_include_account(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """Quota sensors carry their account, so error windows are told apart."""
    entry = setup_magpie
    names = []
    for reg in _entries(hass, entry, "sensor", "_sensor_quota_"):
        state = hass.states.get(reg.entity_id)
        names.append(state.attributes["friendly_name"])
    # No more "Codex error _2" … "_6": every name is unique and has an account.
    assert len(names) == len(set(names))
    codex_errors = [n for n in names if n.startswith("Magpie Gateway Codex error")]
    assert len(codex_errors) >= 2
    assert all("(account" in n for n in codex_errors), codex_errors
    # The domain part of an email is not shown.
    assert not any("example.invalid" in n or "@" in n for n in names)


async def test_new_quota_unique_ids_hold_no_raw_email(
    hass: HomeAssistant, setup_magpie: MockConfigEntry
) -> None:
    """New unique_ids carry a digest, never the account's address."""
    ids = [
        reg.unique_id
        for reg in _entries(hass, setup_magpie, "sensor", "_sensor_quota_")
    ]
    assert ids
    assert not [i for i in ids if "example" in i or "account" in i or "@" in i]
    # Every window that names an account is keyed by its digest.
    assert sum("acct_" in i for i in ids) >= 15
    assert len(ids) == len(set(ids))


async def test_legacy_quota_unique_ids_are_migrated(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Entities registered by 0.1.0 keep their entity_id under the new unique_id."""
    _register_gateway(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    coordinator = MagpieCoordinator(
        hass, mock_config_entry, MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    )
    await coordinator.async_refresh()
    windows = coordinator.quota_windows()

    # What 0.1.0 generated for the Codex "30 days" window of account5.
    legacy_prefix = f"{mock_config_entry.entry_id}_sensor_quota_"
    codex = next(
        w for w in windows if w.provider == "codex" and w.account == "account5@example.invalid"
    )
    assert slug(codex.legacy_key) == "codex_account5_example_invalid_30_days"

    registry = er.async_get(hass)
    legacy_ids = {}
    for window in windows:
        entity = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{legacy_prefix}{slug(window.legacy_key)}",
            config_entry=mock_config_entry,
            suggested_object_id=f"legacy_{slug(window.legacy_key)}",
        )
        legacy_ids[window.key] = entity.entity_id

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    for window in windows:
        new_uid = f"{legacy_prefix}{slug(window.key)}"
        old_uid = f"{legacy_prefix}{slug(window.legacy_key)}"
        if old_uid != new_uid:  # windows without an account keep their id
            assert registry.async_get_entity_id("sensor", DOMAIN, old_uid) is None
        assert registry.async_get_entity_id("sensor", DOMAIN, new_uid) == legacy_ids[window.key]
    assert len(_entries(hass, mock_config_entry, "sensor", "_sensor_quota_")) == len(windows)


async def test_every_window_has_distinct_new_and_legacy_keys(
    hass: HomeAssistant, aioclient_mock, mock_config_entry
) -> None:
    """Keys are unique both ways, so the migration is a clean one-to-one map."""
    _register_gateway(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    coordinator = MagpieCoordinator(
        hass, mock_config_entry, MagpieClient(hass, DEFAULT_URL, DEFAULT_KEY)
    )
    await coordinator.async_refresh()
    windows = coordinator.quota_windows()
    assert len({slug(w.key) for w in windows}) == len(windows)
    assert len({slug(w.legacy_key) for w in windows}) == len(windows)
    assert not [w for w in windows if "@" in w.key or "example" in w.key]


# --- Finding 2: selecting does not reload the entry ----------------------------


async def test_select_option_does_not_reload_entry(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, setup_magpie: MockConfigEntry
) -> None:
    """Choosing a routing group saves the option without reloading the entry."""
    entry = setup_magpie
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    group_id = registry.async_get_entity_id(
        "select", DOMAIN, f"{entry.entry_id}_select_routing_group"
    )
    option = hass.states.get(group_id).attributes["options"][1]

    with patch.object(
        hass.config_entries, "async_reload", AsyncMock(return_value=True)
    ) as reload_mock:
        await hass.services.async_call(
            "select",
            "select_option",
            {ATTR_ENTITY_ID: group_id, ATTR_OPTION: option},
            blocking=True,
        )
        await hass.async_block_till_done()

    reload_mock.assert_not_awaited()
    assert entry.options[CONF_ROUTING_GROUP] == option
    assert entry.runtime_data is coordinator
    assert hass.states.get(group_id).state == option


# --- Finding 8 (translations) --------------------------------------------------


def test_translations_match_strings() -> None:
    """translations/en.json is the same document as strings.json."""
    strings = json.loads((COMPONENT / "strings.json").read_text())
    english = json.loads((COMPONENT / "translations" / "en.json").read_text())
    assert strings == english


def test_reconfigure_strings_exist() -> None:
    """The reconfigure step and its abort reason are translated."""
    config = json.loads((COMPONENT / "strings.json").read_text())["config"]
    step = config["step"]["reconfigure"]
    assert {"title", "description", "data", "data_description"} <= set(step)
    assert set(step["data"]) == {"url", "api_key"}
    assert "reconfigure_successful" in config["abort"]
    assert {"cannot_connect", "invalid_auth"} <= set(config["error"])


def test_manifest_version_and_repo_links() -> None:
    """0.1.3 in the manifest, and the README points at fjrtdk/ha-magpie."""
    manifest = json.loads((COMPONENT / "manifest.json").read_text())
    assert manifest["version"] == "0.1.3"
    readme = (TESTS.parent / "README.md").read_text()
    assert "github.com/fjrtdk/ha-magpie" in readme
    assert "github.com/fjrt/ha-magpie" not in readme
