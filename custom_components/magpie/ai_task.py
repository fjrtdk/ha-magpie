"""AI Task platform for the Magpie gateway integration.

Exposes a single AI Task entity that can generate text (optionally shaped by a
voluptuous schema) and images through the Magpie gateway.
"""
from __future__ import annotations

import base64
import json
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components import ai_task, conversation, image
from homeassistant.components.ai_task import AITaskEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.util.json import json_loads

from .const import (
    CONF_ROUTING_GROUP,

    CONF_CHAT_MODEL,
    CONF_IMAGE_MODEL,
    CONF_MAX_TOKENS,
    CONF_PROMPT,
    CONF_TEMPERATURE,
    CONF_TOP_P,
    CONF_VISION_MODEL,
    DEFAULT_PROMPT,
    config_entry_value,
)
from .decisions import (
    DECISIONS_SYSTEM_PROMPT,
    DecisionsError,
    build_prompt,
    build_schema,
    parse_answers,
)
from .entity import MagpieEntity
from .tool_schema import convert_schema

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddEntitiesCallback

    from . import MagpieConfigEntry
    from .client import MagpieClient

_LOGGER = logging.getLogger(__name__)

STRUCTURE_TOOL_NAME = "structure"
IMAGE_MIME_TYPE = "image/png"
# Home Assistant 2027.1 added Decisions ("evaluate") to AI Task. Older versions
# have neither the feature flag nor the task types, so everything that touches
# them is guarded by this.
HAS_EVALUATE = hasattr(AITaskEntityFeature, "EVALUATE") and all(
    hasattr(ai_task, name)
    for name in (
        "EvaluationTask",
        "EvaluationTaskResult",
        "NoulAnswer",
        "ChoiceAnswer",
        "ScoreAnswer",
    )
)

