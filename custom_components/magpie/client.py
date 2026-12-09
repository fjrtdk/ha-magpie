"""HTTP client for the Magpie gateway."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator
from urllib.parse import quote

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

_LOGGER = logging.getLogger(__name__)


class MagpieError(HomeAssistantError):
    """Base exception for Magpie client errors."""

    pass


class MagpieCannotConnect(MagpieError):
    """Cannot connect to the Magpie gateway."""

    pass


class MagpieInvalidAuth(MagpieError):
    """Invalid authentication."""

    pass


class MagpieModelNotFound(MagpieError):
    """Model not found."""

    pass


class MagpieApiError(MagpieError):
    """Gateway API error with status code and error code."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        """Initialize API error."""
        super().__init__(message)
        self.status = status
        self.code = code


def _normalize_marker(value: Any) -> str:
    """Casefold a label-ish value and collapse `_`/`-`/whitespace runs to one space."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\s_\-]+", " ", value.casefold()).strip()


def _model_label(payload: dict) -> str | None:
    """Return the gateway's label for a model, tolerating field variants."""
    nested = payload.get("magpie")
    candidates = (
        payload.get("magpie_label"),
        payload.get("magpieLabel"),
        nested.get("label") if isinstance(nested, dict) else None,
        payload.get("label"),
    )
    for candidate in candidates:
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _truthy(value: Any) -> bool:
    """Return True for a real boolean true or the strings "true"/"yes"/"1"."""
    if isinstance(value, str):
        return value.strip().casefold() in ("true", "yes", "1")
    return value is True


_GROUP_KINDS = ("routing group", "group")
_ROUTING_GROUP_LABEL = re.compile(r"\brouting group\b")


@dataclass
class MagpieModel:
    """Represents a model from the Magpie gateway."""

    id: str
    display_name: str | None = None
    magpie_label: str | None = None  # e.g. "Claude Sonnet · routing group"
    kind: str | None = None  # absent for chat; present for image, video, etc.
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

    @classmethod
    def from_payload(cls, payload: dict) -> MagpieModel:
        """Create a model instance from API response."""
        modalities = payload.get("modalities")
        if not isinstance(modalities, dict):
            modalities = {}
        reasoning_levels = payload.get("reasoning_levels") or []

        return cls(
            id=str(payload.get("id") or ""),
            display_name=payload.get("display_name"),
            magpie_label=_model_label(payload),
            kind=payload.get("kind"),
            owned_by=payload.get("owned_by"),
            context_window=payload.get("context_window"),
            max_output_tokens=payload.get("max_output_tokens"),
            tool_call=payload.get("tool_call", False),
            reasoning=payload.get("reasoning", False),
            reasoning_levels=reasoning_levels,
            input_modalities=modalities.get("input", []),
            output_modalities=modalities.get("output", []),
            pricing=payload.get("pricing"),
            free=payload.get("free", False),
            raw=payload,
        )

    @property
    def is_chat(self) -> bool:
        """Check if this is a chat model.

        Chat models carry no `kind` key at all; `kind: "chat"` (or an empty
        kind) is accepted too so a gateway that starts spelling it out does not
        make every chat model and routing group vanish. Routing groups are
        always usable as chat targets.
        """
        kind = _normalize_marker(self.kind)
        return kind in ("", "chat") or self.is_routing_group

    @property
    def is_routing_group(self) -> bool:
        """Check if this entry is a routing group.

        Magpie labels a group "<name> · routing group" and ids it `group/<name>`
        (some groups are `auto/<name>`, so the label is the main signal). Any
        one of these marks a group: the label (any casing, `_`/`-` variants,
        top-level or nested under `magpie`), a `group/` id prefix, an explicit
        boolean flag, or a group `kind`/`type`. A non-chat kind (image,
        embedding, ...) is never a group.
        """
        raw = self.raw if isinstance(self.raw, dict) else {}
        kind = _normalize_marker(self.kind)
        if kind in _GROUP_KINDS or _normalize_marker(raw.get("type")) in _GROUP_KINDS:
            return True
        if kind not in ("", "chat"):
            return False
        if _ROUTING_GROUP_LABEL.search(_normalize_marker(self.magpie_label)):
            return True
        if self.id.casefold().startswith("group/"):
            return True
        return _truthy(raw.get("routing_group")) or _truthy(raw.get("is_routing_group"))

    @property
    def supports_vision(self) -> bool:
        """Check if the model supports image input."""
        return "image" in (self.input_modalities or [])

    @property
    def supports_tools(self) -> bool:
        """Check if the model supports tool calls."""
        return self.tool_call


