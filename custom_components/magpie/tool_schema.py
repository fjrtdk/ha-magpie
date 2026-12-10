"""Convert Home Assistant tool and structure schemas to JSON-safe OpenAPI.

Home Assistant 2027.1 builds its LLM tool schemas with ``probatio`` and its
``custom_serializer`` returns ``probatio.UNSUPPORTED`` for anything it cannot
describe. Older Home Assistant uses ``voluptuous`` and ``voluptuous_openapi``.
``voluptuous_openapi`` does not know probatio's marker and leaves it inside the
schema, which later fails with ``TypeError: Type is not JSON serializable:
_Unsupported``.

``convert_schema`` is the one place both the conversation and the AI Task paths
convert a schema: it uses probatio's converter for probatio schemas, falls back
to ``voluptuous_openapi``, and always sanitizes the result so it is guaranteed to
pass ``json.dumps``.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any

try:  # Home Assistant 2027.1+ ships probatio.
    import probatio
except ImportError:  # pragma: no cover - depends on the Home Assistant version
    probatio = None  # type: ignore[assignment]

try:  # Home Assistant before 2027.1 ships voluptuous_openapi.
    import voluptuous_openapi
except ImportError:  # pragma: no cover - depends on the Home Assistant version
    voluptuous_openapi = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)

#: What the model gets when a schema cannot be converted at all.
EMPTY_OBJECT_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}

# Class names of the "cannot be described" markers of probatio and
# voluptuous_openapi; matched by name so a different probatio version or a test
# stand-in is recognised too.
_UNSUPPORTED_TYPE_NAMES = frozenset({"_Unsupported", "Unsupported"})

# Sentinel for "drop this value" while walking a schema.
_DROP = object()

# voluptuous_openapi post-processes the schema of every child node, so a node
# that cannot be converted is replaced by this placeholder dict (it cannot take
# the marker itself); sanitize_schema removes it again.
_DROPPED_KEY = "x-magpie-unsupported"


def _is_unsupported(value: Any) -> bool:
    """Return True for probatio's / voluptuous_openapi's "unsupported" marker."""
    if probatio is not None and value is getattr(probatio, "UNSUPPORTED", object()):
        return True
    if voluptuous_openapi is not None and value is getattr(
        voluptuous_openapi, "UNSUPPORTED", object()
    ):
        return True
    return type(value).__name__ in _UNSUPPORTED_TYPE_NAMES


def _sanitize(value: Any) -> Any:
    """Return `value` as JSON-safe data, or `_DROP` when it cannot be expressed.

    Unsupported markers and values with no JSON form are dropped from their
    container (a property, a list item); everything with an obvious JSON form is
    converted (enums, decimals, dates, tuples, sets).
    """
    if _is_unsupported(value):
        return _DROP
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, Enum):
        return _sanitize(value.value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else _DROP
    if isinstance(value, Decimal):
        return _sanitize(float(value))
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, dict):
        if value.get(_DROPPED_KEY) is True:
            return _DROP
        result: dict[str, Any] = {}
        for key, item in value.items():
            if isinstance(key, Enum):
                key = key.value
            if not isinstance(key, str):
                if isinstance(key, (int, float, bool)) and not _is_unsupported(key):
                    key = str(key)
                else:
                    continue
            clean = _sanitize(item)
            if clean is not _DROP:
                result[key] = clean
        return result
    if isinstance(value, (list, tuple)):
        return [clean for item in value if (clean := _sanitize(item)) is not _DROP]
    if isinstance(value, (set, frozenset)):
        items = [clean for item in value if (clean := _sanitize(item)) is not _DROP]
        try:
            return sorted(items)
        except TypeError:
            return items
    return _DROP


def _prune_required(schema: Any) -> None:
    """Drop `required` names whose property was removed while sanitizing."""
    if isinstance(schema, dict):
        required = schema.get("required")
        properties = schema.get("properties")
        if isinstance(required, list) and isinstance(properties, dict):
            schema["required"] = [name for name in required if name in properties]
            if not schema["required"]:
                del schema["required"]
        for item in schema.values():
            _prune_required(item)
    elif isinstance(schema, list):
        for item in schema:
            _prune_required(item)


def sanitize_schema(schema: Any) -> dict[str, Any]:
    """Return `schema` stripped of everything `json.dumps` cannot handle.

    Always returns a JSON-serializable dict. If nothing usable is left the empty
    object schema is returned, so a bad tool never breaks the whole request.
    """
    clean = _sanitize(schema)
    if not isinstance(clean, dict):
        _LOGGER.warning("Tool schema could not be converted; using an empty object")
        return dict(EMPTY_OBJECT_SCHEMA)
    _prune_required(clean)
    try:
        json.dumps(clean)
    except (TypeError, ValueError):  # pragma: no cover - defensive, _sanitize is strict
        _LOGGER.warning("Tool schema is not JSON serializable; using an empty object")
        return dict(EMPTY_OBJECT_SCHEMA)
    return clean


def _voluptuous_serializer(
    custom_serializer: Callable[[Any], Any] | None,
) -> Callable[[Any], Any] | None:
    """Adapt a Home Assistant serializer for ``voluptuous_openapi.convert``.

    ``voluptuous_openapi`` continues with its own conversion only when the
    serializer returns *its* ``UNSUPPORTED``. Home Assistant 2027.1's serializer
    returns probatio's marker for every node it does not special-case (that is
    nearly all of them, including the top-level dict), which the old converter
    would take as the node's final schema. So a foreign marker means "convert
    this node yourself"; if that fails, a placeholder is returned that
    ``sanitize_schema`` removes later.
    """
    if custom_serializer is None or voluptuous_openapi is None:
        return custom_serializer

    in_progress: set[int] = set()

    def serializer(schema: Any) -> Any:
        value = custom_serializer(schema)
        if not _is_unsupported(value) or value is voluptuous_openapi.UNSUPPORTED:
            return value
        key = id(schema)
        if key in in_progress:  # re-entered for the same node: let the converter run
            return voluptuous_openapi.UNSUPPORTED
        in_progress.add(key)
        try:
            return voluptuous_openapi.convert(schema, custom_serializer=serializer)
        except Exception as err:  # noqa: BLE001 - one node must not sink the tool
            _LOGGER.debug("Dropping schema node that cannot be converted: %s", err)
            return {_DROPPED_KEY: True}
        finally:
            in_progress.discard(key)

    return serializer


def _is_probatio_schema(schema: Any) -> bool:
    """Return True when `schema` is a probatio schema (Home Assistant 2027.1+)."""
    if probatio is None:
        return False
    schema_type = getattr(probatio, "Schema", None)
    return isinstance(schema_type, type) and isinstance(schema, schema_type)


def convert_schema(
    schema: Any,
    custom_serializer: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """Convert a Home Assistant tool or structure schema to JSON-safe OpenAPI.

    Order: probatio's converter for a probatio schema (what Home Assistant's own
    OpenAI and Anthropic integrations use on 2027.1), then ``voluptuous_openapi``.
    The result always passes ``json.dumps``.
    """
    converted: Any = None
    converted_ok = False

    if _is_probatio_schema(schema):
        try:
            converted = probatio.to_openapi(
                schema,
                custom_serializer=custom_serializer,
                # Same dialect voluptuous_openapi produced (nullable: true), which
                # the gateway's providers already accepted.
                openapi_version="3.0",
            )
            converted_ok = True
        except Exception as err:  # noqa: BLE001 - fall back to the old converter
            _LOGGER.debug("probatio could not convert the schema: %s", err)

    if not converted_ok:
        if voluptuous_openapi is None:
            raise RuntimeError(
                "Neither probatio nor voluptuous_openapi can convert this schema"
            )
        try:
            converted = voluptuous_openapi.convert(
                schema, custom_serializer=_voluptuous_serializer(custom_serializer)
            )
        except Exception as err:  # noqa: BLE001 - one bad tool must not break Assist
            _LOGGER.warning("Could not convert a tool schema, sending none: %s", err)
            converted = EMPTY_OBJECT_SCHEMA

    return sanitize_schema(converted)
