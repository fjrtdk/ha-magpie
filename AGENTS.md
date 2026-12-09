# AGENTS.md — ha-magpie

Home Assistant custom integration that points HA at a **Magpie** gateway
(`http://127.0.0.1:3425` by default). Feature parity target: FaserF/ha-omniroute,
but every API call is Magpie's, not OmniRoute's.

## Ground truth, in order
1. `docs/contract.md` — shared symbols, coordinator data shape, const keys, entity rules,
   file ownership. **Read this before writing code.**
2. `docs/magpie-api.md` — probed request/response shapes. Only endpoints marked VERIFIED
   may be called without a comment. Never invent endpoints or fields.
3. This file.

## Hard rules
- **One owner per file.** Never edit a file you do not own; return a
  `contract_change_request` instead. Shared files (`const.py`, `client.py`,
  `coordinator.py`, `__init__.py`, `manifest.json`) belong to the contract owner.
- **Async only.** `aiohttp` via `async_get_clientsession(hass)`. No `requests`, no
  `time.sleep`, no blocking file/network I/O in the event loop. Blocking calls (hassfest,
  image work) go through `hass.async_add_executor_job`.
- **No new runtime dependencies.** HA core ships aiohttp, voluptuous, jinja2, Pillow.
  `manifest.json` has `"requirements": []` and must stay that way.
- Never write to `~/.config/magpie/settings.json`. Never restart or modify a real HA
  instance. Probes are GET-only unless a doc says otherwise.
- No secrets in code, tests, docs or logs. The default key `home-assistant` is a
  public placeholder, not a secret.

## Python environment
- Interpreter: `/usr/local/bin/python3.13` (system 3.9 is too old for HA).
- Virtualenv: `.venv` at the repo root, created by Phase 1. Always call
  `.venv/bin/python` / `.venv/bin/pytest`, never bare `python3`.
- `pytest-homeassistant-custom-component` is installed in `.venv`.
- Run one test file: `.venv/bin/pytest tests/test_<platform>.py -q`
- Run the suite: `.venv/bin/pytest tests -q`

## Integration conventions
- Domain `magpie`; package `custom_components/magpie/`.
- Config entry holds URL, optional api_key, per-platform model, prompts, sampling params,
  scan interval. Options flow updates the same entry (`async_create_entry` in options =
  update).
- All entities hang off one device: "Magpie Gateway" (`device_info` built in
  `entity.py` helper, identifiers `{(DOMAIN, entry.entry_id)}`).
- Every entity: `_attr_has_entity_name = True`, stable `unique_id`
  `f"{entry.entry_id}_{platform}_{key}"`, availability from `coordinator.last_update_success`,
  `entity_category=EntityCategory.DIAGNOSTIC` for latency/model-count style data.
- Config-entry `data` is immutable after setup; options live in `entry.options` and are
  merged over data by `config_entry_value()` in `const.py`. Reload on options change.
- Errors: raise `ConfigEntryAuthFailed` on 401/403, `ConfigEntryNotReady` on
  connection errors, `UpdateFailed` inside the coordinator.
- Logging: `_LOGGER = logging.getLogger(__name__)`. No `print`.

## Testing
- `pytest-homeassistant-custom-component`; `tests/conftest.py` provides the
  `enable_custom_integrations` fixture and an `aioclient_mock`-based gateway fixture.
- Every platform module ships with a test that proves setup + one behaviour.
- No live network in tests. Mock every HTTP call.

## Style
- Type hints on public functions, `from __future__ import annotations` at the top.
- 4-space indent, double quotes, ~100 col soft limit. Match HA core style.
- Keep files focused: one platform per module, no god-module.