def _model_items(data: Any) -> list:
    """Return the model list from a `/v1/models` body.

    Accepts the OpenAI-style envelope (`data`), a few common variants and a
    bare list. A body that is none of these raises instead of reading as "no
    models", which would silently show 0 models and 0 routing groups.
    """
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "models", "items", "result"):
            items = data.get(key)
            if isinstance(items, list):
                return items
    raise MagpieApiError("Unexpected /v1/models response (no model list found)")


class MagpieClient:
    """HTTP client for Magpie gateway."""

    def __init__(
        self,
        hass: HomeAssistant,
        url: str,
        api_key: str | None = None,
        *,
        session: aiohttp.ClientSession | None = None,
        timeout: int = 300,
    ):
        """Initialize the client.
        
        Args:
            hass: Home Assistant instance
            url: Gateway URL (trailing / will be stripped)
            api_key: Optional API key for authentication
            session: Optional aiohttp session (uses HA's default if None)
            timeout: Request timeout in seconds (default 300 for chat, 60 for telemetry)
        """
        self.hass = hass
        self.url = url.rstrip("/")
        self.api_key = api_key
        self._session = session
        self._timeout = timeout

    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create the aiohttp session."""
        if self._session is None:
            self._session = async_get_clientsession(self.hass)
        return self._session

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        json_data: dict | None = None,
        data: Any | None = None,
        timeout: int | None = None,
        stream: bool = False,
        extra_headers: dict | None = None,
    ) -> Any:
        """Make an HTTP request to the gateway.
        
        Args:
            method: HTTP method (GET, POST, etc.)
            endpoint: API endpoint path
            json_data: JSON body for POST requests
            data: Raw data body
            timeout: Request timeout (defaults to self._timeout)
            stream: Whether to stream the response
            extra_headers: Additional headers
            
        Returns:
            Parsed JSON response or raw response object
            
        Raises:
            MagpieCannotConnect: Connection error
            MagpieInvalidAuth: 401/403 error
            MagpieModelNotFound: 404 not_found_error for models
            MagpieApiError: Other API errors
        """
        if timeout is None:
            timeout = self._timeout

        session = await self._get_session()
        url = f"{self.url}{endpoint}"
        headers = {
            "Accept": "application/json",
            **(extra_headers or {}),
        }

        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with asyncio.timeout(timeout):
                async with session.request(
                    method,
                    url,
                    json=json_data,
                    data=data,
                    headers=headers,
                ) as resp:
                    if stream and method == "GET":
                        return resp

                    text = await resp.text()

                    if resp.status == 200:
                        # Parse the body we already read: resp.json() refuses a
                        # reverse proxy's text/plain or missing content type.
                        try:
                            return {"json": json.loads(text)}
                        except ValueError:
                            return {"text": text}

                    # Error handling
                    if resp.status in (401, 403):
                        raise MagpieInvalidAuth(f"Authentication failed: {resp.status}")

                    if resp.status == 404:
                        try:
                            error_data = json.loads(text)
                            if (
                                error_data.get("error", {}).get("type")
                                == "not_found_error"
                            ):
                                if "unknown model" in error_data.get("error", {}).get(
                                    "message", ""
                                ):
                                    raise MagpieModelNotFound(
                                        error_data["error"]["message"]
                                    )
                        except (ValueError, KeyError):
                            pass
                        raise MagpieApiError(text, status=resp.status)

                    if resp.status >= 400:
                        try:
                            error_data = json.loads(text)
                            code = error_data.get("error", {}).get("code")
                            message = error_data.get("error", {}).get("message", text)
                            raise MagpieApiError(message, status=resp.status, code=code)
                        except (ValueError, KeyError):
                            raise MagpieApiError(text, status=resp.status)

                    return {"json": json.loads(text)}

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            # Callers decide how loud an outage is: the coordinator raises
            # UpdateFailed (HA logs it once) and the config flow shows a form error.
            _LOGGER.debug("Connection error: %s", e)
            raise MagpieCannotConnect(str(e)) from e

    async def async_hello(self) -> dict:
        """Get gateway hello (liveness + version)."""
        response = await self._request("GET", "/api/hello", timeout=10)
        return response.get("json", response)

    async def async_get_models(self, kind: str | None = None) -> list[MagpieModel]:
        """Get available models.
        
        Args:
            kind: Optional kind filter (chat, image, video, embedding, rerank, speech, transcription, all)
            
        Returns:
            List of MagpieModel instances
        """
        endpoint = "/v1/models"
        params = ""
        if kind:
            params = f"?kind={kind}"

        response = await self._request("GET", f"{endpoint}{params}", timeout=60)
        data = response.get("json", response)
        return [
            MagpieModel.from_payload(item)
            for item in _model_items(data)
            if isinstance(item, dict) and item.get("id")
        ]

    async def async_get_model_ids(self, kind: str | None = None) -> list[str]:
        """Get model IDs only (text format, more efficient).
        
        Args:
            kind: Optional kind filter
            
        Returns:
            List of model IDs (bare strings, one per line)
        """
        endpoint = "/v1/models"
        params = "?format=text"
        if kind:
            params += f"&kind={kind}"

        response = await self._request("GET", f"{endpoint}{params}", timeout=60)
        text = response.get("text", response)
        if isinstance(text, str):
            return [line.strip() for line in text.strip().split("\n") if line.strip()]
        return []

    async def async_get_model(self, model_id: str) -> MagpieModel:
        """Get a single model by ID.
        
        Args:
            model_id: Model ID (will be URL encoded)
            
        Raises:
            MagpieModelNotFound: If model doesn't exist
        """
        encoded_id = quote(model_id, safe="")
        response = await self._request("GET", f"/v1/models/{encoded_id}", timeout=10)
        data = response.get("json", response)
        return MagpieModel.from_payload(data)

    async def async_chat_completion(
        self,
        *,
        model: str,
        messages: list[dict],
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
        stream: bool = False,
        extra: dict | None = None,
    ) -> dict:
        """Make a chat completion request.
        
        Args:
            model: Model ID
            messages: Message history
            temperature: Sampling temperature
            top_p: Top-p sampling
            max_tokens: Maximum output tokens
            tools: Optional tools list
            tool_choice: Tool selection mode
            stream: Enable streaming (returns SSE)
            extra: Extra parameters to merge into request
            
        Returns:
            Chat completion response
        """
        payload = {
            "model": model,
            "messages": messages,
        }

        if temperature is not None:
            payload["temperature"] = temperature
        if top_p is not None:
            payload["top_p"] = top_p
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
        if tool_choice:
            payload["tool_choice"] = tool_choice
        if stream:
            payload["stream"] = True
        if extra:
            payload.update(extra)

        response = await self._request(
            "POST",
            "/v1/chat/completions",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_chat_completion_stream(
        self,
        *,
        model: str,
        messages: list[dict],
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict] | None = None,
        tool_choice: str | dict | None = None,
        extra: dict | None = None,
    ) -> AsyncIterator[dict]:
        """Stream a chat completion request (SSE).
        
        Args:
            model: Model ID
            messages: Message history
            temperature: Sampling temperature
            top_p: Top-p sampling
            max_tokens: Maximum output tokens
            tools: Optional tools list
            tool_choice: Tool selection mode
            extra: Extra parameters
            
        Yields:
            JSON chunk dicts from the SSE stream
        """
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
        }

        if temperature is not None:
            payload["temperature"] = temperature
        if top_p is not None:
            payload["top_p"] = top_p
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = tools
        if tool_choice:
            payload["tool_choice"] = tool_choice
        if extra:
            payload.update(extra)

        session = await self._get_session()
        url = f"{self.url}/v1/chat/completions"
        headers = {"Accept": "application/json"}

        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with asyncio.timeout(300):
                async with session.post(
                    url,
                    json=payload,
                    headers=headers,
                ) as resp:
                    if resp.status != 200:
                        text = await resp.text()
                        raise MagpieApiError(text, status=resp.status)

                    async for line in resp.content:
                        line = line.decode("utf-8").strip()
                        if line.startswith("data: "):
                            data_str = line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                yield {"json": json.loads(data_str)}
                            except json.JSONDecodeError:
                                pass

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise MagpieCannotConnect(str(e)) from e

    async def async_responses(self, payload: dict) -> dict:
        """Call /v1/responses endpoint."""
        response = await self._request(
            "POST",
            "/v1/responses",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_messages(self, payload: dict) -> dict:
        """Call /v1/messages endpoint."""
        response = await self._request(
            "POST",
            "/v1/messages",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_count_tokens(self, payload: dict) -> dict:
        """Count tokens for a payload."""
        response = await self._request(
            "POST",
            "/v1/messages/count_tokens",
            json_data=payload,
            timeout=60,
        )
        return response.get("json", response)

    async def async_generate_content(self, model: str, payload: dict) -> dict:
        """Call /v1beta/models/{model}:generateContent endpoint."""
        response = await self._request(
            "POST",
            f"/v1beta/models/{quote(model, safe='')}:generateContent",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_generate_image(
        self,
        *,
        prompt: str,
        model: str | None = None,
        size: str | None = None,
        n: int = 1,
        response_format: str = "b64_json",
    ) -> dict:
        """Generate an image.
        
        Args:
            prompt: Image description
            model: Image model ID
            size: Image size (e.g. "1024x1024")
            n: Number of images
            response_format: "b64_json" or "url"
            
        Returns:
            Generation response
        """
        payload = {
            "prompt": prompt,
            "n": n,
            "response_format": response_format,
        }
        if model:
            payload["model"] = model
        if size:
            payload["size"] = size

        response = await self._request(
            "POST",
            "/v1/images/generations",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_generate_video(self, payload: dict) -> dict:
        """Generate a video."""
        response = await self._request(
            "POST",
            "/v1/videos",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_embeddings(self, *, input: str | list[str], model: str) -> dict:
        """Generate embeddings.
        
        Args:
            input: Text or list of texts
            model: Embedding model ID
            
        Returns:
            Embeddings response
        """
        payload = {
            "model": model,
            "input": input,
        }
        response = await self._request(
            "POST",
            "/v1/embeddings",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_rerank(self, payload: dict) -> dict:
        """Call /v1/rerank endpoint."""
        response = await self._request(
            "POST",
            "/v1/rerank",
            json_data=payload,
            timeout=300,
        )
        return response.get("json", response)

    async def async_speech(
        self,
        *,
        text: str,
        model: str,
        voice: str | None = None,
        response_format: str = "mp3",
        speed: float | None = None,
    ) -> bytes:
        """Generate speech (TTS).
        
        Args:
            text: Text to speak
            model: TTS model ID
            voice: Voice name
            response_format: Audio format (mp3, opus, aac, flac, wav, pcm)
            speed: Speech speed
            
        Returns:
            Audio bytes
        """
        payload = {
            "model": model,
            "input": text,
            "response_format": response_format,
        }
        if voice:
            payload["voice"] = voice
        if speed is not None:
            payload["speed"] = speed

        session = await self._get_session()
        url = f"{self.url}/v1/audio/speech"
        headers = {}

        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with asyncio.timeout(300):
                async with session.post(
                    url,
                    json=payload,
                    headers=headers,
                ) as resp:
                    if resp.status != 200:
                        text = await resp.text()
                        raise MagpieApiError(text, status=resp.status)

                    return await resp.read()

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise MagpieCannotConnect(str(e)) from e

    async def async_transcription(
        self,
        *,
        data: bytes,
        filename: str,
        model: str,
        language: str | None = None,
    ) -> dict:
        """Transcribe audio (STT).
        
        Args:
            data: Audio bytes
            filename: Filename for the audio
            model: STT model ID
            language: Optional language hint
            
        Returns:
            Transcription response
        """
        from aiohttp import FormData

        form = FormData()
        form.add_field("file", data, filename=filename)
        form.add_field("model", model)
        if language:
            form.add_field("language", language)

        session = await self._get_session()
        url = f"{self.url}/v1/audio/transcriptions"
        headers = {}

        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with asyncio.timeout(300):
                async with session.post(
                    url,
                    data=form,
                    headers=headers,
                ) as resp:
                    if resp.status != 200:
                        text = await resp.text()
                        raise MagpieApiError(text, status=resp.status)

                    return await resp.json()

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise MagpieCannotConnect(str(e)) from e

    async def async_quotas(self) -> dict:
        """Get subscription quotas and balances."""
        response = await self._request("GET", "/v1/magpie/quotas", timeout=60)
        return response.get("json", response)

    async def async_usage(self, period: str = "7d") -> dict:
        """Get usage statistics.
        
        Args:
            period: Time period (7d, 30d, all)
            
        Returns:
            Usage statistics
        """
        if period not in ("7d", "30d", "all"):
            period = "7d"

        response = await self._request(
            "GET",
            f"/v1/magpie/usage?period={period}",
            timeout=60,
        )
        return response.get("json", response)

    async def async_usage_requests(self, limit: int = 20) -> dict:
        """Get recent requests log.
        
        Args:
            limit: Max results (clamped to 500)
            
        Returns:
            Requests log
        """
        limit = min(limit, 500)
        response = await self._request(
            "GET",
            f"/v1/magpie/usage/requests?limit={limit}",
            timeout=300,
        )
        return response.get("json", response)

    async def async_route(self, session: str) -> dict:
        """Get routing information for a session.

        The session is required: a request without ?session= answers 400
        ("name the session"), while an unknown session answers
        {"route": null}, which is a success rather than an error.

        Args:
            session: Session ID (required)

        Returns:
            Route information
        """
        response = await self._request(
            "GET",
            f"/v1/magpie/route?session={quote(session, safe='')}",
            timeout=10,
        )
        return response.get("json", response)

    async def async_native(
        self,
        provider: str,
        path: str,
        *,
        method: str = "GET",
        json_data: dict | None = None,
    ) -> Any:
        """Call a native provider endpoint (passthrough).
        
        Args:
            provider: Provider name
            path: Path after the provider (no leading slash)
            method: HTTP method
            json_data: Optional JSON body
            
        Returns:
            Parsed response or raw data
        """
        response = await self._request(
            method,
            f"/v1/magpie/native/{provider}/{path}",
            json_data=json_data,
            timeout=300,
        )
        return response.get("json", response.get("text", response))

    async def async_ping(self) -> float:
        """Ping the gateway and return latency in milliseconds."""
        start = time.monotonic()
        await self.async_hello()
        elapsed = time.monotonic() - start
        return elapsed * 1000
