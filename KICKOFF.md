# ha-magpie — kickoff prompt

**How to use:** open a fresh OpenCode (Rune) session, `cd /Users/fjrt/ha-magpie`, and either
paste this file's contents as the first message or say: "Read KICKOFF.md and run it."
It is written for an orchestrator session that dispatches subagents — not for a single
agent doing everything inline.

---

## Role

You are the orchestrator for building `ha-magpie`: a Home Assistant custom integration
that connects Home Assistant to a Magpie gateway, with the feature set of HA-Omniroute
(https://github.com/FaserF/ha-omniroute) pointed at Magpie instead of OmniRoute.
You do not write integration code yourself. You plan, dispatch, verify, and report.

## Environment

- OpenCode (Rune), repo at `/Users/fjrt/ha-magpie` (empty; `git init` first).
- Subagents come from Code Mode: `agent(prompt, {schema, agent, model, label})` for
  one-shot children, `agent.start()` + `worker.ask()` for multi-turn fix loops. Use the
  native `subagent` tool only for a single long child you want visible in the UI. Rune's
  own tools are browser/file/diff UI — not for spawning work.
- Children start with NO context. Everything they need must be on disk in the repo or in
  their prompt. They do read the project's AGENTS.md themselves.
- Concurrency: `Promise.all` / `Promise.allSettled` inside one `execute` script. Keep each
  phase in one script instead of bouncing results back between turns.
- `execute` has a 2-minute default timeout; use `background: true` (or a longer
  `timeout`) for phases that will exceed it.

## Magpie facts

Children must not re-derive these; verify them once in Phase 0.

- Gateway `http://127.0.0.1:3425`. The port is `port` in
  `~/.config/magpie/settings.json` — **read only, never write**.
  `GET /api/hello` returns `{"name":"magpie","version":"…"}` — use it to detect and validate.
- Endpoints:
  - chat/responses/messages: `/v1/chat/completions`, `/v1/responses`, `/v1/messages`
    (+ `/v1/messages/count_tokens`), `/v1beta/models/{model}:generateContent`
  - catalog: `/v1/models` (`?kind=chat,image,video,embedding,rerank,speech,transcription`
    or `?kind=all`; `?format=text`), `/v1/models/{id}`
  - media: `/v1/images/generations`, `/v1/videos`, `/v1/embeddings`, `/v1/rerank`,
    `/v1/audio/speech`, `/v1/audio/transcriptions`
  - telemetry: `/v1/magpie/quotas`, `/v1/magpie/usage`, `/v1/magpie/usage/requests`,
    `/v1/magpie/route?session=<id>`
  - passthrough: `/v1/magpie/native/<provider>/<path>`
- Auth: on the gateway's own machine any key works — send
  `Authorization: Bearer <MAGPIE_KEY>` so Usage counts calls as
  `home-assistant`. From another host (Magpie → Settings → Network and sharing → Share on
  local network) the key must be one of the user's real gateway keys, so the config flow
  takes an **optional** key and explains when it is required.
- Model ids are `provider/model`, or a routing group name sent as-is.
- **No OmniRoute equivalents:** no cascades (routing groups are the failover mechanism),
  no RTK/Caveman token-compression headers, no cache-flush endpoint. Do not port or fake
  them — document them under "Differences from HA-Omniroute".

## Feature spec

Deliverable: `custom_components/magpie/` (domain `magpie`), installable as a HACS /
Home Assistant Marketplace custom repository (`hacs.json`, `manifest.json`).

**P0 — must**

1. `conversation.magpie_*` — Assist conversation agent using HA's LLM tool/intent
   registry, streaming, configurable system prompt (Jinja2), temperature, top_p, max
   tokens; model chosen from `/v1/models`.
2. `ai_task.magpie_*` — implements `GENERATE_DATA`, `GENERATE_IMAGE`,
   `SUPPORT_ATTACHMENTS`.
3. Config flow + options flow: URL, optional key, per-platform model, prompts, sampling
   params; validate against `/api/hello` and `/v1/models`; clear error strings.
4. `DataUpdateCoordinator` polling `/v1/magpie/quotas` and `/v1/magpie/usage`
   (configurable interval, default 60 s) driving all telemetry entities.
5. Telemetry: sensors for per-plan quota remaining / limit / reset time, daily tokens,
   estimated cost (**only** if the gateway reports it), gateway latency in ms from an
   `/api/hello` round trip, model count, routing-group count; `binary_sensor` for gateway
   reachable plus per-provider rate-limit/429 state where derivable.

**P1 — should**

6. `tts.magpie` (`kind=speech` via `/v1/audio/speech`) and `stt.magpie`
   (`kind=transcription` via `/v1/audio/transcriptions`), with selects for model/voice.
7. `select` entities to switch the active chat model and the active routing group from a
   dashboard, without editing the config entry.
8. Services: `magpie.suggest_automations` (scan entities/domains/areas → ready-to-paste
   YAML, optional persistent notification, sensor attributes),
   `magpie.analyze_camera` (camera snapshot → vision model), `magpie.generate_image`,
   `magpie.generate_embedding`. Full `services.yaml` with selectors.
9. `image.magpie_latest_generated`, `diagnostics.py` with key/URL redaction,
   `quality_scale.yaml`.

**P2 — nice**

10. A "reload" button that reloads the config entry — label it honestly, it is not a
    cache flush.

## Constraints

- Async only: aiohttp through `async_get_clientsession`. No blocking I/O. No runtime
  dependencies beyond what HA core already ships.
- Mirror ha-omniroute's layout and HA patterns (`const.py`, `client.py`,
  `coordinator.py`, one file per platform) but write Magpie-specific client code — no
  OmniRoute endpoints.
