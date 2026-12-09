# Magpie gateway API — ground truth for the `magpie` HA integration

Probed against a **live** gateway on 2026-12-09:

```
GET /api/hello -> {"name":"magpie","version":"0.1.6012"}
```

Every claim below is either **VERIFIED** (a literal request was sent and the literal
response recorded) or **UNVERIFIED** (never sent; the assumed shape and its source are
stated). Raw response bodies live in `docs/probes/` — the file name is given per
endpoint. Re-run everything with `docs/probes/probe.sh` (GET only, see §17).

> **Read this first.** There is **no OpenAPI document**: `GET /openapi.json`,
> `GET /docs` and `GET /v1/magpie/health` all return the same 404 fallthrough body
> (`docs/probes/openapi.json`, `docs/probes/docs.json`, `docs/probes/health.json`).
> So the request bodies of the POST endpoints are **UNVERIFIED** here by construction:
> this phase was GET-only. Do not treat the POST request shapes below as observed fact.

---

## 1. Auth

| Claim | Status | Evidence |
|---|---|---|
| No `Authorization` header at all → 200 on `/api/hello`, `/v1/models`, `/v1/magpie/quotas` | **VERIFIED** | `docs/probes/no_auth_hello.json`, `models_noauth.json`, `quotas_noauth.json` |
| `Authorization: Bearer totally-invalid-key` → 200 (not 401) on the same three | **VERIFIED** | `models_badkey.json`, `quotas_badkey.json` |
| The documented placeholder key `<MAGPIE_KEY>` → 200 | **VERIFIED** | every other probe |
| A real gateway key is required when the gateway is bound to the LAN (`magpie web --lan`, gateway mode) | **UNVERIFIED** | this instance reports `"serves":"app","window":true`, i.e. the desktop app on loopback. The concept exists — `/v1/magpie/usage` lists `callerKeys[].callerKeyId` `"lan-…"`, `callerKeyName:"Magpie"` — but no 401 could be produced from loopback. Proving it needs a second host pointed at a `--lan` gateway. |

**What the integration must do:** always send
`Authorization: Bearer <key>` when a key is configured, and treat **401/403 as
`ConfigEntryAuthFailed`** even though loopback never returns them. Treat a *missing*
key as valid config (the field is optional). Never send the placeholder key from a
non-loopback host as if it were a real secret.

Common headers for every call: `Authorization: Bearer <key>` (optional),
`Accept: application/json`. `X-Magpie-Session: <id>` is accepted by
`/v1/magpie/route` in place of `?session=` (**VERIFIED**).

---

## 2. Conventions that hold for every endpoint

### 2.1 Error envelope

All errors are JSON with HTTP status and this exact shape (**VERIFIED**):

```json
{"error":{"code":null,"message":"unknown model definitely-not-a-model","param":null,"type":"not_found_error"}}
```

`type` values observed: `not_found_error`, `invalid_request_error`, `api_error`.
`code` and `param` were `null` in every observed error. **Build the exception mapping
on `type` + HTTP status, not on `message`** — messages are human sentences and will
change.

### 2.2 Status codes actually observed

| Status | When | Body source |
|---|---|---|
| 200 | success | — |
| 307 | `/v1/magpie/native/{provider}` without trailing slash → redirect to `…/{provider}/` | `native_nvidia_root.txt` (after `-L`: 400) |
| 400 | `?kind=bogus`; `/v1/magpie/route` with no session; `/v1/magpie/native/{p}/` with an empty path | `models_bogus.json`, `route_probe` (no-param run), `native_nvidia_root.txt` |
| 404 | unknown model id; unknown path; **and every GET on a POST-only endpoint except `/v1/responses`** | `bad_model.json`, `bad_path.json`, `get_*.json` |
| 405 | `GET /v1/responses` → `{"error":{"message":"POST /v1/responses","type":"api_error"}}` | `get__v1_responses.json` |
| 502 | upstream/provider failure, seen in `usage/requests` rows (`status:502`) — the gateway *does* return upstream statuses to clients | `usage_requests.json` rows |

Note the asymmetry, which is a real trap: `/v1/responses` answers `405 POST /v1/responses`
on a GET, while `/v1/chat/completions` answers the **generic 404 fallthrough**. Both
mean "POST only"; only the first says so.

### 2.3 The generic 404 body (387 bytes)

Returned for unknown paths *and* for GET on most POST-only paths:

```json
{"error":{"code":null,"message":"magpie serves /v1/chat/completions, /v1/responses, /v1/messages, /v1/systemone, /v1/images/generations, /v1/images/edits, /v1/videos, /v1/embeddings, /v1/rerank, /v1/decisions, /v1/audio/transcriptions, /v1/audio/translations, /v1/audio/speech, /v1/realtime (WebSocket), /v1beta/models/* and /v1beta/interactions","param":null,"type":"not_found_error"}}
```

Do not parse this string; it is a courtesy listing.

### 2.4 Model identifiers

Model ids **contain slashes** (`auto/deepseek-v4.1-flash`, `nvidia/mistralai/mistral-large-4-1t-a52b`,
`group/fast`) and may contain `:` (`auto/flint-v1.1:free`). **VERIFIED**: both the raw
form `/v1/models/auto/deepseek-v4.1-flash` and the percent-encoded
`/v1/models/auto%2Fdeepseek-v4.1-flash` return 200 with the same body. Still
`quote(model, safe="")` when building paths.

Ids come in three families, visible in `/v1/models`:

* `group/<name>` — a **routing group** (magpie picks a member). `magpie_label` says `… · routing group`.
* `auto/<name>` — a single model behind an auto-route alias.
* `<provider>/<model…>` — a direct provider model (`nvidia/…`, `grok/…`, `codex/…`, `opencode-zen/…`).

---

## 3. GET / — the index (bonus, **VERIFIED**)

`docs/probes/root.json`

```bash
curl -s http://127.0.0.1:3425/ -H 'Authorization: Bearer <MAGPIE_KEY>'
```

```json
{"apis":["/v1/chat/completions","/v1/responses","/v1/messages","/v1/systemone",
"/v1beta/models/{model}:generateContent","/v1beta/interactions","/v1/images/generations",
"/v1/images/edits","/v1/videos","/v1/magpie/native/{provider}/{path}","/v1/embeddings",
"/v1/rerank","/v1/decisions","/v1/audio/transcriptions","/v1/audio/translations",
"/v1/audio/speech","/v1/realtime","/v1/magpie/quotas","/v1/magpie/quotas/history",
"/v1/magpie/accounts","/v1/magpie/usage","/v1/magpie/usage/requests","/v1/magpie/route",
"/v1/magpie/statusline","/v1/magpie/trace","/v1/magpie/mcp",
"/mcp/magpie/web-search","/mcp/magpie/vision","/mcp/magpie/memory","/mcp/magpie/sessions",
"/mcp/magpie/settings","/mcp/magpie/artifacts","/mcp/magpie/image","/mcp/magpie/browser",
"/mcp/magpie/tools","/mcp/magpie/hub","/mcp/magpie/hub/{agent}"],
"mcp_hub":true,"models":139,"name":"magpie","pid":1498,"serves":"app",
"version":"0.1.6012","window":true}
```