# Model used when the entry does not pin one and the gateway reports no models.
FALLBACK_CHAT_MODEL = "auto"


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: MagpieConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Magpie AI Task platform."""
    coordinator = config_entry.runtime_data
    async_add_entities([MagpieAITaskEntity(coordinator, config_entry)])


class MagpieAITaskEntity(MagpieEntity, ai_task.AITaskEntity):
    """AI Task entity backed by the Magpie gateway."""

    _attr_translation_key = "ai_task"
    _attr_icon = "mdi:robot-happy"
    _attr_supported_features = (
        AITaskEntityFeature.GENERATE_DATA
        | AITaskEntityFeature.GENERATE_IMAGE
        | AITaskEntityFeature.SUPPORT_ATTACHMENTS
    )
    if HAS_EVALUATE:
        _attr_supported_features |= AITaskEntityFeature.EVALUATE

    def __init__(self, coordinator, entry: MagpieConfigEntry) -> None:
        """Initialize the entity."""
        super().__init__(coordinator, entry)
        # MagpieEntity.build_unique_id is a helper method; use it for the value and
        # then expose the value through the standard HA unique_id property.
        self._attr_unique_id = MagpieEntity.build_unique_id(self, "ai_task")

    @property
    def unique_id(self) -> str | None:
        """Return the unique ID of this entity."""
        return self._attr_unique_id

    @property
    def client(self) -> MagpieClient:
        """Return the gateway client."""
        return self.coordinator.client

    @property
    def chat_model(self) -> str:
        """Return the model used for data generation."""
        configured = config_entry_value(
            self.entry, CONF_ROUTING_GROUP, None
        ) or config_entry_value(self.entry, CONF_CHAT_MODEL, None)
        if configured:
            return str(configured)
        chat_models = self.coordinator.chat_model_ids
        if chat_models:
            return chat_models[0]
        return FALLBACK_CHAT_MODEL

    @property
    def image_model(self) -> str | None:
        """Return the model used for image generation.

        Falls back to the first image model the gateway lists, so an unset
        option still sends a model with the request.
        """
        configured = config_entry_value(self.entry, CONF_IMAGE_MODEL, None)
        if configured:
            return str(configured)
        data = self.coordinator.data
        if data is not None:
            for model in data.models:
                if (model.kind or "") in ("image", "image-generation"):
                    return model.id
        return None

    @property
    def vision_model(self) -> str:
        """Return the model used to inspect attachments."""
        configured = config_entry_value(self.entry, CONF_VISION_MODEL, None)
        return str(configured) if configured else self.chat_model

    def _supports_vision(self) -> bool:
        """Return True when the vision model accepts image input."""
        data = self.coordinator.data
        if data is None:
            return False
        model_id = self.vision_model
        for model in data.models:
            if model.id == model_id:
                return model.supports_vision
        return False

    async def _async_messages(
        self, chat_log: conversation.ChatLog
    ) -> list[dict[str, Any]]:
        """Convert the chat log into OpenAI-style messages."""
        supports_vision = self._supports_vision()
        messages: list[dict[str, Any]] = []
        for content in chat_log.content:
            if isinstance(content, conversation.SystemContent):
                if content.content:
                    messages.append({"role": "system", "content": content.content})
            elif isinstance(content, conversation.UserContent):
                messages.append(
                    await self._async_user_message(content, supports_vision)
                )
            elif isinstance(content, conversation.AssistantContent):
                messages.append(self._assistant_message(content))
            elif isinstance(content, conversation.ToolResultContent):
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": content.tool_call_id,
                        "name": content.tool_name,
                        "content": json.dumps(content.tool_result, default=str),
                    }
                )
        return messages

    async def _async_user_message(
        self,
        content: conversation.UserContent,
        supports_vision: bool,
    ) -> dict[str, Any]:
        """Build a user message, inlining images as data URLs when supported."""
        parts: list[dict[str, Any]] = []
        if content.content:
            parts.append({"type": "text", "text": content.content})

        if supports_vision and content.attachments:
            for attachment in content.attachments:
                mime_type = attachment.mime_type or ""
                if not mime_type.startswith("image/"):
                    continue
                raw = await self.hass.async_add_executor_job(
                    attachment.path.read_bytes
                )
                encoded = base64.b64encode(raw).decode("ascii")
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{encoded}"},
                    }
                )

        if not any(part["type"] == "image_url" for part in parts):
            return {"role": "user", "content": content.content or ""}
        return {"role": "user", "content": parts}

    def _assistant_message(
        self, content: conversation.AssistantContent
    ) -> dict[str, Any]:
        """Build an assistant message, including any tool calls."""
        message: dict[str, Any] = {
            "role": "assistant",
            "content": content.content or "",
        }
        if content.tool_calls:
            message["tool_calls"] = [
                {
                    "id": tool_call.id or f"call_{index}",
                    "type": "function",
                    "function": {
                        "name": tool_call.tool_name,
                        "arguments": json.dumps(tool_call.tool_args, default=str),
                    },
                }
                for index, tool_call in enumerate(content.tool_calls)
            ]
        return message

    def _structure_tool(self, structure: Any) -> dict[str, Any]:
        """Wrap a voluptuous schema in an OpenAI function definition."""
        return {
            "type": "function",
            "function": {
                "name": STRUCTURE_TOOL_NAME,
                "description": "Use this tool to reply to the user.",
                "parameters": convert_schema(structure, llm.selector_serializer),
            },
        }

    def _structure_arguments(self, message: dict[str, Any]) -> str | None:
        """Return the JSON arguments of the forced structure tool call."""
        for tool_call in message.get("tool_calls") or []:
            function = tool_call.get("function") or {}
            if function.get("name") != STRUCTURE_TOOL_NAME:
                continue
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    return json.dumps(json_loads(arguments), default=str)
                except ValueError:
                    return arguments
            if isinstance(arguments, dict):
                return json.dumps(arguments, default=str)
        return None

    async def async_generate_data(
        self,
        task: ai_task.GenDataTask,
        chat_log: conversation.ChatLog,
    ) -> str:
        """Generate text, or JSON matching the task structure."""
        messages = await self._async_messages(chat_log)

        prompt = config_entry_value(self.entry, CONF_PROMPT, DEFAULT_PROMPT)
        if prompt and not any(
            message.get("role") == "system" for message in messages
        ):
            messages.insert(0, {"role": "system", "content": str(prompt)})

        tools: list[dict[str, Any]] | None = None
        tool_choice: dict[str, Any] | None = None
        if task.structure is not None:
            tools = [self._structure_tool(task.structure)]
            tool_choice = {
                "type": "function",
                "function": {"name": STRUCTURE_TOOL_NAME},
            }

        response = await self.client.async_chat_completion(
            model=self.chat_model,
            messages=messages,
            temperature=config_entry_value(self.entry, CONF_TEMPERATURE, None),
            top_p=config_entry_value(self.entry, CONF_TOP_P, None),
            max_tokens=config_entry_value(self.entry, CONF_MAX_TOKENS, None),
            tools=tools,
            tool_choice=tool_choice,
        )

        choices = response.get("choices") or []
        if not choices:
            raise HomeAssistantError("Magpie returned an empty chat response")
        message = choices[0].get("message") or {}

        if task.structure is not None:
            arguments = self._structure_arguments(message)
            if arguments is not None:
                return arguments
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                # Some models answer with bare JSON instead of a tool call.
                return content.strip()
            raise HomeAssistantError(
                "Magpie did not return the requested structured data"
            )

        content = message.get("content")
        return content if isinstance(content, str) else ""

    async def _async_generate_data(
        self,
        task: ai_task.GenDataTask,
        chat_log: conversation.ChatLog,
    ) -> ai_task.GenDataTaskResult:
        """Handle a generate data task."""
        text = await self.async_generate_data(task, chat_log)

        data: Any = text
        if task.structure is not None:
            try:
                data = json_loads(text)
            except ValueError as err:
                raise HomeAssistantError(
                    "Magpie returned invalid JSON for a structured task"
                ) from err

        return ai_task.GenDataTaskResult(
            conversation_id=chat_log.conversation_id,
            data=data,
        )

    def _image_prompt(
        self,
        task: ai_task.GenImageTask,
        chat_log: conversation.ChatLog,
    ) -> str:
        """Return the prompt to render."""
        for content in reversed(chat_log.content):
            if isinstance(content, conversation.UserContent) and content.content:
                return content.content
        return task.instructions

    async def async_generate_image(
        self,
        task: ai_task.GenImageTask,
        chat_log: conversation.ChatLog,
    ) -> image.Image:
        """Generate an image through the gateway."""
        model = self.image_model
        if not model:
            raise HomeAssistantError(
                "No Magpie image model configured and the gateway reports no "
                "image models"
            )
        response = await self.client.async_generate_image(
            prompt=self._image_prompt(task, chat_log),
            model=model,
            response_format="b64_json",
        )

        data = response.get("data") or []
        if not data:
            raise HomeAssistantError("Magpie returned no image data")
        item = data[0] or {}
        encoded = item.get("b64_json")
        if not encoded:
            raise HomeAssistantError(
                "Magpie did not return the image as b64_json"
            )
        try:
            content = base64.b64decode(encoded)
        except (TypeError, ValueError) as err:
            raise HomeAssistantError(
                "Magpie returned malformed base64 image data"
            ) from err

        return image.Image(content_type=IMAGE_MIME_TYPE, content=content)

    async def _async_generate_image(
        self,
        task: ai_task.GenImageTask,
        chat_log: conversation.ChatLog,
    ) -> ai_task.GenImageTaskResult:
        """Handle a generate image task."""
        result = await self.async_generate_image(task, chat_log)
        return ai_task.GenImageTaskResult(
            image_data=result.content,
            conversation_id=chat_log.conversation_id,
            mime_type=result.content_type,
            model=self.image_model,
        )

    if HAS_EVALUATE:

        async def _async_evaluate(
            self, task: ai_task.EvaluationTask
        ) -> ai_task.EvaluationTaskResult:
            """Answer typed decision questions with the configured chat model."""
            answers = await self.async_decisions(task)
            factories = {
                "noul": lambda a: ai_task.NoulAnswer(noul=a["noul"]),
                "choice": lambda a: ai_task.ChoiceAnswer(
                    choice=a["choice"], probabilities=a["probabilities"]
                ),
                "score": lambda a: ai_task.ScoreAnswer(
                    score=a["score"], probabilities=a["probabilities"]
                ),
            }
            return ai_task.EvaluationTaskResult(
                answers={qid: factories[a["type"]](a) for qid, a in answers.items()}
            )

    async def async_decisions(self, task: Any) -> dict[str, dict[str, Any]]:
        """Return validated plain answers for an evaluation task.

        The questions go to the chat model as one forced tool call; the reply is
        checked and normalised by `decisions.parse_answers`.
        """
        questions = dict(task.questions)
        attachments = list(task.attachments or [])
        for attachment in attachments:
            if not (attachment.mime_type or "").startswith("image/"):
                raise HomeAssistantError(
                    "Magpie decisions only support image attachments; "
                    f"received {attachment.mime_type}"
                )
        if attachments and not self._supports_vision():
            raise HomeAssistantError(
                f"Model {self.vision_model} does not accept image attachments"
            )

        prompt_text = build_prompt(questions, task.state)
        user_message = await self._async_user_message(
            conversation.UserContent(content=prompt_text, attachments=attachments or None),
            bool(attachments),
        )
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": DECISIONS_SYSTEM_PROMPT},
            user_message,
        ]
        tool = {
            "type": "function",
            "function": {
                "name": STRUCTURE_TOOL_NAME,
                "description": "Report the answers to every question.",
                "parameters": build_schema(questions),
            },
        }
        response = await self.client.async_chat_completion(
            model=self.vision_model if attachments else self.chat_model,
            messages=messages,
            temperature=config_entry_value(self.entry, CONF_TEMPERATURE, None),
            top_p=config_entry_value(self.entry, CONF_TOP_P, None),
            max_tokens=config_entry_value(self.entry, CONF_MAX_TOKENS, None),
            tools=[tool],
            tool_choice={"type": "function", "function": {"name": STRUCTURE_TOOL_NAME}},
        )

        choices = response.get("choices") or []
        if not choices:
            raise HomeAssistantError("Magpie returned an empty chat response")
        message = choices[0].get("message") or {}
        arguments = self._structure_arguments(message)
        if arguments is None:
            content = message.get("content")
            if isinstance(content, str) and content.strip():
                arguments = content.strip()
        if arguments is None:
            raise HomeAssistantError("Magpie did not return the requested decisions")

        try:
            return parse_answers(arguments, questions)
        except DecisionsError as err:
            raise HomeAssistantError(str(err)) from err