- Every entity: `unique_id`, `has_entity_name`, `device_info` grouped under one
  "Magpie Gateway" device, availability from the coordinator, `entity_category` on
  diagnostics.
- Tests with `pytest-homeassistant-custom-component`; `hassfest` clean.
- README: install, configuration, entity + service reference, and
  "Differences from HA-Omniroute".

## Ground-truth files (create before any builder runs)

- `docs/magpie-api.md` — observed request/response shapes for every endpoint used
  (Phase 0). Mark each endpoint **VERIFIED** (with the probe command) or **UNVERIFIED**.
- `docs/contract.md` — the shared-code contract (Phase 1): exact signatures in
  `client.py` and `coordinator.py`, the coordinator data shape, `const.py` keys, entity
  naming / `unique_id` / `device_info` rules, platform list, and the file-ownership table.

## Phases (each phase is one `execute` script; gates are hard stops)

### Phase 0 — Probe (1 agent)

curl the live gateway for `/api/hello`, `/v1/models?kind=all`, `/v1/magpie/quotas`,
`/v1/magpie/usage`; also list ha-omniroute's `custom_components/omniroute/` layout.
Write `docs/magpie-api.md`. Return `{verified:[], unverified:[], omniroute_files:[]}`.

**Gate:** `docs/magpie-api.md` exists and names every endpoint the integration will call.

### Phase 1 — Contract (1 agent, strongest model)

Create the repo skeleton and the shared files ONLY: `manifest.json`, `hacs.json`,
`const.py`, `client.py`, `coordinator.py`, `__init__.py`, `docs/contract.md`. The client
covers every endpoint in `docs/magpie-api.md`. Sanity check: package imports and
`python -m compileall` is clean.

**Gate:** `contract.md` lists every shared symbol with its signature; imports pass.

### Phase 2 — Build (fan out, ≤6 concurrent, one file-owner each)

Each child reads `docs/contract.md` + `docs/magpie-api.md`, writes ONLY its own files,
runs only its own test file, and returns
`{files_written:[], tests_run:{cmd,exit_code}, contract_change_requests:[],
unverified_assumptions:[]}`.

| Owner | Files |
| --- | --- |
| A conversation | `conversation.py` + test — Assist agent, tool/intent calling, streaming, Jinja2 prompt, sampling |
| B ai_task | `ai_task.py` + test — GENERATE_DATA / GENERATE_IMAGE / SUPPORT_ATTACHMENTS |
| C config_flow | `config_flow.py` (config + options) + test |
| D telemetry | `sensor.py`, `binary_sensor.py` + tests |
| E speech | `tts.py`, `stt.py`, `select.py` + tests |
| F services | `services.py`, `services.yaml`, `image.py`, `diagnostics.py`, `quality_scale.yaml` + tests |