This is the authoritative endpoint list. `models:139` is the **chat** count (see §4.2).
**Do not call this from the integration** — it is documentation, not data — but use it
as the tiebreaker whenever this document and reality disagree.

---

## 4. `GET /api/hello`

**Purpose:** liveness + version. This is the config-flow validation call and the
coordinator's reachability probe.

**Auth:** none (**VERIFIED**).

**Response 200** (`docs/probes/hello.json`, 39 bytes):

```json
{"name":"magpie","version":"0.1.6012"}
```

| Field | Type | Notes |
|---|---|---|
| `name` | str | always `"magpie"` |
| `version` | str | semver-ish, e.g. `"0.1.6012"`; feeds `device_info["sw_version"]` |

**Latency:** 5 ms on loopback. Cheapest possible health check.

**Error behaviour:** none observed; unknown subpaths (`/api/`, `/api/hello/`) return the
generic 404 body.

**VERIFIED**

```bash
curl -s http://127.0.0.1:3425/api/hello -H 'Authorization: Bearer <MAGPIE_KEY>'
```

---

## 5. `GET /v1/models`

**Purpose:** the model catalog. Everything the integration exposes per model
(availability, context, tool support, kind) comes from here.

**Auth:** none on loopback (**VERIFIED**, including with a bogus key).

### 5.1 Query parameters (**VERIFIED**)

| Param | Values | Effect |
|---|---|---|
| `kind` | `chat` (**the default when the param is absent**), `all`, `image`, `video`, `embedding`, `rerank`, `speech`, `transcription`, comma-separated | filters by the model's `kind` field. `chat` = models **with no `kind` key at all** (not `kind:"chat"`). `?all` must be asked for explicitly. |
| `format` | `text` | newline-separated bare ids instead of the JSON envelope; still honours `kind`. |
| `limit`, `after` | anything | **IGNORED.** `?limit=2` still returned 139 models; `?after=group/fast` returned the whole list. There is **no pagination**; `has_more` is always `false`. |

`?kind=bogus` → **400**:

```json
{"error":{"code":null,"message":"kind \"bogus\": /v1/models lists the kinds chat, image, video, embedding, rerank, speech and transcription (or all), comma separated","param":null,"type":"invalid_request_error"}}
```

**`kind` defaults to `chat`, not `all`** — **VERIFIED**: `GET /v1/models` with no params returns 139 models, all with `kind` absent (`docs/probes/models_default.json`). Never assume the envelope holds every kind; ask for `?kind=all` (187) explicitly.

`?kind=rerank` currently returns `{"data":[],"has_more":false,"object":"list"}` (200) —
no rerank models exist on this gateway, so **an empty list is not an error**.

Counts observed: `all` 187, `chat` 139, `embedding` 19, `image` 12, `video` 6,
`speech` 6, `transcription` 5, `rerank` 0. `chat,embedding` → 158.

### 5.2 Envelope (`docs/probes/models_all.json`)

```json
{"data":[ … ],"first_id":"group/laguna-xs-s-2-1","has_more":false,
 "last_id":"aistudio2api/gemini-3.5-transcribe-live","object":"list"}
```

| Field | Type | Notes |
|---|---|---|
| `data` | list | the models |
| `object` | str | `"list"` |
| `first_id`, `last_id` | str | first/last id in `data`; **present only when non-empty** (`kind=rerank` omitted both) |
| `has_more` | bool | always `false` |

### 5.3 A chat model, full object (**VERIFIED**)

```json
{
  "context_length": 1000000,
  "context_window": 1000000,
  "created": 0,
  "created_at": "2025-01-01T00:00:00Z",
  "display_name": "DeepSeek V4.1 Flash",
  "id": "auto/deepseek-v4.1-flash",
  "magpie_label": "DeepSeek V4.1 Flash · WorkBuddy AI",
  "max_input_tokens": 1000000,
  "max_output_tokens": 393216,
  "modalities": {"input": ["text", "image"], "output": ["text"]},
  "object": "model",
  "owned_by": "workbuddy-ai",
  "reasoning": true,
  "reasoning_levels": ["none", "low", "high", "max"],
  "supported_parameters": ["tools", "tool_choice", "reasoning"],
  "supported_reasoning_levels": [{"effort":"none"},{"effort":"low"},{"effort":"high"},{"effort":"max"}],
  "tool_call": true,
  "type": "model"
}
```

Field reference — **chat models (`kind` absent)**. All keys below were observed on at
least one chat model; treat every one as **optional** except `id`, `object`, `type`:

| Field | Type | Meaning / observed values |
|---|---|---|
| `id` | str | model id, used verbatim in request bodies |
| `object` | str | always `"model"` |
| `type` | str | always `"model"` (even for images/embeddings — **not** a kind discriminator) |
| `kind` | str, absent | **absent for chat models**; present for `image`/`video`/`embedding`/`rerank`/`speech`/`transcription` |
| `display_name` | str | human name |
| `magpie_label` | str | `"<name> · <owner>"`, routing groups end in `· routing group` |
| `owned_by` | str | provider id (`workbuddy-ai`, `nvidia`, `grok`, …) |
| `created` | int | always `0` here — **do not use as a timestamp** |
| `created_at` | str | ISO 8601, `"2025-01-01T00:00:00Z"` placeholder |
| `context_length`, `context_window`, `max_context_window` | int | tokens; `context_window` seen on all chat models, `max_context_window` on some |
| `max_input_tokens`, `max_output_tokens` | int | tokens |
| `modalities` | obj | `{"input":[text,image,…],"output":[text]}` — presence varies |
| `output_modalities` | list | e.g. `["image"]`, `["video"]` |
| `native_endpoints` | list[str] | which API path this model is served on, e.g. `["/v1/chat/completions"]`, `["/v1/embeddings"]` |
| `supported_endpoint_types` | list[str] | `["image-generation","image-edit"]`, `["openai-video"]`, `["embeddings"]` |
| `reasoning` | bool | model has reasoning levels |
| `reasoning_levels` | list[str] | e.g. `["none","low","high","max"]`, `["low","medium","high"]` |
| `supported_reasoning_levels` | list[obj] | same levels as `[{"effort":"low"},…]` — **this is the shape the request body wants** |
| `supported_parameters` | list[str] | observed `["tools","tool_choice","reasoning"]` |
| `tool_call` | bool | the model accepts `tools` |
| `pricing` | obj | per-token **strings**: `{"completion":"0.0000027","input_cache_read":"0.0000001","prompt":"0.000001"}` |
| `free` | bool | `true` on 51 models |
| `rate`, `rateWas` | int | `0` on free models |

**Builder rule:** gate every capability on `tool_call` / `modalities` /
`native_endpoints`, never on the id string.

### 5.4 Non-chat models add `kind` + `magpie_via`

