# Phase 1 Contract — Magpie Integration

This document is the **Gate** for Phase 1 completion. It contains:
1. File ownership table
2. Public API signatures (copy-pasteable)
3. Coordinator data shape with worked examples
4. Entity rules
5. Platform list and what each module must export
6. Config entry schema
7. HA core APIs used (with file:line references)
8. Test fixtures from conftest.py
9. Error mapping table
10. Builder rules

**STATUS:** All shared files (const.py, client.py, coordinator.py, entity.py, __init__.py, strings.json, manifest.json) are COMPLETE and TESTED.

---

## 1. File Ownership

| File | Owner | Note |
|---|---|---|
| custom_components/magpie/const.py | Contract (Phase 1) | CONF_* keys, PLATFORMS, helpers |
| custom_components/magpie/client.py | Contract (Phase 1) | MagpieClient + exceptions + MagpieModel |
| custom_components/magpie/coordinator.py | Contract (Phase 1) | MagpieCoordinator, MagpieData, QuotaWindow |
| custom_components/magpie/entity.py | Contract (Phase 1) | MagpieEntity base class, device_info, helpers |
| custom_components/magpie/__init__.py | Contract (Phase 1) | async_setup_entry, async_unload_entry |
| custom_components/magpie/manifest.json | Contract (Phase 1) | domain, name, version, requirements |
| custom_components/magpie/strings.json | Contract (Phase 1) | config/options sections + service stubs |
| custom_components/magpie/config_flow.py | Agent C (config_flow) | Builds on Contract |
| custom_components/magpie/conversation.py | Agent A (conversation) | Builds on Contract |
| custom_components/magpie/ai_task.py | Agent B (ai_task) | Builds on Contract |
| custom_components/magpie/sensor.py | Agent D (telemetry) | Builds on Contract |
| custom_components/magpie/binary_sensor.py | Agent D (telemetry) | Builds on Contract |
| custom_components/magpie/button.py | Agent F (services) | Builds on Contract |
| custom_components/magpie/select.py | Agent E (speech) | Builds on Contract |
| custom_components/magpie/tts.py | Agent E (speech) | Builds on Contract |
| custom_components/magpie/stt.py | Agent E (speech) | Builds on Contract |
| custom_components/magpie/image.py | Agent F (services) | Builds on Contract |
| custom_components/magpie/services.py | Agent F (services) | Builds on Contract |
| custom_components/magpie/diagnostics.py | Agent F (services) | Builds on Contract |
| tests/conftest.py | Contract (Phase 1) | Fixtures, mock_gateway |
| tests/test_client.py | Contract (Phase 1) | Client tests |
| tests/test_coordinator.py | Contract (Phase 1) | Coordinator tests |
| hacs.json | Contract (Phase 1) | HACS metadata |
| pyproject.toml | Contract (Phase 1) | pytest config |
| docs/contract.md | Contract (Phase 1) | This document |

---

## 2. Summary of Contract Files

### const.py - Constants & Helpers

Exports: DOMAIN, NAME, MANUFACTURER, DEFAULT_URL, DEFAULT_KEY, DEFAULT_SCAN_INTERVAL, MODELS_REFRESH_INTERVAL, all CONF_* keys, DEFAULT_PROMPT, PLATFORMS list, config_entry_value(), slug()

### client.py - HTTP & Models

Exports: MagpieError, MagpieCannotConnect, MagpieInvalidAuth, MagpieModelNotFound, MagpieApiError, MagpieModel (dataclass + properties), MagpieClient (40+ async methods)

**Key methods:**
- async_hello() — liveness
- async_get_models(), async_get_model(), async_get_model_ids() — model discovery
- async_chat_completion(), async_chat_completion_stream() — chat
- async_responses(), async_messages() — alternative endpoints
- async_generate_image(), async_generate_video() — content generation
- async_embeddings(), async_rerank() — search
- async_speech(), async_transcription() — audio
- async_quotas(), async_usage(), async_usage_requests() — telemetry
- async_route(), async_native(), async_ping() — diagnostics

### coordinator.py - Data & Synchronization

Exports: QuotaWindow (dataclass), MagpieData (dataclass), MagpieCoordinator (extends DataUpdateCoordinator)

**Key features:**
- _async_update_data() fetches hello+models+quotas+usage
- Models cached for 10min to reduce load
- quota_windows() generates stable-keyed QuotaWindow list
- chat_model_ids, routing_group_ids properties

### entity.py - Base Entity

Exports: MagpieEntity (extends CoordinatorEntity)

**Provides:**
- device_info property (single gateway device)
- available property (coordinator.last_update_success)
- unique_id() helper

### __init__.py - Setup & Teardown

Exports: MagpieConfigEntry type alias, async_setup_entry(), async_unload_entry(), _async_update_listener()

---

## 3. Quick Reference: Key Signatures

**Exact, auto-generated signatures for every shared symbol:** `docs/contract-signatures.md`.
Read that file — it is generated from the source, so it cannot drift. It supersedes any
signature sketch in this document.

Client exceptions (all inherit from HomeAssistantError):
- MagpieCannotConnect
- MagpieInvalidAuth (401/403)
- MagpieModelNotFound (404 not_found_error)
- MagpieApiError(message, status, code)

