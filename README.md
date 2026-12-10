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

This repository is not in the HACS default catalog. Add it as a custom repository:

1. Click the three dots in the top right corner.
2. Select **Custom repositories**.
3. Add `https://github.com/fjrtdk/ha-magpie`.
4. Select the type **Integration**.
5. Click **Add**.

This repository publishes GitHub releases, and `hacs.json` does not set
`hide_default_branch`. When you download or upgrade, HACS offers the 5 latest
releases together with the default branch.

- Choosing the **v0.1.3** release installs 0.1.3.
- Choosing the default branch installs **main**.
- **dev** is the working branch. It is not the default branch, and it is not what the v0.1.3 release contains.

To point HACS at a public branch, use the Version field of the `update.install`
action on the repository's update entity. HACS documents that field as an
advanced feature. It accepts a GitHub tag, a public branch name (not a fork),
the full commit SHA, or the first 7 characters of a SHA. The name `dev` is a
public branch of this repository. If a tag and a branch share a name, HACS uses
the tag.

Restart Home Assistant after the files are installed so the integration loads.
An install that chose the v0.1.3 release stays on that release. It does not
pick up this branch, or later README edits, until a new release is published.
See [Versions](#versions).

### Manual

Copy `custom_components/magpie` into your Home Assistant `config/custom_components/`
directory and restart.

## Versions

**v0.1.3** is the published GitHub release. Choosing that release installs 0.1.3,
which is the code on **main**. Choosing the default branch installs **main**.
**dev** is the working branch. It is not the default branch, and it is not what
the v0.1.3 release contains.

This branch is ahead of that release. It sets integration categories for AI
models, voice assistants, and speech, and it keeps the AI Task icon and the
icons for the static sensors that have no device class in `icons.json`. Polling,
options, entities, and services behave as they do in v0.1.3. The manifest on
this branch still says version 0.1.3.

People who install the v0.1.3 release do not see this README, or those category
and icon changes, until a new release is published. No newer release has been
published.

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
| Enable usage | off | Off until you turn it on. Then each poll also calls `/v1/magpie/usage?period=7d`. |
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
| `sensor.magpie_gateway_daily_tokens` | Tokens in the newest daily bucket of the usage payload. Stays unknown while usage polling is off. |
| `sensor.magpie_gateway_estimated_cost` | Period cost, only created when usage polling is on and the gateway reports `cost`. |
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

## Data updates

The integration polls the gateway. The default interval is 60 seconds. Change it under **Configure → Options**. The form accepts 10 to 3600 seconds.

Each poll calls:

- `GET /api/hello` for reachability, latency, and version.
- `GET /v1/magpie/quotas` for the quota and rate-limit sensors.

`GET /v1/magpie/usage?period=7d` is included only when **Collect usage statistics** is on. That option is off until you turn it on. Daily tokens are the newest daily bucket inside that 7-day payload, not the 7-day total. Estimated cost is the `cost` field on the same payload. If the gateway omits `cost`, the cost sensor is not created.

The model catalog (`GET /v1/models?kind=all`) is fetched when the integration starts and then every 10 minutes, not on every poll. The chat model and routing group selects use that catalog. Reload the integration to fetch it sooner.

Chat, speech, images, and the services call the gateway when you use them. They do not run on the poll.

Polling faster than the default adds load on the gateway. 60 seconds is enough for quota and latency.

## Examples

Entity ids below are examples. Use the ids from your own Home Assistant.

### Tell me when the gateway stops answering

The reachable sensor turns off when a poll fails, and it stays available so an automation can see the outage. The other Magpie entities become unavailable at the same time.

```yaml
automation:
  - alias: "Tell me when Magpie stops answering"
    triggers:
      - trigger: state
        entity_id: binary_sensor.magpie_gateway_reachable
        to: "off"
        for: "00:02:00"
    actions:
      - action: notify.persistent_notification
        data:
          title: Magpie
          message: The Magpie gateway has not answered for 2 minutes.
```

### Ask about a camera when a door opens

`magpie.analyze_camera` returns `analysis`, `model`, and `camera`.

```yaml
automation:
  - alias: "Ask Magpie about the front door"
    triggers:
      - trigger: state
        entity_id: binary_sensor.front_door
        to: "on"
    actions:
      - action: magpie.analyze_camera
        target:
          entity_id: camera.front_door
        data:
          prompt: "Is there a person at the door?"
        response_variable: door
      - action: notify.persistent_notification
        data:
          title: Front door
          message: "{{ door.analysis }}"
```

## Removing the integration

1. Go to **Settings → Devices & services → Magpie**, open the menu, and choose **Delete**.
   That removes the config entry, the Magpie Gateway device, and its entities. You do not need to restart Home Assistant for the delete itself.
2. If you installed Magpie with HACS, remove it from **HACS → Integrations** after the config entry is gone. Restart Home Assistant if HACS asks you to.
3. Generated images are left in your config folder at `magpie/generated_images/`. Delete that folder if you do not want to keep them.
4. If you created a Magpie gateway key only for this integration, delete that key in Magpie. The integration does not register an app inside Magpie.

## Troubleshooting

### Cannot connect

**Symptom.** The setup form says it cannot reach the Magpie gateway.

**Cause.** Home Assistant cannot open the gateway URL. `127.0.0.1` from inside Home Assistant is Home Assistant itself, not the computer that runs Magpie.

**Steps.**

1. Use the LAN address of the machine that runs Magpie, and the port from Magpie's `port` setting.
2. On the Home Assistant host, open `http://<that-address>/api/hello`. It must answer `{"name": "magpie"}`.
3. If Magpie only listens on localhost, turn on **Share on local network** in Magpie, then use that machine's LAN address.

### Invalid authentication

**Symptom.** The form says the gateway rejected the API key, or Home Assistant asks you to re-authenticate.

**Cause.** The gateway is shared on the LAN and the stored key is missing or is not one of your Magpie gateway keys. On the gateway's own machine any key is accepted.

**Steps.**

1. Open the integration menu and choose **Reconfigure**, or complete the re-authentication prompt.
2. Paste one of your Magpie gateway keys. If Home Assistant runs on the same machine as Magpie, clear the key instead.
3. Save. The new key is checked against `/api/hello` before it is kept.

### The response is not from Magpie

**Symptom.** The form says something answered at that URL, but it is not a working Magpie gateway.

**Cause.** Something answered at that URL, but `GET /api/hello` did not return a payload whose `name` is `magpie`.

**Steps.**

1. Open the URL plus `/api/hello` in a browser on the same network.
2. Point the integration at the Magpie gateway, not at Home Assistant or another service on that port.

### Daily tokens stay unknown, or there is no cost sensor

**Symptom.** Daily tokens stays `unknown`, or Estimated cost does not exist.

**Cause.** **Collect usage statistics** is off until you turn it on. Estimated cost is also skipped when the usage payload has no `cost` field. The integration does not invent a cost.

**Steps.**

1. Open **Configure → Options** and turn on **Collect usage statistics**.
2. Wait for the next poll. The default wait is 60 seconds.
3. If tokens update and Estimated cost is still missing, the gateway did not report `cost`.

### The gateway sensor is off and the other entities are unavailable

**Symptom.** `binary_sensor.magpie_gateway_reachable` is off, and the other Magpie entities are unavailable.

**Cause.** The last poll of `/api/hello` failed. The reachable sensor stays available and turns off so you can automate on the outage. The other entities follow the poll and become unavailable.

**Steps.**

1. Check that Magpie is running.
2. Check that the saved URL still matches that machine and port.
3. When the gateway answers again, the sensors recover on the next poll. You do not need to reload.

## How it talks to Magpie

- Chat: `POST /v1/chat/completions` (OpenAI schema, SSE streaming).
- Images: `POST /v1/images/generations` (`response_format=b64_json`).
- Embeddings: `POST /v1/embeddings`.
- Speech: `POST /v1/audio/speech`; transcription: `POST /v1/audio/transcriptions`.
- Catalog: `GET /v1/models?kind=...`.
- Telemetry: `GET /v1/magpie/quotas`, `GET /v1/magpie/usage?period=7d` when
  usage collection is on, plus `GET /api/hello` for reachability and latency.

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