```json
{"created":0,"display_name":"Nano Banana 3","id":"openrouter/google/gemini-nano-banana-3",
 "kind":"image","magpie_label":"Nano Banana 3 · OpenRouter","magpie_via":["<accountId>"],
 "modalities":{"input":["text","image"],"output":["image"]},"object":"model",
 "output_modalities":["image"],"owned_by":"openrouter",
 "supported_endpoint_types":["image-generation","image-edit"],"type":"model"}
```

`magpie_via` is a list of opaque provider-account ids — **do not surface it** (it is an
internal routing hint and is not a secret, but it is noise). Non-chat models have **no**
`context_length`, `pricing`, `tool_call`, `reasoning`.

### 5.5 `?format=text` (`docs/probes/models_text.json`)

```
group/laguna-xs-s-2-1
group/step-5-group
auto/deepseek-v4.1-flash
…
```

One id per line, no envelope, no trailing metadata, and **no trailing newline** — 139 lines
for the default (chat) list, 4,152 bytes, vs 96,307 bytes for the same list as JSON.
Useful for a cheap "did the model list change" check, not for entities. It honours `kind`
(`?format=text&kind=embedding` → the 19 embedding ids).

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/models?kind=chat' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/models?kind=chat,embedding' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/models?format=text&kind=embedding' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/models?kind=bogus' -H 'Authorization: Bearer <MAGPIE_KEY>'   # 400
curl -s 'http://127.0.0.1:3425/v1/models?limit=2' -H 'Authorization: Bearer <MAGPIE_KEY>'      # still 139
```

---

## 6. `GET /v1/models/{id}`

**Purpose:** one model, for a config-flow/options "is this model real" check and for
per-model capability display.

**Auth:** none on loopback.

**Response 200:** the single model object, **no envelope**
(`docs/probes/model_one_encoded.json`).

**Path:** the id may be raw (`auto/deepseek-v4.1-flash`) or percent-encoded
(`auto%2Fdeepseek-v4.1-flash`) — both 200 (**VERIFIED**).

**Error 404** (`docs/probes/bad_model.json`):

```json
{"error":{"code":null,"message":"unknown model definitely-not-a-model","param":null,"type":"not_found_error"}}
```

Map this to a config-flow "unknown model" error, not to `ConfigEntryNotReady`.

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/models/auto%2Fdeepseek-v4.1-flash' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/models/definitely-not-a-model' -H 'Authorization: Bearer <MAGPIE_KEY>'   # 404
```

---

## 7. POST endpoints — the request bodies are **UNVERIFIED**

Everything in §7 is **UNVERIFIED** for the *request body* and **VERIFIED** for the
*path existing and being POST-only* (per `GET /`, the 405 on `/v1/responses`, and the
`ep` values in `/v1/magpie/usage/requests`). This phase was forbidden from POSTing, and
no OpenAPI document exists, so the field lists below are the **vendors' public schemas**
that magpie proxies — not observations. Each endpoint states its source and what would
prove it.

Shared, **VERIFIED** facts that apply to all of them:

* Model ids are exactly the `id` strings from `/v1/models`; the *same* id works on
  different endpoints depending on the model's `native_endpoints` /
  `supported_endpoint_types` (**VERIFIED** via the catalog).
* Errors use the §2.1 envelope. A bad model id on any of these should give
  `404 not_found_error` with `message: "unknown model <id>"` — that exact text is
  **VERIFIED** on `/v1/models/{id}` only; on the POST paths it is **assumed**.
* Upstream failures surface as the upstream status (e.g. `502`) — **VERIFIED** in
  `usage/requests` rows, not by calling the endpoint.

### 7.1 `POST /v1/chat/completions` — the one that matters

**Purpose:** chat, tool calls, and everything the `conversation` and `ai_task`
platforms need. This is the endpoint `usage/requests` shows 24 of the last 100 calls on
(`ep:"/v1/chat/completions"`) — **VERIFIED** that it is live and used.

**Auth:** as §1.

**Request body — UNVERIFIED.** Source: OpenAI Chat Completions schema (magpie is an
OpenAI-compatible proxy for this path; the binary contains the literals
`max_completion_tokens`, `tool_choice`, `response_format`, `parallel_tool_calls`,
`stream_options`, `include_usage`, `reasoning_effort`).

| Field | Type | Required | Notes |
|---|---|---|---|
| `model` | str | **yes** | an `id` from `/v1/models?kind=chat` |
| `messages` | list[obj] | **yes** | `{"role":"system"\|"user"\|"assistant"\|"tool","content":str\|list,"tool_calls":…,"tool_call_id":…,"name":…}` |
| `stream` | bool | no (default `false`) | `true` → SSE `data: {chunk}` lines, terminated by `data: [DONE]` |
| `stream_options` | obj | no | `{"include_usage": true}` to get a final usage chunk |
| `temperature` | float | no | |
| `top_p` | float | no | |
| `max_tokens` / `max_completion_tokens` | int | no | both literals exist in the gateway; send `max_tokens` unless proven otherwise |
| `tools` | list[obj] | no | `[{"type":"function","function":{"name","description","parameters":<JSON Schema>}}]` — only when the model has `tool_call:true` |
| `tool_choice` | str\|obj | no | `"auto"`, `"none"`, `"required"`, or `{"type":"function","function":{"name":…}}` |
| `parallel_tool_calls` | bool | no | |
| `response_format` | obj | no | `{"type":"json_object"}` / `{"type":"json_schema",…}` |
| `reasoning_effort` | str | no | must be one of the model's `reasoning_levels` (e.g. `"none"`,`"low"`,`"high"`,`"max"`) |
| `user` | str | no | |

**Response 200 (non-streaming) — UNVERIFIED.** Assumed OpenAI shape:
`{"id","object":"chat.completion","created","model","choices":[{"index","message":{"role":"assistant","content","tool_calls":[{"id","type":"function","function":{"name","arguments"}}],"refusal"},"finish_reason"}],"usage":{…}}`.
Evidence that this shape holds: the binary contains the literal
`"object":"chat.completion.chunk"` (streaming chunk) and magpie's own error string
`"a reply that isn't a chat completion"` — i.e. it validates this shape.

**Response 200 (streaming) — UNVERIFIED.** Assumed: `Content-Type: text/event-stream`,
lines `data: {"id","object":"chat.completion.chunk","choices":[{"delta":{"content"|"tool_calls"|"reasoning_content"},"finish_reason"}]}`,
final `data: [DONE]`.

**Why this is acceptable to ship:** the integration can implement chat against this
endpoint behind `client.py` and prove it in Phase 1 with one live call; the shape is
versioned by the OpenAI spec, and magpie advertises itself as OpenAI-compatible for this
path. **What would prove it:** one `POST /v1/chat/completions` with `stream:false` and
one with `stream:true`, capturing both bodies.

### 7.2 `POST /v1/responses`

**Purpose:** OpenAI Responses API. **VERIFIED** that it is POST-only and that the
gateway says so explicitly:

```json
GET /v1/responses -> 405 {"error":{"code":null,"message":"POST /v1/responses","param":null,"type":"api_error"}}
```

`ep:"/v1/responses"` is the most common endpoint in `usage/requests` (76 of 100 rows) —
it is the primary path for subscription-backed providers (`codex/…`). **VERIFIED** live.

