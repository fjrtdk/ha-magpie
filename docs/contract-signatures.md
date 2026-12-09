# Shared API — generated signatures

Auto-generated from the shared modules (Phase 1). Do not edit by hand.

## const.py
```python
DOMAIN = 'magpie'
NAME = 'Magpie'
MANUFACTURER = 'Magpie'
DEFAULT_URL = 'http://127.0.0.1:3425'
DEFAULT_KEY = 'home-assistant'
DEFAULT_SCAN_INTERVAL = 60
MODELS_REFRESH_INTERVAL = 600
CONF_URL = 'url'
CONF_API_KEY = 'api_key'
CONF_CHAT_MODEL = 'chat_model'
CONF_ROUTING_GROUP = 'routing_group'
CONF_PROMPT = 'prompt'
CONF_TEMPERATURE = 'temperature'
CONF_TOP_P = 'top_p'
CONF_MAX_TOKENS = 'max_tokens'
CONF_LLM_HASS_API = 'llm_hass_api'
CONF_VISION_MODEL = 'vision_model'
CONF_IMAGE_MODEL = 'image_model'
CONF_EMBEDDING_MODEL = 'embedding_model'
CONF_TTS_MODEL = 'tts_model'
CONF_TTS_VOICE = 'tts_voice'
CONF_STT_MODEL = 'stt_model'
CONF_SCAN_INTERVAL = 'scan_interval'
CONF_ENABLE_USAGE = 'enable_usage'
DEFAULT_PROMPT = 'You are a helpful Home Assistant voice assistant. You have access to control smart home devices and can answer questions about their status. Be concise and natural in your responses. When controlling devices, confirm the action briefly. If you need clarification, ask the user clearly.'
PLATFORMS = [Platform.AI_TASK, Platform.BINARY_SENSOR, Platform.BUTTON, Platform.CONVERSATION, Platform.IMAGE, Platform.SELECT, Platform.SENSOR, Platform.STT, Platform.TTS]
def config_entry_value(entry, key: str, default=None)
def slug(value: str)
```

## client.py
```python
_LOGGER = logging.getLogger(__name__)
class MagpieError(HomeAssistantError):
class MagpieCannotConnect(MagpieError):
class MagpieInvalidAuth(MagpieError):
class MagpieModelNotFound(MagpieError):
class MagpieApiError(MagpieError):
    def __init__(self, message: str, status: int | None=None, code: str | None=None)
class MagpieModel():
    id: str
    display_name: str | None = None
    magpie_label: str | None = None
    kind: str | None = None
    owned_by: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    tool_call: bool = False
    reasoning: bool = False
    reasoning_levels: list[str] | None = None
    input_modalities: list[str] | None = None
    output_modalities: list[str] | None = None
    pricing: dict | None = None
    free: bool = False
    raw: dict | None = None
    def from_payload(cls, payload: dict)
    def is_chat(self)
    def is_routing_group(self)
    def supports_vision(self)
    def supports_tools(self)
class MagpieClient():
    def __init__(self, hass: HomeAssistant, url: str, api_key: str | None=None, *, session: aiohttp.ClientSession | None=None, timeout: int=300)
    async def _get_session(self)
    async def _request(self, method: str, endpoint: str, *, json_data: dict | None=None, data: Any | None=None, timeout: int | None=None, stream: bool=False, extra_headers: dict | None=None)
    async def async_hello(self)
    async def async_get_models(self, kind: str | None=None)
    async def async_get_model_ids(self, kind: str | None=None)
    async def async_get_model(self, model_id: str)
    async def async_chat_completion(self, *, model: str, messages: list[dict], temperature: float | None=None, top_p: float | None=None, max_tokens: int | None=None, tools: list[dict] | None=None, tool_choice: str | dict | None=None, stream: bool=False, extra: dict | None=None)
    async def async_chat_completion_stream(self, *, model: str, messages: list[dict], temperature: float | None=None, top_p: float | None=None, max_tokens: int | None=None, tools: list[dict] | None=None, tool_choice: str | dict | None=None, extra: dict | None=None)
    async def async_responses(self, payload: dict)
    async def async_messages(self, payload: dict)
    async def async_count_tokens(self, payload: dict)
    async def async_generate_content(self, model: str, payload: dict)
    async def async_generate_image(self, *, prompt: str, model: str | None=None, size: str | None=None, n: int=1, response_format: str='b64_json')
    async def async_generate_video(self, payload: dict)
    async def async_embeddings(self, *, input: str | list[str], model: str)
    async def async_rerank(self, payload: dict)
    async def async_speech(self, *, text: str, model: str, voice: str | None=None, response_format: str='mp3', speed: float | None=None)
    async def async_transcription(self, *, data: bytes, filename: str, model: str, language: str | None=None)
    async def async_quotas(self)
    async def async_usage(self, period: str='7d')
    async def async_usage_requests(self, limit: int=20)
    async def async_route(self, session: str)
    async def async_native(self, provider: str, path: str, *, method: str='GET', json_data: dict | None=None)
    async def async_ping(self)
```

## coordinator.py
```python
_LOGGER = logging.getLogger(__name__)
class QuotaWindow():
    key: str
    provider: str
    plan: str | None = None
    account: str | None = None
    name: str = ''
    used: float | None = None
    remaining: float | None = None
    limit: float | None = None
    unit: str | None = None
    display: str | None = None
    resets_at: datetime | None = None
    aside: bool = False
    error: str | None = None
class MagpieData():
    reachable: bool = False
    latency_ms: float | None = None
    version: str | None = None
    models: list[MagpieModel] = field(default_factory=list)
    chat_models: list[str] = field(default_factory=list)
    routing_groups: list[str] = field(default_factory=list)
    quotas: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    providers: dict = field(default_factory=dict)
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
class MagpieCoordinator(DataUpdateCoordinator[MagpieData]):
    def __init__(self, hass: HomeAssistant, entry, client: MagpieClient)
    async def _async_update_data(self)
    async def _async_update_models(self, data: MagpieData)
    async def async_refresh_models(self)
    def chat_model_ids(self)
    def routing_group_ids(self)
    def quota_windows(self)
    def provider_limits(self)
```

## entity.py
```python
class MagpieEntity(CoordinatorEntity[MagpieCoordinator]):
    def __init__(self, coordinator: MagpieCoordinator, entry)
    def device_info(self)
    def available(self)
    def unique_id(self, *parts: str)
```

## __init__.py
```python
_LOGGER = logging.getLogger(__name__)
async def async_setup_entry(hass: HomeAssistant, entry: MagpieConfigEntry)
async def async_unload_entry(hass: HomeAssistant, entry: MagpieConfigEntry)
async def _async_update_listener(hass: HomeAssistant, entry: MagpieConfigEntry)
```