**Gate:** every child returned; every `contract_change_request` is applied by you (or
re-asked of the Phase 1 agent) before Phase 3.

### Phase 3 — Integrate and make tests pass (one `agent.start()` worker, multi-turn)

Install `pytest-homeassistant-custom-component`, run the full suite and `hassfest` in the
script, and feed failures back to the SAME worker with `worker.ask()` until green or 3
rounds. Report the final command, exit code and tail of output.

**Gate:** full pytest exit 0 and hassfest clean. If it cannot reach green, stop and report
exactly which tests fail and why.

### Phase 4 — Independent review (fresh agents that never saw the builders' reasoning)

Three lenses in parallel:

1. **HA correctness** — async-only, `unique_id`, `has_entity_name`, `device_info`,
   availability, `entity_category`, no blocking I/O.
2. **Magpie API fidelity** — every call matches `docs/magpie-api.md`; nothing invented.
3. **Does it load** — config entry setup/unload, coordinator refresh, no import cycles.

Finders return findings; then a separate refuter agent tries to disprove each one
(default to `real: false` when unsure). Keep only survivors. Fix survivors with the
Phase 3 worker and re-run the suite.

**Gate:** no surviving high-severity finding; suite still green after fixes.

### Phase 5 — Report (you, to the user)

Format: **Done** / **Verified how** (command + result) / **Unverified or assumed** /
**Needs your call**. Include the file list, the final test command and exit code, and any
endpoint that was never probed.

## Rules

- One owner per file. Builders never edit shared files — they return
  `contract_change_requests` instead. Never let two agents write the same file.
- Every child prompt is self-contained: repo path, its own files, which docs to read, what
  it must not touch, and the exact schema to return. Ask for data, not prose.
- Look model ids up with `tools.opencode.models`; never invent one. Use a `#low` variant
  for mechanical builders and the default/strong model for Phase 1 and Phase 4.
- Cap concurrency at 6. After any usage or rate limit no new calls start, so keep phases
  small enough that a partial fan-out is recoverable.
- Read-only toward the outside world: no writes to `~/.config/magpie/settings.json`, no
  changes to or restarts of a real Home Assistant instance, GET probes only, and no keys
  or tokens pasted into prompts, files or reports.
- Nothing is "done" without a command's exit code or output produced in this session.

---

## Appendix — Phase 1 → 2 script skeleton (shape only)

```js
const Contract = {
  type: "object",
  properties: {
    files_written: { type: "array", items: { type: "string" } },
    tests_run: {
      type: "object",
      properties: { cmd: { type: "string" }, exit_code: { type: "integer" } },
      required: ["cmd", "exit_code"],
      additionalProperties: false,
    },
    contract_change_requests: { type: "array", items: { type: "string" } },
    unverified_assumptions: { type: "array", items: { type: "string" } },
  },
  required: ["files_written", "contract_change_requests"],
  additionalProperties: false,
}

const base = "Repo: /Users/fjrt/ha-magpie. Read docs/contract.md and docs/magpie-api.md first."
const owners = [
  ["conversation", "Write custom_components/magpie/conversation.py and its test."],
  ["ai_task", "Write custom_components/magpie/ai_task.py and its test."],
  ["config_flow", "Write custom_components/magpie/config_flow.py (config + options) and its test."],
  ["telemetry", "Write sensor.py and binary_sensor.py and their tests."],
  ["speech", "Write tts.py, stt.py, select.py and their tests."],
  ["services", "Write services.py, services.yaml, image.py, diagnostics.py, quality_scale.yaml and tests."],
]

const built = await Promise.allSettled(
  owners.map(([label, task]) =>
    agent(
      `${base}
${task}
Write ONLY the files named above. Never edit const.py, client.py, coordinator.py,
__init__.py, manifest.json or docs/. If you need a change there, return it as a
contract_change_request. Run only your own test file and report its exit code.`,
      { schema: Contract, label: `build ${label}` },
    ),
  ),
)

return built.map((r, i) => ({
  owner: owners[i][0],
  ok: r.status === "fulfilled",
  result: r.value ?? String(r.reason),
}))
```