**Request body — UNVERIFIED.** Assumed OpenAI Responses shape: `model`, `input`
(string or list of items), `instructions`, `stream`, `tools`, `tool_choice`,
`max_output_tokens`, `reasoning:{"effort"}`, `text:{"format":…}`, `previous_response_id`.
Binary literals `response.output_text.delta`, `response.output_item.done`,
`response.mcp_call_arguments.delta` confirm the event names on the streaming side.

**The integration does not need this endpoint** — use `/v1/chat/completions` for both
chat and AI tasks. Listed for completeness.

### 7.3 `POST /v1/messages` and `POST /v1/messages/count_tokens`

**Purpose:** Anthropic Messages API compatibility. **VERIFIED** present in `GET /`'s
`apis` list and in the generic 404 message; GET on either path returns the generic 404
fallthrough (so: POST-only).

**Request body — UNVERIFIED.** Assumed Anthropic shape: `model`, `max_tokens`
(**required** by Anthropic), `messages:[{"role":"user"|"assistant","content":str|list}]`,
`system` (string or content blocks), `stream`, `temperature`, `top_p`, `stop_sequences`,
`tools:[{"name","description","input_schema"}]`, `tool_choice:{"type":"auto"|"any"|"tool"}`.
`count_tokens` takes `{model, messages, system?, tools?}` and returns
`{"input_tokens": int}`.

Note magpie's binary contains `"disable_parallel_tool_use"` and `tools.%d.cache_control`
— i.e. Anthropic cache-control blocks pass through.

**Not needed by the integration** unless a model's `native_endpoints` says so.

### 7.4 `POST /v1beta/models/{model}:generateContent`

**Purpose:** Gemini compatibility. **VERIFIED** present in `GET /` as
`/v1beta/models/{model}:generateContent`; GET returns the generic 404 (POST-only).
Sibling `/v1beta/interactions` and the streaming variant `:streamGenerateContent`
appear in the gateway's own strings.

**Request body — UNVERIFIED.** Assumed Gemini shape:
`{"contents":[{"role":"user"|"model","parts":[{"text":…}|{"inline_data":{"mime_type","data"}}]}],
"systemInstruction":{"parts":[{"text":…}]},"generationConfig":{"temperature","topP","maxOutputTokens","thinkingConfig":{"thinkingBudget"}},
"tools":[{"functionDeclarations":[…]}],"safetySettings":[…]}`.

**Not needed by the integration.**

### 7.5 `POST /v1/images/generations` (and `/v1/images/edits`)

**Purpose:** image generation for the `image` platform / `ai_task.generate_image`.
**VERIFIED** present in `GET /` and in the generic 404 message; models for it are
`/v1/models?kind=image` (12 models, e.g. `openrouter/google/gemini-nano-banana-3` with
`supported_endpoint_types:["image-generation","image-edit"]`) — **VERIFIED**.

**Request body — UNVERIFIED.** Assumed OpenAI Images shape: `model`, `prompt`,
`n` (int), `size` (`"1024x1024"`), `quality`, `response_format` (`"b64_json"`|`"url"`),
`background`, `moderation`. Response assumed `{"created":int,"data":[{"b64_json"|"url","revised_prompt"}]}`.
`/v1/images/edits` is multipart (`image`, `prompt`, `mask?`).

**What would prove it:** one POST with `n:1, response_format:"b64_json"` on an
`image`-kind model.

### 7.6 `POST /v1/videos`

**Purpose:** video generation. **VERIFIED** present in `GET /`; models are
`/v1/models?kind=video` (6, e.g. `opencode-zen/seedance-2.5`,
`supported_endpoint_types:["openai-video"]`).

**Request body — UNVERIFIED.** Assumed `{model, prompt, seconds|duration, size|resolution, image?}`;
likely asynchronous (`{id, status, …}` then polling). **No polling path is documented by
the gateway** — `GET /` lists only `/v1/videos`, no `/v1/videos/{id}`. Treat video as
out of scope until someone probes it.

### 7.7 `POST /v1/embeddings`

**Purpose:** embeddings. **VERIFIED** present; models are `/v1/models?kind=embedding`
(19, e.g. `nvidia/nvidia/embed-qa-4`, `native_endpoints:["/v1/embeddings"]`,
`supported_endpoint_types:["embeddings"]`).

**Request body — UNVERIFIED.** Assumed OpenAI: `{"model":str,"input":str|list[str],"encoding_format":"float","dimensions":int?,"user":str?}`.
Response assumed `{"object":"list","data":[{"object":"embedding","index":int,"embedding":[float]}],"model":str,"usage":{"prompt_tokens","total_tokens"}}`.

### 7.8 `POST /v1/rerank`

**Purpose:** reranking. **VERIFIED** present in `GET /`, and **VERIFIED** that
`/v1/models?kind=rerank` is currently **empty** — so no model can be called yet. Any
integration feature here must degrade gracefully to "no rerank models".

**Request body — UNVERIFIED.** Assumed Cohere/Jina shape:
`{"model":str,"query":str,"documents":list[str|obj],"top_n":int,"return_documents":bool}`;
response `{"results":[{"index","relevance_score","document"}]}`.

### 7.9 `POST /v1/audio/speech` (TTS)

**Purpose:** the `tts` platform. **VERIFIED** present; models are
`/v1/models?kind=speech` (6, e.g. `workbuddy-ai/workbuddy-tts`,
`native_endpoints:["/v1/audio/speech"]`).

**Request body — UNVERIFIED.** Assumed OpenAI: `{"model":str,"input":str,"voice":str,"response_format":"mp3"|"opus"|"aac"|"flac"|"wav"|"pcm","speed":float,"instructions":str?}`.
Response: **binary audio bytes** with `Content-Type: audio/mpeg` etc. (not JSON) —
assumed; the only JSON-on-success alternative would be `{"audio":base64}` and there is no
evidence for it.

**What would prove it:** one POST with `response_format:"mp3"` and `curl -o out.mp3`.

### 7.10 `POST /v1/audio/transcriptions` (STT)

**Purpose:** the `stt` platform. **VERIFIED** present; models are
`/v1/models?kind=transcription` (5, e.g. `opencode-zen/gpt-transcribe`,
`native_endpoints:["/v1/audio/transcriptions"]`). Sibling `/v1/audio/translations` exists.

**Request body — UNVERIFIED.** Assumed OpenAI **multipart/form-data**:
`file` (audio), `model`, `language`, `prompt`, `response_format` (`json`|`text`|`srt`|`vtt`|`verbose_json`),
`temperature`. Response assumed `{"text":str}` (or plain text for `response_format:text`).

**Note for HA:** `stt.Provider.async_process_audio_stream` gives an
`AudioStream`/`AudioByteStream`; the client must buffer to bytes and build a multipart
body with `aiohttp.FormData` — no new dependency needed.

### 7.11 `/v1/realtime`, `/v1/systemone`, `/v1/decisions`, `/v1beta/interactions`

**VERIFIED** present in `GET /`. `/v1/realtime` is a **WebSocket**. None of these are
needed by this integration; listed so nobody "discovers" them and guesses.

