"""Conversation agent for the Magpie integration.

Talks to the gateway's OpenAI-compatible ``POST /v1/chat/completions`` endpoint
(see docs/magpie-api.md section 7.1) and exposes Home Assistant's Assist tools
to the model through ``homeassistant.helpers.llm``.
"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Any, Literal

from voluptuous_openapi import convert

from homeassistant.components import conversation
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.helpers.chat_session import async_get_chat_session
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.json import json_dumps
from homeassistant.helpers.template import Template, TemplateError
from homeassistant.util import dt as dt_util

from .const import (
    LLM_HASS_API_ASSIST,
    LLM_HASS_API_NONE,

    CONF_CHAT_MODEL,
    CONF_LLM_HASS_API,
    CONF_MAX_TOKENS,
    CONF_PROMPT,
    CONF_ROUTING_GROUP,
    CONF_TEMPERATURE,
    CONF_TOP_P,
    DEFAULT_PROMPT,
    DOMAIN,
    config_entry_value,
)
from .entity import MagpieEntity

_LOGGER = logging.getLogger(__name__)

# Maximum number of back and forth with the LLM to generate a response.
MAX_TOOL_ITERATIONS = 10

# Errors a streaming request can raise that are worth retrying without streaming.
_STREAM_FALLBACK_ERRORS = (
    HomeAssistantError,
    OSError,
    TimeoutError,
    ValueError,
    KeyError,
    TypeError,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Magpie conversation agent."""
    async_add_entities([MagpieConversationEntity(entry.runtime_data, entry)])


def _format_tool(
    tool: llm.Tool, custom_serializer: Callable[[Any], Any] | None
) -> dict[str, Any]:
    """Format a Home Assistant tool as an OpenAI function schema."""
    tool_spec: dict[str, Any] = {
        "name": tool.name,
        "parameters": convert(tool.parameters, custom_serializer=custom_serializer),
    }
    if tool.description:
        tool_spec["description"] = tool.description
    return {"type": "function", "function": tool_spec}


def _decode_tool_arguments(arguments: Any) -> dict[str, Any]:
    """Decode the ``arguments`` string of an OpenAI tool call."""
    if isinstance(arguments, dict):
        return arguments
    if not arguments:
        return {}
    try:
        decoded = json.loads(arguments)
    except (json.JSONDecodeError, TypeError):
        _LOGGER.warning("Could not decode tool arguments: %s", arguments)
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _convert_content(content: conversation.Content) -> dict[str, Any] | None:
    """Convert chat log content to an OpenAI chat message."""
    if isinstance(content, conversation.ToolResultContent):
        return {
            "role": "tool",
            "tool_call_id": content.tool_call_id,
            "content": json_dumps(content.tool_result),
        }

    if isinstance(content, conversation.AssistantContent):
        message: dict[str, Any] = {
            "role": "assistant",
            "content": content.content,
        }
        if content.tool_calls:
            message["tool_calls"] = [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.tool_name,
                        "arguments": json_dumps(tool_call.tool_args),
                    },
                }
                for tool_call in content.tool_calls
            ]
        return message

    if isinstance(content, conversation.SystemContent):
        if not content.content:
            return None
        return {"role": "system", "content": content.content}

    if isinstance(content, conversation.UserContent):
        if not content.content:
            return None
        return {"role": "user", "content": content.content}

    _LOGGER.debug("Dropping unsupported chat log content: %s", type(content))
    return None


def _convert_chat_log(chat_log: conversation.ChatLog) -> list[dict[str, Any]]:
    """Convert the whole chat log to a list of OpenAI chat messages."""
    return [
        message
        for content in chat_log.content
        if (message := _convert_content(content)) is not None
    ]


async def _transform_completion(
    response: dict[str, Any],
) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
    """Turn a non-streamed chat completion into a single chat log delta."""
    choices = (response or {}).get("choices") or []
    if not choices:
        raise HomeAssistantError("Magpie returned an empty completion")

    message = choices[0].get("message") or {}
    delta: conversation.AssistantContentDeltaDict = {
        "role": "assistant",
        "content": message.get("content") or "",
    }

    tool_calls: list[llm.ToolInput] = []
    for tool_call in message.get("tool_calls") or []:
        function = tool_call.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        tool_input = llm.ToolInput(
            tool_name=name,
            tool_args=_decode_tool_arguments(function.get("arguments")),
        )
        if tool_call_id := tool_call.get("id"):
            tool_input.id = tool_call_id
        tool_calls.append(tool_input)

    if tool_calls:
        delta["tool_calls"] = tool_calls

    yield delta


