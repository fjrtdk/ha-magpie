"""Config and options flow for the Magpie integration.

The config flow validates a gateway by asking `/api/hello` (which must answer
`{"name": "magpie"}`) and then listing the chat models. The options flow edits
everything that is not the gateway address itself; saving it calls
`async_create_entry`, which makes Home Assistant update the entry and fire the
update listener registered in `__init__.py`; that listener reloads the entry only
when the gateway URL or API key changed.

Model pickers are populated from the live catalog. When the catalog cannot be
read (gateway down, empty list) every model field degrades to a plain text
field instead of failing the flow.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .client import (
    MagpieApiError,
    MagpieCannotConnect,
    MagpieClient,
    MagpieInvalidAuth,
    MagpieModel,
)
from .const import (
    CONF_API_KEY,
    CONF_CHAT_MODEL,
    CONF_EMBEDDING_MODEL,
    CONF_ENABLE_USAGE,
    CONF_IMAGE_MODEL,
    CONF_LLM_HASS_API,
    CONF_MAX_TOKENS,
    CONF_PROMPT,
    CONF_ROUTING_GROUP,
    CONF_SCAN_INTERVAL,
    CONF_STT_MODEL,
    CONF_TEMPERATURE,
    CONF_TOP_P,
    CONF_TTS_MODEL,
    CONF_TTS_VOICE,
    CONF_URL,
    CONF_VISION_MODEL,
    DEFAULT_PROMPT,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_URL,
    DOMAIN,
    NAME,
    config_entry_value,
)
from .coordinator import MagpieCoordinator

_LOGGER = logging.getLogger(__name__)

# Sampling defaults used only to seed the form; the integration itself reads the
# entry through config_entry_value().
DEFAULT_TEMPERATURE = 0.7
DEFAULT_TOP_P = 1.0
DEFAULT_MAX_TOKENS = 1024

LLM_HASS_API_ASSIST = "assist"
LLM_HASS_API_NONE = "none"
LLM_HASS_API_OPTIONS = [LLM_HASS_API_ASSIST, LLM_HASS_API_NONE]

GATEWAY_NAME = "magpie"


class _NotMagpie(Exception):
    """The URL answered, but it is not a Magpie gateway."""


def normalize_url(url: str | None) -> str:
    """Return the gateway URL without a trailing slash (the entry unique id)."""
    return str(url or "").strip().rstrip("/")


def _title_for(url: str) -> str:
    """Return a readable entry title, e.g. `Magpie (192.168.1.10:3425)`."""
    netloc = urlparse(url).netloc
    return f"{NAME} ({netloc})" if netloc else NAME


def _is_magpie(hello: Any) -> bool:
    """Return True when a `/api/hello` answer really came from Magpie."""
    if not isinstance(hello, dict):
        return False
    return str(hello.get("name") or "").strip().lower() == GATEWAY_NAME


def _text(entry: ConfigEntry, key: str) -> str:
    """Return an option as a stripped string ('' when unset)."""
    value = config_entry_value(entry, key, "")
    return "" if value is None else str(value).strip()


def _number(
    entry: ConfigEntry,
    key: str,
    default: float,
    minimum: float,
    maximum: float,
) -> float:
    """Return an option as a float inside `minimum..maximum`."""
    value = config_entry_value(entry, key, default)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(max(number, minimum), maximum)


def _whole_number(
    entry: ConfigEntry, key: str, default: int, minimum: int, maximum: int
) -> int:
    """Return an option as an int inside `minimum..maximum`."""
    return int(_number(entry, key, default, minimum, maximum))


def _llm_hass_api(entry: ConfigEntry) -> str:
    """Return the stored LLM API choice, defaulting to Assist."""
    value = _text(entry, CONF_LLM_HASS_API)
    return value if value in LLM_HASS_API_OPTIONS else LLM_HASS_API_ASSIST


def _model_options(
    models: list[MagpieModel], empty_label: str, current: str
) -> list[selector.SelectOptionDict]:
    """Build select options: an empty choice, then the catalog, then the current."""
    options = [selector.SelectOptionDict(value="", label=empty_label)]
    seen = {""}
    for model in models:
        if model.id in seen:
            continue
        seen.add(model.id)
        options.append(
            selector.SelectOptionDict(
                value=model.id,
                label=model.display_name or model.id,
            )
        )
    # Keep a stored value selectable even when the gateway no longer lists it, so
    # editing an unrelated field never silently drops the configuration.
    if current and current not in seen:
        options.append(selector.SelectOptionDict(value=current, label=current))
    return options


def _model_field(
    key: str,
    current: str,
    models: list[MagpieModel],
    empty_label: str,
) -> tuple[vol.Marker, Any]:
    """Build one model field: a select when the catalog is known, else text."""
    if not models:
        return (
            vol.Optional(key, default=current),
            selector.TextSelector(selector.TextSelectorConfig()),
        )

    return (
        vol.Optional(key, default=current),
        selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=_model_options(models, empty_label, current),
                mode=selector.SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        ),
    )


def _build_options_schema(entry: ConfigEntry, models: list[MagpieModel]) -> vol.Schema:
    """Build the options form, populated from the live model catalog."""
    # chat_model_ids in the coordinator is every chat-capable model, routing
    # aliases included: those are the ids the gateway actually routes.
    chat_models = [model for model in models if model.is_chat]
    routing_models = [model for model in models if model.is_routing_group]
    vision_models = [
        model for model in models if model.is_chat and model.supports_vision
    ]
    image_models = [model for model in models if model.kind == "image"]
    embedding_models = [model for model in models if model.kind == "embedding"]
    speech_models = [model for model in models if model.kind == "speech"]
    transcription_models = [model for model in models if model.kind == "transcription"]

    schema: dict[vol.Marker, Any] = {}

    for key, candidates, empty_label in (
        (CONF_CHAT_MODEL, chat_models, "Auto (gateway decides)"),
        (CONF_ROUTING_GROUP, routing_models, "None (use the chat model)"),
        (CONF_VISION_MODEL, vision_models, "Same as chat model"),
        (CONF_IMAGE_MODEL, image_models, "None"),
        (CONF_EMBEDDING_MODEL, embedding_models, "None"),
        (CONF_TTS_MODEL, speech_models, "None"),
        (CONF_STT_MODEL, transcription_models, "None"),
    ):
        marker, field = _model_field(key, _text(entry, key), candidates, empty_label)
        schema[marker] = field

    schema[vol.Optional(CONF_TTS_VOICE, default=_text(entry, CONF_TTS_VOICE))] = (
        selector.TextSelector(selector.TextSelectorConfig())
    )
    schema[
        vol.Optional(CONF_PROMPT, default=_text(entry, CONF_PROMPT) or DEFAULT_PROMPT)
    ] = selector.TemplateSelector()
    schema[
        vol.Optional(
            CONF_TEMPERATURE,
            default=_number(entry, CONF_TEMPERATURE, DEFAULT_TEMPERATURE, 0, 2),
        )
    ] = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=2,
            step=0.05,
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    schema[
        vol.Optional(CONF_TOP_P, default=_number(entry, CONF_TOP_P, DEFAULT_TOP_P, 0, 1))
    ] = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=0,
            max=1,
            step=0.05,
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    schema[
        vol.Optional(
            CONF_MAX_TOKENS,
            default=_whole_number(entry, CONF_MAX_TOKENS, DEFAULT_MAX_TOKENS, 1, 32768),
        )
    ] = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=1,
            max=32768,
            step=1,
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    schema[
        vol.Optional(
            CONF_SCAN_INTERVAL,
            default=_whole_number(
                entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, 10, 3600
            ),
        )
    ] = selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=10,
            max=3600,
            step=1,
            unit_of_measurement="s",
            mode=selector.NumberSelectorMode.BOX,
        )
    )
    schema[
        vol.Optional(
            CONF_ENABLE_USAGE,
            default=bool(config_entry_value(entry, CONF_ENABLE_USAGE, False)),
        )
    ] = selector.BooleanSelector()
    schema[vol.Optional(CONF_LLM_HASS_API, default=_llm_hass_api(entry))] = (
        selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=LLM_HASS_API_OPTIONS,
                mode=selector.SelectSelectorMode.DROPDOWN,
            )
        )
    )

    return vol.Schema(schema)


def _normalize_options(user_input: dict[str, Any]) -> dict[str, Any]:
    """Clean submitted options: drop blanks, coerce numbers to the stored types."""
    options: dict[str, Any] = {}
    for key, value in user_input.items():
        if isinstance(value, str):
            value = value.strip()
            if not value:
                # Blank means "not configured"; config_entry_value() then falls
                # back to the default instead of sending an empty model id.
                continue
        options[key] = value

    for key in (CONF_MAX_TOKENS, CONF_SCAN_INTERVAL):
        if key in options:
            options[key] = int(options[key])
    for key in (CONF_TEMPERATURE, CONF_TOP_P):
        if key in options:
            options[key] = round(float(options[key]), 2)

    options.setdefault(CONF_ENABLE_USAGE, False)
    options.setdefault(CONF_LLM_HASS_API, LLM_HASS_API_ASSIST)
    return options


class MagpieConfigFlow(ConfigFlow, domain=DOMAIN):
    """Ask for the gateway address and prove it is a Magpie gateway."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> MagpieOptionsFlow:
        """Return the options flow for this entry."""
        return MagpieOptionsFlow()

    async def _async_validate(self, url: str, api_key: str | None) -> str | None:
        """Return an error key for `url`, or None when the gateway is usable.

        Raises `_NotMagpie` when something answers but is not a Magpie
        gateway: that is not a typo the user can fix, so the flow aborts.
        """
        client = MagpieClient(self.hass, url, api_key)
        try:
            hello = await client.async_hello()
            if not _is_magpie(hello):
                _LOGGER.warning(
                    "%s answered /api/hello without identifying as Magpie: %s",
                    url,
                    hello,
                )
                raise _NotMagpie(url)
            # A gateway that cannot list a chat model cannot serve the entry.
            await client.async_get_models("chat")
        except _NotMagpie:
            raise
        except MagpieInvalidAuth:
            return "invalid_auth"
        except MagpieCannotConnect:
            return "cannot_connect"
        except MagpieApiError as err:
            _LOGGER.debug("Gateway %s rejected the probe: %s", url, err)
            return "invalid_response"
        except Exception:  # noqa: BLE001 - a broken gateway must not crash the flow
            _LOGGER.exception("Unexpected error while validating %s", url)
            return "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the gateway URL and an optional API key."""
        errors: dict[str, str] = {}
        url = normalize_url(user_input.get(CONF_URL)) if user_input else DEFAULT_URL
        api_key = ""

        if user_input is not None:
            api_key = str(user_input.get(CONF_API_KEY) or "").strip()

            # The URL is the identity: two entries for one gateway is a bug.
            await self.async_set_unique_id(url)
            self._abort_if_unique_id_configured()

            try:
                error = await self._async_validate(url, api_key or None)
            except _NotMagpie:
                return self.async_abort(reason="invalid_response")
            if error is not None:
                errors["base"] = error
            else:
                return self.async_create_entry(
                    title=_title_for(url),
                    data={CONF_URL: url, CONF_API_KEY: api_key},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=url or DEFAULT_URL): selector.TextSelector(
                        selector.TextSelectorConfig()
                    ),
                    vol.Optional(CONF_API_KEY, default=api_key): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the gateway URL and API key of the existing entry.

        The entry (and so its entry_id and every entity unique_id) is kept; only
        its data changes. The new address is proven against `/api/hello` before
        anything is saved, so a typo leaves the working entry untouched.
        """
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        url = normalize_url(config_entry_value(entry, CONF_URL, DEFAULT_URL))
        api_key = str(config_entry_value(entry, CONF_API_KEY, "") or "")

        if user_input is not None:
            url = normalize_url(user_input.get(CONF_URL))
            api_key = str(user_input.get(CONF_API_KEY) or "").strip()

            # The URL is the entry's identity: it must not collide with another entry.
            for other in self._async_current_entries(include_ignore=False):
                if other.entry_id != entry.entry_id and other.unique_id == url:
                    return self.async_abort(reason="already_configured")

            try:
                error = await self._async_validate(url, api_key or None)
            except _NotMagpie:
                return self.async_abort(reason="invalid_response")
            if error is not None:
                errors["base"] = error
            else:
                old_url = normalize_url(config_entry_value(entry, CONF_URL, ""))
                # Follow the address in the title, but never overwrite a name the
                # user chose.
                title = (
                    _title_for(url) if entry.title in (_title_for(old_url), NAME) else entry.title
                )
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=url,
                    title=title,
                    data={**entry.data, CONF_URL: url, CONF_API_KEY: api_key},
                    # Options take precedence over data; drop stale overrides.
                    options={
                        key: value
                        for key, value in entry.options.items()
                        if key not in (CONF_URL, CONF_API_KEY)
                    },
                    reason="reconfigure_successful",
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=url): selector.TextSelector(
                        selector.TextSelectorConfig()
                    ),
                    vol.Optional(CONF_API_KEY, default=api_key): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Start re-authentication for an entry whose key stopped working."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a fresh API key and keep the entry's URL."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        url = normalize_url(config_entry_value(entry, CONF_URL, DEFAULT_URL))
        api_key = ""

        if user_input is not None:
            api_key = str(user_input.get(CONF_API_KEY) or "").strip()
            try:
                error = await self._async_validate(url, api_key or None)
            except _NotMagpie:
                return self.async_abort(reason="invalid_response")
            if error is not None:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data={**entry.data, CONF_API_KEY: api_key},
                    reason="reauth_successful",
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_API_KEY, default=api_key): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={"url": url},
        )


class MagpieOptionsFlow(OptionsFlow):
    """Edit the per-platform models, prompt and sampling parameters."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and save the single options step."""
        if user_input is not None:
            # async_create_entry() makes HA update entry.options and fire the
            # update listener (it reloads only for URL/API key changes).
            return self.async_create_entry(data=_normalize_options(user_input))

        models = await self._async_models()
        return self.async_show_form(
            step_id="init",
            data_schema=_build_options_schema(self.config_entry, models),
        )

    async def _async_models(self) -> list[MagpieModel]:
        """Return the model catalog, or an empty list when it is unavailable."""
        entry = self.config_entry
        coordinator = getattr(entry, "runtime_data", None)
        if isinstance(coordinator, MagpieCoordinator) and coordinator.data is not None:
            if coordinator.data.models:
                return list(coordinator.data.models)

        client = MagpieClient(
            self.hass,
            normalize_url(config_entry_value(entry, CONF_URL, DEFAULT_URL)),
            config_entry_value(entry, CONF_API_KEY) or None,
        )
        try:
            return await client.async_get_models("all")
        except Exception as err:  # noqa: BLE001 - text fields are the fallback
            _LOGGER.debug("Model catalog unavailable, using text fields: %s", err)
            return []