---

## 8. `GET /v1/magpie/quotas`

**Purpose:** the flagship sensor set — per-provider subscription windows and balances.
**Auth:** none on loopback.

**Response 200** (`docs/probes/quotas.json`, 9,076 bytes, ~70 ms):

```json
{"data":[ …25 items… ],"object":"list"}
```

Item, `kind:"subscription"` (**VERIFIED**):

```json
{"provider":"grok","name":"Grok","kind":"subscription","user":"<redacted-email>",
 "plan":"Free plan",
 "windows":[{"name":"7 days","used":0,"remaining":100,
   "resetsAt":"2026-12-15T10:50:20.369Z",
   "holds":{"tokens":25804229,"cost":103.56,"baseCost":100.36,"priced":true,"used":63,
            "routed":{"calls":562,"tokens":16256664,"cacheRead":50765184,
                      "cost":65.24,"baseCost":63.22},
            "since":"2026-12-01T10:50:20.369Z","prevAt":"2026-12-03T17:19:22.24385+01:00"}}],
 "readAt":"2026-12-09T16:31:29.226626+01:00",
 "lastServedAt":"2026-12-09T14:53:45.245174Z"}
```

| Field | Type | Notes |
|---|---|---|
| `provider` | str | provider id; **not unique** — 9 `codex` entries exist (one per account) |
| `name` | str | display name |
| `kind` | str | `"subscription"` or `"balance"` |
| `plan` | str, optional | e.g. `"Free plan"` |
| `user` | str, optional | account email — **PII, redact in diagnostics** |
| `windows` | list | may be **empty** (`[]`) |
| `error` | str, optional | human explanation when a provider can't report (balance items) |
| `readAt` | str, optional | ISO with offset — when the gateway last read the provider |
| `lastServedAt` | str, optional | ISO UTC |
| `last` | bool, optional | `true` on the last item of a provider group |
| `resets` | any, optional | seen in the key union, not in the samples captured |
| `balance`, `balanceSplit` | any, optional | seen on `kind:"balance"` items in the key union |

Window keys (**VERIFIED** union): `name`, `used`, `remaining`, `resetsAt`, `display`,
`amount`, `limit`, `unit`, `aside`, `outlasts`, `runsOut`, `runsOutAt`, `holds`, `holdsWhy`.

* `used` / `remaining` are **percent-like numbers** (0…100), not the resource.
  `amount` / `limit` / `unit` carry the real numbers (`"5.6 / 100"` → `display`).
* `aside: true` marks a secondary window ("Extra credits", "deepseek tokens (est.)") —
  hide these by default, they are not the headline quota.
* `runsOutAt` + `runsOut` (days) + `outlasts` are projections, sometimes present.
* `holds` = the gateway's own usage bookkeeping for the window (tokens/cost/routed/since/prevAt).

`kind:"balance"` items (**VERIFIED**) have **no windows** and often an `error`:

```json
{"provider":"opencode-zen","name":"OpenCode Zen","kind":"balance","windows":[],
 "error":"OpenCode tells no API key its balance: … shown only in the OpenCode console …",
 "lastServedAt":"2026-12-08T16:05:37.673489Z"}
```

**This is the normal case, not a failure.** A sensor must render `unknown` + the `error`
text as an attribute rather than going unavailable.

Counts observed: 25 items — `grok`×1, `codex`×9, `copilot`×1, `kiro`×3,
`workbuddy-ai`×1, `opencode-zen-free`×1, `kilo-free-all`×1, `opencode-zen`×1,
`clinepass`×2, `openrouter`×5. Because `provider` repeats, **unique_id must not be
`{provider}`** — use `provider` + index, or `provider` + `user`/`plan`, and accept that
it can shift.

`?provider=grok` is **IGNORED** (still 25 items) — **VERIFIED**. Filter client-side.

**VERIFIED**

```bash
curl -s http://127.0.0.1:3425/v1/magpie/quotas -H 'Authorization: Bearer <MAGPIE_KEY>'
```

---

## 9. `GET /v1/magpie/usage`

**Purpose:** aggregate usage over a period — the "how much have I spent" sensors.
**Auth:** none on loopback.

**Response 200** (`docs/probes/usage.json`, **306,208 bytes**, ~70 ms at `30d`;
110 KB at `7d`). Top-level keys (**VERIFIED**, all present):

```
period, since, calls, errors, retried, canceled, input, output, cache_read,
cache_write, cache_unknown, cache_unknown_calls, reasoning, cost, unpriced, credits,
credited, timed, ttft_ms, decode_ms, decode_out, decode_n, rates, up_bytes, down_bytes,
up_calls, up_measured, up_system, up_tools, up_images, bucket, series, providerKeys,
sessions, sessionCount, agents, models, accounts, callerKeys, path, providers
```

| Field | Type | Meaning |
|---|---|---|
| `period` | str | **echo of the requested period**, e.g. `"30d"`, `"7d"`, `"all"` |
| `since` | str | ISO with offset, start of the window (`"2026-11-10T00:00:00-05:00"`) |
| `bucket` | str | `"day"` — the only value obtainable (`?bucket=hour` is ignored) |
| `calls`/`errors`/`retried`/`canceled` | int | request counters |
| `input`/`output`/`cache_read`/`cache_write`/`cache_unknown`/`reasoning` | int | token counters |
| `cost` | float | dollars; `unpriced` counts calls with no price |
| `credits`/`credited` | float/int | subscription-credit accounting |
| `timed`/`ttft_ms`/`decode_ms`/`decode_out`/`decode_n` | int | latency aggregates (totals + sample counts, not averages) |
| `rates` | obj | `{"s":{"<httpStatus>": count, …}}` histogram |
| `up_bytes`/`down_bytes`/`up_calls`/`up_measured`/`up_system`/`up_tools`/`up_images` | int | payload-size accounting |
| `series` | list | one entry per bucket (30 for `30d`, 7 for `7d`, 12 for `all`) |
| `sessions`, `sessionCount` | list/int | per-session rollup (351 sessions at `30d`) |
| `agents`, `models`, `accounts`, `providers`, `providerKeys`, `callerKeys` | list | grouped rollups |
| `path` | str | `"~/.config/magpie/usage.jsonl"` — internal, **never surface** |

`series` entry (**VERIFIED**):

```json
{"label":"Nov 10","time":"2026-11-10T00:00:00-05:00","calls":0,"errors":0,
 "input":0,"output":0,"cache_read":0,"cache_write":0,"reasoning":0,"cost":0,"unpriced":0,
 "timed":0,"ttft_ms":0,"decode_ms":0,"decode_out":0,"decode_n":0}
```