MagpieModel properties:
- is_chat: bool
- supports_vision: bool
- supports_tools: bool

MagpieCoordinator properties:
- chat_model_ids: list[str]
- routing_group_ids: list[str]
- quota_windows() → list[QuotaWindow]

---

## 4. Config Entry Schema

**data (immutable):**
`url`, `api_key` (optional)

**options (editable):**
`chat_model`, `routing_group`, `prompt`, `temperature`, `top_p`, `max_tokens`, `vision_model`, `image_model`, `embedding_model`, `tts_model`, `tts_voice`, `stt_model`, `scan_interval`, `enable_usage`, `llm_hass_api`

Use config_entry_value(entry, key, default) to read all config.

---

## 5. Platforms & Entities

| Platform | Module | Key Entities |
|---|---|---|
| AI_TASK | ai_task.py | GenerateDataTask, GenerateImageTask |
| BINARY_SENSOR | binary_sensor.py | Reachable (gateway up/down) |
| BUTTON | button.py | Refresh Models |
| CONVERSATION | conversation.py | Chat entity |
| IMAGE | image.py | Latest generated image |
| SELECT | select.py | Model, voice, language selection |
| SENSOR | sensor.py | Latency, usage, quota (dynamic) |
| STT | stt.py | Speech-to-text provider |
| TTS | tts.py | Text-to-speech provider |

Each module exports: async_setup_entry(hass, entry, async_add_entities)

---

## 6. Entity Rules

- _attr_has_entity_name = True
- unique_id stable (entry_id + parts)
- device_info from MagpieEntity.device_info (single gateway)
- available from coordinator.last_update_success
- Quota sensors dynamic (created/removed per quota_windows list)

---

## 7. Test Fixtures

conftest.py provides:
- enable_custom_integrations: pytest plugin
- mock_gateway: mocks all GET endpoints with real probed responses
- mock_config_entry: minimal ConfigEntry
- setup_magpie: full integration setup for end-to-end tests

---

## 8. Error Mapping

| Error | Raise | Context |
|---|---|---|
| 401/403 | ConfigEntryAuthFailed | Setup |
| Connection failed | ConfigEntryNotReady (setup), UpdateFailed (coordinator) | Gateway unreachable |
| 404 unknown model | User input validation error | Config flow |
| Empty list (kind=rerank) | SUCCESS | No models of that kind |
| route: null | SUCCESS | No route info (normal) |

---

## 9. Builder Rules

**DO NOT EDIT:**
- const.py, client.py, coordinator.py, entity.py, __init__.py, manifest.json, strings.json
- docs/magpie-api.md, docs/contract.md

**REQUEST CHANGES VIA:** contract_change_request with the new CONF_* key / method / field description

**RUN TESTS:**
`.venv/bin/pytest tests/test_client.py tests/test_coordinator.py -q`

---

## 10. HA Core APIs

Commonly used:
- homeassistant.components.conversation: ConversationEntity, ConversationInput, ConversationResult, async_get_chat_log
- homeassistant.helpers.llm: LLMContext, Tool, ToolInput, async_get_api, LLM_API_ASSIST
- voluptuous_openapi.convert: voluptuous → JSON Schema
- homeassistant.components.ai_task: AITaskEntity, GenerateDataTask, GenerateImageTask
- homeassistant.components.tts/stt: TextToSpeechEntity, SpeechToTextEntity
- homeassistant.components.image: ImageEntity

---

## 11. Amendments after the independent review (Phase 4)

These changed after the platforms were built; they are the contract now.

- `client.async_route(session: str)` — the session is **required** and URL-encoded. A request
  without `?session=` answers 400 ("name the session"); an unknown session answers
  `{"route": null}`, which is a success, not an error.
- `client.async_generate_content()` — the model id is URL-encoded, because `provider/model`
  ids contain a slash.
- `entity.py` also exports
  `async_remove_orphaned_entities(hass, entry, prefix, valid_keys)`. The dynamic quota sensors
  and provider rate-limit sensors call it on every coordinator update, so a window that vanished
  while Home Assistant was off no longer leaves a dead registry entry behind.
- **Model precedence:** when both `routing_group` and `chat_model` are set, the routing group
  wins — in `conversation.py`, `ai_task.py` and `services.py`.
- **Image model fallback:** `image_model` falls back to the first `kind=image` model in the
  catalog; when the gateway lists none, the task raises `HomeAssistantError` instead of sending
  a request without a model.
- **`llm_hass_api: none`** maps to `llm_api_id=None` (no Home Assistant tools) rather than an
  API id, which `llm.async_get_api` would reject.
- **Error mapping:** `MagpieInvalidAuth` (401/403) from any poll raises `ConfigEntryAuthFailed`
  so the reauth flow starts; `MagpieApiError` raises `UpdateFailed` in the coordinator and
  `ConfigEntryNotReady` at setup.
- **Static sensors** are re-evaluated on every coordinator update, so the cost sensor appears as
  soon as the gateway reports a cost instead of only at setup.

---

## Status

✅ **Phase 1 COMPLETE**

All Contract files pass:
1. Compile check
2. Import check
3. Unit tests (test_client.py, test_coordinator.py)
4. voluptuous_openapi.convert test

Ready for parallel platform development.
