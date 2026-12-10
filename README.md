# ha-magpie

A Home Assistant custom integration for [Magpie](https://usemagpie.ai), the local
AI gateway that routes chat, image, speech and embedding requests to the providers
and subscriptions you already pay for.

Magpie exposes one OpenAI-compatible endpoint at `http://127.0.0.1:3425` and a
catalog of every model it can reach. This integration puts that catalog behind
Home Assistant's Assist pipeline, AI Task platform, TTS/STT, and a set of
telemetry entities driven by Magpie's own quota and usage endpoints.

## Features

- **Conversation agent** (`conversation.magpie_chat`) for Assist: streaming
  responses, Home Assistant tool/intent calling, Jinja2 system prompt,
  temperature / top_p / max tokens.
- **AI Task** (`ai_task.magpie_ai_task`): `GENERATE_DATA`, `GENERATE_IMAGE`,
  `SUPPORT_ATTACHMENTS`, and on Home Assistant 2027.1+ `EVALUATE` (Settings → AI
  suggestions → Decisions): typed questions answered by the chat model through one
  forced tool call, with probabilities checked and normalised by the integration.
- **Text to speech** (`tts.magpie_speech`) and **speech to text**
  (`stt.magpie_transcription`), using Magpie's `speech` and `transcription`
  models.
- **Telemetry**: per-plan quota sensors, daily tokens, estimated cost (only when
  the gateway reports it), gateway latency, model and routing-group counts,
  gateway reachability, and per-provider rate-limit sensors.
- **Dashboard controls**: selects for the active chat model and routing group,
  without editing the config entry.
- **Services**: `magpie.suggest_automations`, `magpie.analyze_camera`,
  `magpie.generate_image`, `magpie.generate_embedding`.
- **Diagnostics** with the API key and account identifiers redacted.

## Installation

### HACS (custom repository)

1. HACS → Integrations → ⋮ → *Custom repositories*.
2. Add `https://github.com/fjrtdk/ha-magpie` as an **Integration**.
3. Install **Magpie**, then restart Home Assistant.

### Manual

Copy `custom_components/magpie` into your Home Assistant `config/custom_components/`
directory and restart.

## Configuration

*Settings → Devices & services → Add integration → Magpie.*

| Field | Required | Description |
| --- | --- | --- |
| Gateway URL | yes | Default `http://192.168.28.20:3525` (prodesk). Never `127.0.0.1`: from Home Assistant that is Home Assistant itself. The port is Magpie's `port` setting. |
| API key | no | Needed only when the gateway is reached from another host with *Share on local network* enabled; then it must be one of your real Magpie gateway keys. On the gateway's own machine any key is accepted and the integration sends `assistant` so usage is attributed to Home Assistant. |

The flow verifies `GET /api/hello` (it must answer `{"name": "magpie"}`) and then
`GET /v1/models`. Errors are shown in the form: *cannot connect*, *invalid auth*,
*invalid response*.

To change the URL or API key later, use the integration's **⋮ → Reconfigure**. The
new address and key are checked against `/api/hello` before they are saved, and the entry
(with its entities and options) is kept.

### Options

*Configure → Options* on the integration entry.

| Option | Default | Notes |
| --- | --- | --- |
| Chat model | gateway default | `provider/model` id or routing-group name, from `/v1/models`. |
| Routing group | none | Sent as the model when set; routing groups are Magpie's failover mechanism. |
| Vision model | chat model | Used for attachments and `analyze_camera`. |
| Image model | gateway default | Used by AI Task image generation and `generate_image`. |
| Embedding model | gateway default | Used by `generate_embedding`. |
| TTS model / voice | first `speech` model | Voice is passed through to `/v1/audio/speech`. |
| STT model | first `transcription` model | |
| Prompt | built-in Assist prompt | Jinja2; `ha_name`, `user_name`, `current_time` and `llm_context` are available. |
| Temperature / top_p / max tokens | 0.7 / 1.0 / 1024 | |
| Scan interval | 60 s | Telemetry polling interval. |
| Enable usage | on | Poll `/v1/magpie/usage` in addition to quotas. |
| LLM API | `assist` | Which HA LLM API to expose to the model (`assist` or `none`). |

## Entities

All entities belong to one **Magpie Gateway** device.

| Entity | Description |
| --- | --- |
| `conversation.magpie_chat` | Assist conversation agent. |
| `ai_task.magpie_ai_task` | AI Task entity (data + images + attachments). |
| `tts.magpie_speech`, `stt.magpie_transcription` | Speech synthesis and transcription. |
| `select.magpie_chat_model` | Switches the active chat model. |
| `select.magpie_routing_group` | Switches the active routing group. |
| `sensor.magpie_<provider>_<window>` | One sensor per quota window: remaining amount, unit, reset time. |
| `sensor.magpie_gateway_daily_tokens` | Tokens used in the newest daily bucket. |
| `sensor.magpie_gateway_estimated_cost` | Period cost, only created when the gateway reports `cost`. |
| `sensor.magpie_gateway_latency` | `/api/hello` round-trip time in ms. |
| `sensor.magpie_gateway_model_count`, `sensor.magpie_gateway_routing_group_count` | Catalog size. |
| `sensor.magpie_gateway_version` | Gateway version (disabled by default). |
| `binary_sensor.magpie_gateway_reachable` | Gateway reachable; shows *off* (not *unavailable*) when the gateway is down. |
| `binary_sensor.magpie_<provider>_rate_limited` | Per-provider 429 / exhausted-quota state, where the payload allows deriving it. |
| `image.magpie_latest_generated_image` | The last image generated through this integration. |
| `button.magpie_reload_integration` | Reloads the config entry. This is a reload, not a cache flush. |

## Services

### `magpie.suggest_automations`

Summarises your entities, devices and areas, asks the chat model for automations,
and returns ready-to-paste YAML.

| Field | Description |
| --- | --- |
| `prompt` | What the automation should do. |
| `notify` | Also publish the result as a persistent notification. |
| `max_entities` | Cap on entities included in the summary. |

### `magpie.analyze_camera`

Takes a snapshot from a camera entity and asks the vision model about it.

| Field | Description |
| --- | --- |
| `prompt` | Question about the image. |
| `entity_id` | Camera entity (service target). |

### `magpie.generate_image`

| Field | Description |
| --- | --- |
| `prompt` | Image description. |
| `size` | Requested size, e.g. `1024x1024`. |

Returns the file path, the image entity id, and the size. Images are written to
`<config>/magpie/generated_images/`.

### `magpie.generate_embedding`

| Field | Description |
| --- | --- |
| `text` | Text to embed. |

Returns the vector and its dimension.

## How it talks to Magpie

- Chat: `POST /v1/chat/completions` (OpenAI schema, SSE streaming).
- Images: `POST /v1/images/generations` (`response_format=b64_json`).
- Embeddings: `POST /v1/embeddings`.
- Speech: `POST /v1/audio/speech`; transcription: `POST /v1/audio/transcriptions`.
- Catalog: `GET /v1/models?kind=...`.
- Telemetry: `GET /v1/magpie/quotas`, `GET /v1/magpie/usage`, plus
  `GET /api/hello` for reachability and latency.

Model ids are `provider/model` strings, or a routing-group name sent as-is.

## Differences from HA-Omniroute

This integration follows ha-omniroute's feature set and layout, but OmniRoute-only
features are deliberately absent rather than emulated:

- **No cascades.** OmniRoute chains models inside one request; Magpie's routing
  groups do that job at the gateway, so the integration only selects a group.
- **No RTK / Caveman token-compression headers.** Magpie does not accept them.
- **No cache-flush endpoint.** Magpie has no such endpoint. The reload button
  reloads the Home Assistant config entry and is labelled as such.
- **Optional API key.** OmniRoute's cloud needs a key; a local Magpie gateway does
  not, so the key is optional and only required for LAN sharing.
- **Telemetry is Magpie-specific**: quotas, usage and routing come from
  `/v1/magpie/*`, not from OmniRoute's account endpoints.

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e '.[test]' --config-settings editable_mode=compat
.venv/bin/pytest tests -q
```

Validation used in this repository:

- `pytest` — the full suite runs against `pytest-homeassistant-custom-component`
  with a mocked gateway built from captured probe payloads (`docs/probes/`).
- `hassfest` — `python -m script.hassfest --integration-path custom_components/magpie`
  from a Home Assistant core checkout (validated against core 2026.2.3).
- `scripts/check_integration.py` — a small local lint for manifest, strings,
  services, quality scale and platform imports.

## License

MIT