Rollup entries (`sessions`, `models`, `agents`, `accounts`, `providers`,
`providerKeys`, `callerKeys`) share one counter vocabulary:
`calls, errors, retried, canceled, input, output, cache_read, cache_write, reasoning,
cost, unpriced, credited, timed, ttft_ms, decode_ms, decode_out, decode_n, rates,
up_bytes, down_bytes, up_calls, up_measured, up_system, up_tools`
plus identifying keys — `sessions:{id,agent}`, `models:{id,provider,model,own{},name,sub,icon}`,
`agents:{id,last,name,icon}`, `accounts:{id,provider,account,name,sub,icon}`,
`providers:{id,provider,name,icon}`, `callerKeys:{id,callerKeyId,callerKeyName,name,icon}`,
`providerKeys:{id:"<provider>#<hash>",provider,providerKeyId,own{}}`.
`own{calls,tokens,cost}` = the gateway's own bookkeeping calls, not user traffic.

### 9.1 Query parameters — the important discovery

| Param | Accepted values | Status |
|---|---|---|
| `period` | `30d` (default), `7d`, `all` | **VERIFIED working** — `?period=7d` → `series` 7, 109,572 B; `?period=all` → `series` 12, `since` `2026-09-21` |
| `period` | `1d`, `2d`, `24h`, `1m`, `week`, `7D`, `90d`, `bogus` | **VERIFIED silently ignored** → falls back to `30d`, **HTTP 200, no error** |
| `days`, `range`, `from`, `limit` | anything | **VERIFIED ignored** — `?days=1` and `?range=7d` return a byte-identical body (same md5 `db5fae5b…`) |
| `bucket` | `hour` | **VERIFIED ignored** — `bucket` stays `"day"` |

**Builder rule:** send `?period=7d` / `?period=30d` / `?period=all` only. Never send
`days`/`range` — they look like they work (200 + a body) but return the wrong window.
Validate the echoed `period` if you want to be sure the gateway honoured it.

**Cost:** 306 KB and 70 ms per call at `30d`. Do not poll this on a short interval; see §11.

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/magpie/usage?period=7d' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/magpie/usage?period=bogus' -H 'Authorization: Bearer <MAGPIE_KEY>'  # 200, period echoed "30d"
```

---

## 10. `GET /v1/magpie/usage/requests`

**Purpose:** the per-request log — recent calls with model, status, latency, session.
**Auth:** none on loopback.

**Response 200** (`docs/probes/usage_requests.json`, **390,789 bytes**, **328 ms** —
the most expensive endpoint on the gateway). Top-level keys (**VERIFIED**):

```
callerKeys, period, rows, offset, total, bucket, series, by, calls, errors, retried,
canceled, input, output, cache_read, cache_write, cache_unknown, cache_unknown_calls,
reasoning, cost, unpriced, credits, credited, timed, ttft_ms, decode_ms, decode_out,
decode_n, floor_out, floor_ms, floor_n, rates, up_bytes, down_bytes, up_calls,
up_measured, up_system, up_tools, up_images, through, direct, reported, agents,
providers, purposes, accounts, speeds, provider_speeds, speed_min, big_write
```

| Field | Type | Notes |
|---|---|---|
| `rows` | list | the request log page |
| `total` | int | total rows in the period (12,686 at `30d`) |
| `offset` | int | echo, **clamped to `total`** (`?offset=99999` → `offset:12763`, `rows:[]`) |
| `period`, `bucket`, `series`, `by` | | same vocabulary as `/v1/magpie/usage` |
| `by` | obj | `{agent, callerKey, model, modelAt, provider}` — each a list of rollups; `modelAt` splits a model by account |
| `through`, `direct`, `reported` | obj | counter splits: `through{calls,errors,retried,canceled,input,output,cache_read,cache_write}`, `direct{calls,errors,input,output,cache_read,cache_write}`, `reported{…}` |
| `purposes` | list[str] | `["kind:api_detect","kind:auto_mode_check","kind:compact", …]` |
| `speeds` | list | `{model, requests, tps, tps_n, ttft_ms, name}` |
| `provider_speeds` | list | same shape per provider |
| `speed_min` | int | minimum sample count before a speed is reported (100) |
| `floor_out`, `floor_ms`, `floor_n` | int | prefill/token floor accounting |
| `big_write` | obj | `{n, route, at, model}` — largest single write |

`rows` entry (**VERIFIED**, 29 keys):

```json
{"route_id":1796802726451,"t":"2026-12-09T16:33:26.242426+01:00","agent":"opencode",
 "provider":"codex","host":"chatgpt.com as <redacted-email>","providerAccount":"<redacted-email>",
 "callerKeyId":"lan-…","callerKeyName":"Magpie","model":"gpt-5.6-terra",
 "req":"codex/gpt-5.6-terra","in":0,"out":0,"cache_read":0,"cache_write":0,
 "effort":"high","ms":1845,"status":502,
 "err":"<redacted-email>'s sign-in has expired — add the account again to use it",
 "ep":"/v1/responses","session":"ses_…","native_session":"ses_…","handed_on":true,
 "cost":0,"priced":false,"callerKeyLabel":"Magpie","agentName":"OpenCode","icon":"opencode",
 "providerName":"ChatGPT","access":"subscription","model_name":"GPT-5.6 Terra",
 "req_name":"GPT-5.6 Terra"}
```

| Key | Type | Notes |
|---|---|---|
| `route_id` | int | ms-resolution id; matches `/v1/magpie/route`'s `route.id` and `trace.ids` |
| `t` | str | ISO with offset |
| `agent` / `agentName` / `icon` | str | calling agent (`opencode`, `omp`, `claude`, …) |
| `provider` / `providerName` | str | provider id + display name |
| `host` / `providerAccount` | str | **PII** (emails) — redact |
| `model` / `req` / `model_name` / `req_name` | str | served model, requested model, display names |
| `in` / `out` / `cache_read` / `cache_write` | int | tokens |
| `effort` | str | reasoning level used |
| `ms` | int | duration |
| `status` | int | HTTP status (200, 502, …) |
| `err` | str | error text, present on failures |
| `ep` | str | **which gateway endpoint served it** — `"/v1/responses"`, `"/v1/chat/completions"` (**VERIFIED live**) |
| `session` / `native_session` | str | session ids |
| `handed_on` | bool | retried elsewhere |
| `cost` / `priced` | float/bool | cost accounting |
| `access` | str | `"subscription"` (vs API key) |

### 10.1 Pagination (**VERIFIED**)

| Param | Behaviour |
|---|---|
| `limit` | default **100**, max **500**. `?limit=2` → 2 rows. `?limit=100000` → 500. `?limit=abc`, `?limit=-1` → 100 (silently) |
| `offset` | honoured, clamped to `total` |
| `period` | same as `/v1/magpie/usage` (`?period=7d` → `total` 3,422) |
| `by`, `bucket` | **IGNORED** |

**Builder rule:** always send `limit` (say 20–50) and `offset`; never fetch the default
page just to show a count — `total` is on every response.

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/magpie/usage/requests?limit=2' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/magpie/usage/requests?offset=5&limit=2' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/magpie/usage/requests?period=7d&limit=3' -H 'Authorization: Bearer <MAGPIE_KEY>'
```

---

## 11. `GET /v1/magpie/route`

**Purpose:** "which model did a routing group actually pick for this session, and what
did it fall back from". Useful as a diagnostic attribute on the conversation entity.

**Auth:** none on loopback.