async def _transform_stream(
    chunks: AsyncIterator[dict[str, Any]],
) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
    """Turn OpenAI SSE chunks into chat log deltas.

    Tool call arguments arrive fragmented across chunks, so they are buffered
    per ``index`` and emitted once the model reports a ``finish_reason``.
    """
    new_message = True
    pending: dict[int, dict[str, Any]] = {}

    def _flush_tool_calls() -> list[llm.ToolInput] | None:
        if not pending:
            return None
        tool_inputs: list[llm.ToolInput] = []
        for index in sorted(pending):
            slot = pending[index]
            if not slot["name"]:
                continue
            tool_input = llm.ToolInput(
                tool_name=slot["name"],
                tool_args=_decode_tool_arguments(slot["arguments"]),
            )
            if slot["id"]:
                tool_input.id = slot["id"]
            tool_inputs.append(tool_input)
        pending.clear()
        return tool_inputs or None

    async for chunk in chunks:
        payload = chunk.get("json", chunk) if isinstance(chunk, dict) else chunk
        if not isinstance(payload, dict):
            continue

        for choice in payload.get("choices") or []:
            delta = choice.get("delta") or choice.get("message") or {}
            out: conversation.AssistantContentDeltaDict = {}

            if new_message:
                new_message = False
                out["role"] = "assistant"

            if (content := delta.get("content")) is not None:
                out["content"] = content
            if (reasoning := delta.get("reasoning_content")) is not None:
                out["thinking_content"] = reasoning

            for tool_call in delta.get("tool_calls") or []:
                slot = pending.setdefault(
                    tool_call.get("index", 0),
                    {"id": None, "name": "", "arguments": ""},
                )
                if tool_call_id := tool_call.get("id"):
                    slot["id"] = tool_call_id
                function = tool_call.get("function") or {}
                if name := function.get("name"):
                    slot["name"] += name
                if arguments := function.get("arguments"):
                    slot["arguments"] += arguments

            if choice.get("finish_reason"):
                if tool_inputs := _flush_tool_calls():
                    out["tool_calls"] = tool_inputs
                new_message = True

            if out:
                yield out

    if tool_inputs := _flush_tool_calls():
        yield {"role": "assistant", "tool_calls": tool_inputs}


def _as_float(value: Any) -> float | None:
    """Coerce an option value to float, tolerating strings from the UI."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        _LOGGER.warning("Ignoring invalid float option: %s", value)
        return None


def _as_int(value: Any) -> int | None:
    """Coerce an option value to int, tolerating strings from the UI."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        _LOGGER.warning("Ignoring invalid integer option: %s", value)
        return None


