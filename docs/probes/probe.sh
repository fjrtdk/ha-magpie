#!/bin/sh
# Re-runs every Phase 0 probe against a live magpie gateway. GET only.
# Writes raw bodies into this directory (docs/probes/). Safe to run repeatedly.
set -eu
B=${MAGPIE_URL:-http://127.0.0.1:3425}
H="Authorization: Bearer ${MAGPIE_KEY:-home-assistant}"
cd "$(dirname "$0")"

p() { # p <file> <path>
  code=$(curl -sS -m 20 -o "$1" -w '%{http_code}' "$B$2" -H "$H")
  printf '%s %s %s\n' "$code" "$(wc -c < "$1" | tr -d ' ')B" "$2"
}

p hello.json            /api/hello
p root.json             /
p models_all.json       '/v1/models?kind=all'
p models_chat.json      '/v1/models?kind=chat'
p models_default.json   /v1/models
p models_text.json      '/v1/models?format=text'
p models_image.json     '/v1/models?kind=image'
p models_bogus.json     '/v1/models?kind=bogus'
p model_one_encoded.json '/v1/models/auto%2Fdeepseek-v4.1-flash'
p bad_model.json        /v1/models/definitely-not-a-model
p quotas.json           /v1/magpie/quotas
p quotas_history.json   /v1/magpie/quotas/history
p accounts.json         /v1/magpie/accounts
p usage.json            /v1/magpie/usage
p usage_7d.json         '/v1/magpie/usage?period=7d'
p usage_requests.json   '/v1/magpie/usage/requests'   # default page = 100 rows
p route_probe.json      '/v1/magpie/route?session=probe'
p route_no_session.json /v1/magpie/route
p native_nvidia_v1models.json /v1/magpie/native/nvidia/v1/models
p statusline.json       /v1/magpie/statusline
p trace.json            /v1/magpie/trace
p mcp.json              /v1/magpie/mcp
p openapi.json          /openapi.json
p health.json           /v1/magpie/health
# GET on POST-only paths: proves 405 (/v1/responses) vs generic 404 (the rest)
for path in /v1/chat/completions /v1/responses /v1/messages /v1/messages/count_tokens \
            /v1beta/models/gemini-3.8-flash:generateContent /v1/images/generations \
            /v1/videos /v1/embeddings /v1/rerank /v1/audio/speech /v1/audio/transcriptions; do
  f="get_$(printf '%s' "$path" | tr -c 'a-zA-Z0-9' '_').json"
  p "$f" "$path"
done