**Response 200, unknown/absent session** (`docs/probes/route_probe.json`, 41 bytes):

```json
{"route":null,"seq":0,"session":"probe"}
```

**Response 200, a real session** (`docs/probes/route_real.json`):

```json
{"route":{"id":1796802726463,"time":"2026-12-09T16:35:01.772712+01:00",
  "asked":"codex/gpt-5.6-terra","asked_effort":"high",
  "model":"codex/gpt-5.6-terra","effort":"high",
  "tries":[{"model":"codex/gpt-5.6-terra","effort":"high","done":true,"status":502,"fail":"other","ms":271},
           {"model":"codex/gpt-5.6-terra","effort":"high","done":true,"status":502,"fail":"other","ms":199},
           {"model":"codex/gpt-5.6-terra","effort":"high","done":true,"status":502,"fail":"other","ms":309}],
  "done":false},
 "seq":61893,"session":"ses_…"}
```

| Field | Type | Notes |
|---|---|---|
| `route` | obj \| null | **`null` is the normal answer** for an unknown session — not an error |
| `seq` | int | monotonically increasing gateway sequence; `0` when no route |
| `session` | str | echo of the requested session |
| `route.id` | int | matches `route_id` in `usage/requests` |
| `route.time` | str | ISO |
| `route.asked` / `route.asked_effort` | str | what was requested (may be a `group/…` or `auto/…`) |
| `route.model` / `route.effort` | str | what was actually served |
| `route.tries` | list | each attempt: `model`, `effort`, `done`(bool), `status`(int), `fail`(str), `ms`(int) |
| `route.done` | bool | `false` = still trying / gave up |

**Error 400** when the session is not named:

```json
{"error":{"code":null,"message":"name the session: ?session=<id> or the X-Magpie-Session header","param":null,"type":"invalid_request_error"}}
```

`X-Magpie-Session: <id>` works instead of `?session=` (**VERIFIED**). `?seq=` is accepted
and ignored (same body).