class MagpieConversationEntity(MagpieEntity, conversation.ConversationEntity):
    """Magpie conversation agent."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "chat"
    _attr_supported_features = conversation.ConversationEntityFeature.CONTROL
    _attr_supports_streaming = True

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        """Initialize the conversation agent."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_conversation_chat"

    @property
    def unique_id(self) -> str:
        """Return the stable unique id of the agent.

        MagpieEntity.build_unique_id is a helper method and shadows the Entity
        property, so the agent exposes the value as a property instead.
        """
        return f"{self.entry.entry_id}_conversation_chat"

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Return the languages supported by this agent."""
        return MATCH_ALL

    @property
    def _model(self) -> str:
        """Return the model id to send to the gateway."""
        # A routing group wins when both are set: the group is what Magpie
        # routes with, and the chat model is the fallback when no group is
        # selected.
        model = config_entry_value(self.entry, CONF_ROUTING_GROUP)
        if not model:
            model = config_entry_value(self.entry, CONF_CHAT_MODEL)
        if not model:
            model_ids = self.coordinator.chat_model_ids
            model = model_ids[0] if model_ids else None
        if not model:
            raise HomeAssistantError(
                "No Magpie chat model configured and the gateway reports no chat models"
            )
        return model

    def _render_prompt(self, user_input: conversation.ConversationInput) -> str:
        """Render the configured system prompt as a Jinja template."""
        prompt = (
            config_entry_value(self.entry, CONF_PROMPT, DEFAULT_PROMPT) or DEFAULT_PROMPT
        )
        try:
            return Template(prompt, self.hass).async_render(
                {
                    "ha_name": self.hass.config.location_name,
                    "user_name": None,
                    "current_time": dt_util.now().isoformat(),
                    "llm_context": user_input.as_llm_context(DOMAIN),
                },
                parse_result=False,
            )
        except TemplateError as err:
            raise HomeAssistantError(
                f"Error rendering the Magpie prompt: {err}"
            ) from err

    async def async_process(
        self, user_input: conversation.ConversationInput
    ) -> conversation.ConversationResult:
        """Process a sentence."""
        with (
            async_get_chat_session(self.hass, user_input.conversation_id) as session,
            conversation.async_get_chat_log(
                self.hass, session, user_input
            ) as chat_log,
        ):
            return await self._async_handle_message(user_input, chat_log)

    async def _async_handle_message(
        self,
        user_input: conversation.ConversationInput,
        chat_log: conversation.ChatLog,
    ) -> conversation.ConversationResult:
        """Prepare the chat log and generate an answer."""
        llm_api_id = config_entry_value(
            self.entry, CONF_LLM_HASS_API, LLM_HASS_API_ASSIST
        )
        if llm_api_id in (None, "", LLM_HASS_API_NONE):
            # "none" means no Home Assistant tools; HA expects None here, not
            # an API id (llm.async_get_api raises for an unknown id).
            llm_api_id = None

        try:
            await chat_log.async_provide_llm_data(
                user_input.as_llm_context(DOMAIN),
                llm_api_id or None,
                self._render_prompt(user_input),
                user_input.extra_system_prompt,
            )
        except conversation.ConverseError as err:
            return err.as_conversation_result()

        await self._async_handle_chat_log(chat_log)

        return conversation.async_get_result_from_chat_log(user_input, chat_log)

    async def _async_handle_chat_log(self, chat_log: conversation.ChatLog) -> None:
        """Generate an answer for the chat log, executing tool calls as needed."""
        model = self._model
        temperature = _as_float(config_entry_value(self.entry, CONF_TEMPERATURE))
        top_p = _as_float(config_entry_value(self.entry, CONF_TOP_P))
        max_tokens = _as_int(config_entry_value(self.entry, CONF_MAX_TOKENS))

        tools: list[dict[str, Any]] | None = None
        if chat_log.llm_api:
            tools = [
                _format_tool(tool, chat_log.llm_api.custom_serializer)
                for tool in chat_log.llm_api.tools
            ]

        for _iteration in range(MAX_TOOL_ITERATIONS):
            messages = _convert_chat_log(chat_log)
            stream = self._async_response_deltas(
                messages,
                model=model,
                tools=tools,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
            )
            async for _content in chat_log.async_add_delta_content_stream(
                self.entity_id, stream
            ):
                pass

            if not chat_log.unresponded_tool_results:
                return

        raise HomeAssistantError(
            f"Magpie exceeded the maximum of {MAX_TOOL_ITERATIONS} tool call rounds"
        )

    async def _async_response_deltas(
        self,
        messages: list[dict[str, Any]],
        *,
        model: str,
        tools: list[dict[str, Any]] | None,
        temperature: float | None,
        top_p: float | None,
        max_tokens: int | None,
    ) -> AsyncGenerator[conversation.AssistantContentDeltaDict]:
        """Stream a completion, falling back to a single non-streamed delta."""
        client = self.coordinator.client
        emitted = False

        try:
            async for delta in _transform_stream(
                client.async_chat_completion_stream(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    top_p=top_p,
                    max_tokens=max_tokens,
                    tools=tools,
                )
            ):
                emitted = True
                yield delta
        except _STREAM_FALLBACK_ERRORS as err:
            if emitted:
                raise HomeAssistantError(
                    f"Magpie streaming response failed: {err}"
                ) from err
            _LOGGER.debug("Magpie streaming failed, retrying without streaming: %s", err)

        if emitted:
            return

        _LOGGER.debug("Magpie stream produced no content, retrying without streaming")
        try:
            response = await client.async_chat_completion(
                model=model,
                messages=messages,
                temperature=temperature,
                top_p=top_p,
                max_tokens=max_tokens,
                tools=tools,
            )
        except HomeAssistantError:
            raise
        except (OSError, TimeoutError, ValueError) as err:
            raise HomeAssistantError(f"Error talking to Magpie: {err}") from err

        async for delta in _transform_completion(response):
            yield delta