**Builder rule:** the integration has no session id of its own unless it sends one.
If you want route diagnostics, generate a per-conversation id and send it as
`X-Magpie-Session` on chat calls, then read it back here. Treat `route:null` as "no
data", never as an error.

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/magpie/route?session=probe' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/magpie/route' -H 'X-Magpie-Session: <id>' -H 'Authorization: Bearer <MAGPIE_KEY>'
```

---

## 12. `GET /v1/magpie/native/{provider}/{path}`

**Purpose:** raw passthrough to a provider's own API, for the paths magpie does not
normalise. **This is a GET/POST/anything proxy — the integration must not use it** for
anything the normalised endpoints cover, and must never use it to write to a provider.

**Auth:** none on loopback (the gateway supplies the provider credential).

**Path rules — VERIFIED by their own error.** `{path}` is the provider's own path
*after its host*, with **no leading slash**:

```json
GET /v1/magpie/native/nvidia -> 307 Location: /v1/magpie/native/nvidia/
GET /v1/magpie/native/nvidia/ -> 400
{"error":{"code":null,"message":"the path is the provider's own, after its host: one that is empty, starts with a slash, holds a backslash or names a URL is refused","param":null,"type":"invalid_request_error"}}
```

**Response 200:** the upstream body, passed through unchanged, with the upstream
`Content-Type` (**VERIFIED**):

```bash
curl -s 'http://127.0.0.1:3425/v1/magpie/native/nvidia/v1/models'
# {"object":"list","data":[{"id":"bigcode/starcoder2-15b","object":"model","created":735790403,"owned_by":"bigcode"}, …]}
```

**Error 404** for a provider that is not configured:

```json
{"error":{"code":null,"message":"magpie has no provider \"nope\" turned on","param":null,"type":"not_found_error"}}
```

An upstream 404 comes back as **404 with an empty `text/plain` body** (no JSON envelope) —
**VERIFIED**. So a client using this path must tolerate non-JSON bodies.

**VERIFIED**

```bash
curl -s 'http://127.0.0.1:3425/v1/magpie/native/nvidia/v1/models' -H 'Authorization: Bearer <MAGPIE_KEY>'
curl -s 'http://127.0.0.1:3425/v1/magpie/native/nope/models' -H 'Authorization: Bearer <MAGPIE_KEY>'   # 404
```

---

## 13. Other magpie GETs found via `GET /` (not required, **VERIFIED** present)

| Path | Returns | Use |
|---|---|---|
| `/v1/magpie/quotas/history` | `{"data":[{provider,user,lines:[{name,points:[{at,left,start,resetsAt}]}]}]}` | quota trend; `left` is a percentage |
| `/v1/magpie/accounts` | `{"data":[{provider,providerName,id,pin,kind:"key",label:"nvap…RAPl",on:true}]}` | which provider accounts exist. `label` is a **masked** key — never echo it, never treat it as a key |
| `/v1/magpie/statusline` | **plain text**, one line: `"grok <email> 7d 0% \| codex <email> 30d 95% \| …"` | a pre-formatted status string; **contains emails**, so avoid it in a UI |
| `/v1/magpie/trace` | `{"ids":[1796802726404, …]}` | recent route ids, for correlating with `usage/requests` |
| `/v1/magpie/mcp` | `{"servers":[{name,title,path}]}` | the MCP servers the gateway hosts (`/mcp/magpie/*`) |

---

## 14. What the integration should call, and how often

| Need | Endpoint | Cost observed |
|---|---|---|
| config-flow / health | `GET /api/hello` | 39 B, 5 ms |
| coordinator: models | `GET /v1/models?kind=chat` | 96 KB, 62 ms |
| coordinator: quotas | `GET /v1/magpie/quotas` | 9 KB, 70 ms |
| coordinator: usage | `GET /v1/magpie/usage?period=7d` | 110 KB, 76 ms |
| a "requests" sensor | `GET /v1/magpie/usage/requests?limit=20` | **308 KB, 328 ms** |
| route diagnostics | `GET /v1/magpie/route?session=…` | 41 B, 1.3 ms |

`/v1/magpie/usage/requests` returns its whole aggregate block regardless of `limit`, so
**it costs ~300 KB / 0.33 s even for one row**. Do not put it on the default scan
interval; fetch it on demand (button/service) or at a much longer interval than the rest.
`DEFAULT_SCAN_INTERVAL = 180` (OmniRoute's choice, `docs/probes/omniroute/const.py:44`)
is a sane starting point for hello+models+quotas, and is still 60× cheaper than one
`usage/requests` call per minute.

---

## 15. Error mapping the client should implement

| Observed | Raise |
|---|---|
| 401 / 403 (never seen on loopback — assumed for LAN/gateway mode) | `ConfigEntryAuthFailed` |
| connection refused / timeout | `ConfigEntryNotReady` at setup, `UpdateFailed` in the coordinator |
| 404 `type:"not_found_error"`, message `unknown model …` | a *user* error (bad model in options), not an auth or connectivity error |
| 400 `type:"invalid_request_error"` | programming error — log the message verbatim |
| 405 with `message:"POST /v1/responses"` | wrong method; treat as a bug |
| 5xx (incl. upstream 502) | `UpdateFailed` / `HomeAssistantError` with the provider's text |
| 200 with an empty list (`kind=rerank`) or `route:null` | **success**, not an error |

---

## 16. Reference patterns from FaserF/ha-omniroute

17 files in `docs/probes/omniroute/`, fetched 2026-12-09 from
`raw.githubusercontent.com/FaserF/ha-omniroute/main/custom_components/omniroute/`.
Patterns to borrow — every URL in our client stays a Magpie URL.

- **Client** (`client.py`): `OmniRouteClient(session, api_url, api_key, timeout=300)` holds the injected
  `aiohttp.ClientSession`. Tree `OmniRouteError(HomeAssistantError)` → `CannotConnect`, `InvalidAuth`, `ModelNotFoundError`.
  Headers add `User-Agent`, `Accept`, `Authorization: Bearer` only if a key exists; the URL is split once into
  `_v1_url`/`_root_url`. Calls run in `asyncio.timeout`; `401→InvalidAuth`, `404→ModelNotFoundError`, other non-200 →
  `CannotConnect`/`OmniRouteError` with `await resp.text()`, transport errors → `CannotConnect`.
- **Chat + tools** (`conversation.py`): messages `[system prompt, *history, user]`, loop `MAX_TOOL_ITERATIONS`: no `tool_calls`
  ⇒ `content` is the answer, else append the assistant message, run each call, append
  `{"role":"tool","tool_call_id","name","content"}`. Tools: `llm.LLMContext(...)` + `llm.async_get_api(hass, llm.LLM_API_ASSIST,
  ctx)`, run via `llm_api.async_call_tool(llm.ToolInput(id, tool_name, tool_args))`. Schema conversion uses
  **`probatio.to_openapi()` — a dependency we may not take** (`requirements: []`): use HA core helpers or hand-roll voluptuous →
  JSON Schema. History keeps 20 messages per `conversation_id`; returns
  `ConversationResult(IntentResponse.async_set_speech(text), id)`.
- **Streaming**: `async_chat_completion_stream` POSTs `stream:true`, iterates `resp.content` lines, strips `data: `, stops at
  `[DONE]`, yields JSON; `async_stream_conversation` yields the deltas. OmniRoute does **not** use HA's `ChatLog` for
  conversation — only `ai_task.py` does (`chat_log.async_add_delta_content_stream`), which our `ai_task` entity should copy.
- **Coordinator** (`coordinator.py`): `DataUpdateCoordinator[dict[str, Any]]`, `timedelta(seconds=DEFAULT_SCAN_INTERVAL)` = 180
  s; `_async_update_data` does health → models (cached `self.models` if only that call fails) → quotas, returning the flat dict
  `reachable, status, latency_ms, models_count, models, active_cascades, cascade_status, version, healthy, quotas, providers`;
  errors re-raise as `UpdateFailed`.
- **Config flow** (`config_flow.py`): a **single** `async_step_user` for `CONF_API_URL` + `CONF_API_KEY`,
  `async_set_unique_id(api_url.lower())` + `_abort_if_unique_id_configured()`, then a live `async_get_models()` probe with
  errors `invalid_auth`/`cannot_connect`/`unknown`; `async_step_reauth` reuses it; options = one `async_step_init` re-creating
  the entry, models from `coordinator.models` (fallback `["default"]`).
- **Entities** (`sensor.py`, `binary_sensor.py`): a `SensorEntityDescription` subclass with `value_fn`/`extra_fn` lambdas over
  the coordinator dict, one tuple, one class: `_attr_has_entity_name = True`, `_attr_unique_id =
  f"{entry.entry_id}_{description.key}"`, `_attr_device_info = get_device_info(entry, sw_version)` (a `helpers.py` fn; ours
  belongs in `entity.py`). `latency_ms` is `MEASUREMENT`/`ms`; `status` ships `entity_registry_enabled_default=False`.
  `PLATFORMS` = conversation, sensor, binary_sensor, button, tts, stt, select, switch, image, ai_task.

## 17. Probe inventory and how to reproduce

`docs/probes/` (raw bodies, unmodified except that emails/keys never appear in this doc):

| File | What |
|---|---|
| `root.json` | `GET /` index |
| `hello.json` | `/api/hello` |
| `models_all.json` (112 KB), `models_chat.json` (96 KB), `models_default.json` (139, proves the default), `models_text.json` (139 lines), `models_image.json`, `models_bogus.json` (400), `models_limit2.json`, `models_after.json` | `/v1/models` variants |
| `model_one_encoded.json`, `model_one_raw.json`, `bad_model.json` (404) | `/v1/models/{id}` |
| `quotas.json`, `quotas_history.json`, `quotas_badkey.json`, `quotas_noauth.json` | quotas |
| `usage.json`, `usage_days1.json`, `usage_range7d.json` | usage + the two ignored params |
| `usage_requests.json` | request log |
| `route_probe.json`, `route_real.json`, `route_no_session.json` (400) | route |
| `accounts.json`, `statusline.json`, `trace.json`, `mcp.json` | extras |
| `native_nvidia_root.txt`, `native_nvidia_v1models.json` | native proxy |
| `get__v1_*.json` | GET on every POST-only path (405/404 evidence) |
| `openapi.json`, `docs.json`, `health.json`, `bad_path.json` | the generic 404 body |
| `models_badkey.json`, `models_noauth.json`, `no_auth_hello.json` | auth evidence |
| `omniroute/*` | 17 reference files |

Reproduce (GET only):

```bash
B=http://127.0.0.1:3425; H='Authorization: Bearer <MAGPIE_KEY>'
for p in /api/hello '/v1/models?kind=all' '/v1/models?kind=chat' '/v1/models?format=text' \
         /v1/magpie/quotas '/v1/magpie/usage?period=7d' '/v1/magpie/usage/requests?limit=2' \
         '/v1/magpie/route?session=probe' /; do
  curl -s "$B$p" -H "$H" >/dev/null -w "%{http_code} %{size_download}B %{time_total}s  $p\n"
done
```

---

## 18. Open questions (what would move UNVERIFIED → VERIFIED)

1. **POST bodies** for chat/completions, responses, messages, generateContent, images,
   videos, embeddings, rerank, audio. One live POST each, captured with `-D headers`.
   Nothing else can settle these: there is no OpenAPI document.
2. **Streaming format** — `stream:true` on chat/completions: is it `data: {…}` +
   `data: [DONE]` (OpenAI) or does magpie wrap chunks? The binary's
   `"object":"chat.completion.chunk"` literal suggests plain OpenAI SSE.
3. **401/403** — needs a `--lan` gateway and a wrong key from another host.
4. **`/v1/magpie/quotas` `resets`/`balanceSplit`** — present in the key union but no
   sample was captured; re-probe when a provider reports them.
5. **`?period=` full vocabulary** — `7d`, `30d`, `all` are proven; `14d`, `90d` etc.
   fall back to `30d`, so the accepted set may be exactly those three. Check the echoed
   `period` before trusting a window.
6. **Video generation is asynchronous but has no documented poll path** — treat as out
   of scope.