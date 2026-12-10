"""Tests for the shared tool-schema conversion (HA 2027 probatio `_Unsupported`)."""
from __future__ import annotations

import json
from decimal import Decimal
from enum import Enum
from types import SimpleNamespace
from typing import Any

import pytest
import voluptuous as vol
from homeassistant.helpers import llm

from custom_components.magpie import tool_schema
from custom_components.magpie.conversation import _format_tool
from custom_components.magpie.tool_schema import (
    EMPTY_OBJECT_SCHEMA,
    convert_schema,
    sanitize_schema,
)


class _Unsupported:
    """Stand-in for probatio's marker (same class name, same behaviour)."""

    def __repr__(self) -> str:
        return "UNSUPPORTED"


UNSUPPORTED = _Unsupported()


class _Opaque:
    """A schema leaf that only the custom serializer understands."""


def _serializer(schema: Any) -> Any:
    """Like HA 2027's custom_serializer: the marker for everything it cannot describe."""
    return UNSUPPORTED


def _vo_unsupported_serializer(schema: Any) -> Any:
    """Like HA before 2027: the marker only for the opaque leaf, else "continue"."""
    if schema is _Opaque:
        return UNSUPPORTED
    from voluptuous_openapi import UNSUPPORTED as VO_UNSUPPORTED

    return VO_UNSUPPORTED


def _schema_with_opaque_field() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required("name"): str,
            vol.Required("opaque"): _Opaque,
            vol.Optional("count"): int,
        }
    )


def test_old_converter_leaves_the_marker_which_breaks_json() -> None:
    """The bug: voluptuous_openapi.convert keeps probatio's marker in the schema."""
    import voluptuous_openapi

    raw = voluptuous_openapi.convert(
        _schema_with_opaque_field(), custom_serializer=_serializer
    )
    # HA 2027's serializer answers the marker for the whole schema.
    assert raw is UNSUPPORTED
    with pytest.raises(TypeError):
        json.dumps(raw)


def test_voluptuous_path_converts_despite_foreign_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With HA 2027's serializer the schema is still converted, not emptied."""
    monkeypatch.setattr(tool_schema, "probatio", None)
    schema = convert_schema(
        vol.Schema({vol.Required("name"): str, vol.Optional("count"): int}),
        _serializer,
    )
    json.dumps(schema)
    assert schema["type"] == "object"
    assert schema["properties"]["name"] == {"type": "string"}
    assert schema["properties"]["count"]["type"] == "integer"
    assert schema["required"] == ["name"]


def test_voluptuous_path_drops_unconvertible_nodes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A leaf nothing can describe is dropped, together with its `required` name."""
    monkeypatch.setattr(tool_schema, "probatio", None)

    schema = convert_schema(_schema_with_opaque_field(), _serializer)

    json.dumps(schema)
    assert "opaque" not in schema["properties"]
    assert set(schema["properties"]) == {"name", "count"}
    assert schema["required"] == ["name"]


def test_voluptuous_path_pre_2027_serializer_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The old serializer protocol (voluptuous_openapi's own marker) still works."""
    monkeypatch.setattr(tool_schema, "probatio", None)
    schema = convert_schema(
        vol.Schema({vol.Required("name"): str}), _vo_unsupported_serializer
    )
    assert schema["properties"] == {"name": {"type": "string"}}
    assert schema["required"] == ["name"]


def test_unconvertible_tool_schema_degrades_to_empty_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If even the fallback converter fails, the tool is sent without parameters."""
    monkeypatch.setattr(tool_schema, "probatio", None)
    schema = convert_schema(vol.Schema({vol.Required("x"): _Opaque}), None)
    assert schema == EMPTY_OBJECT_SCHEMA


def _fake_probatio(result: Any, calls: list[dict[str, Any]]) -> SimpleNamespace:
    """A stand-in for the probatio module with a Schema type and to_openapi."""

    class Schema:
        def __init__(self, schema: Any) -> None:
            self.schema = schema

    def to_openapi(schema: Any, **kwargs: Any) -> Any:
        calls.append({"schema": schema, **kwargs})
        return result

    return SimpleNamespace(Schema=Schema, to_openapi=to_openapi, UNSUPPORTED=UNSUPPORTED)


def test_probatio_schema_uses_probatio_and_strips_the_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probatio schema goes through probatio.to_openapi; `_Unsupported` is stripped."""
    calls: list[dict[str, Any]] = []
    result = {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "area": UNSUPPORTED,
            "domain": {"type": "array", "items": [{"type": "string"}, UNSUPPORTED]},
            "target": {"type": "object", "properties": {"x": UNSUPPORTED}, "required": ["x"]},
        },
        "required": ["name", "area"],
    }
    fake = _fake_probatio(result, calls)
    monkeypatch.setattr(tool_schema, "probatio", fake)
    parameters = fake.Schema({"name": str})

    with pytest.raises(TypeError):
        json.dumps(result)  # the raw probatio output is exactly what failed in HA

    schema = convert_schema(parameters, _serializer)

    json.dumps(schema)
    assert len(calls) == 1
    assert calls[0]["schema"] is parameters
    assert calls[0]["custom_serializer"] is _serializer
    assert calls[0]["openapi_version"] == "3.0"
    assert "area" not in schema["properties"]
    assert schema["properties"]["domain"]["items"] == [{"type": "string"}]
    assert schema["properties"]["target"] == {"type": "object", "properties": {}}
    assert schema["required"] == ["name"]


def test_probatio_failure_falls_back_to_voluptuous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If probatio cannot convert the schema, voluptuous_openapi takes over."""
    fake = _fake_probatio({}, [])

    def boom(schema: Any, **kwargs: Any) -> Any:
        raise ValueError("cannot convert")

    fake.to_openapi = boom
    monkeypatch.setattr(tool_schema, "probatio", fake)

    schema = convert_schema(
        vol.Schema({vol.Required("name"): str}), _serializer
    )

    assert schema["properties"]["name"] == {"type": "string"}
    json.dumps(schema)


def test_voluptuous_schema_is_not_given_to_probatio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Old-style schemas skip probatio even when it is importable."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(tool_schema, "probatio", _fake_probatio({}, calls))

    schema = convert_schema(vol.Schema({vol.Required("name"): str}), _serializer)

    assert calls == []
    assert schema["required"] == ["name"]


def test_no_converter_available_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without probatio and voluptuous_openapi there is a clear error."""
    monkeypatch.setattr(tool_schema, "probatio", None)
    monkeypatch.setattr(tool_schema, "voluptuous_openapi", None)
    with pytest.raises(RuntimeError):
        convert_schema(vol.Schema({}), None)


def test_real_probatio_when_installed() -> None:
    """With the real probatio (HA 2027 dependency) the marker never survives."""
    assert tool_schema.probatio is not None, "probatio is a test dependency"
    probatio = tool_schema.probatio

    class Opaque:
        pass

    def serializer(schema: Any) -> Any:
        # Like HA 2027: the marker for everything it does not special-case.
        return probatio.UNSUPPORTED

    parameters = probatio.Schema(
        {
            probatio.Required("name"): str,
            probatio.Required("opaque"): Opaque,
        }
    )

    schema = convert_schema(parameters, serializer)

    json.dumps(schema)
    assert schema["properties"]["name"] == {"type": "string"}
    assert _contains_no_marker(schema)


def _contains_no_marker(value: Any) -> bool:
    """True when no `_Unsupported` instance is left anywhere in `value`."""
    if type(value).__name__ == "_Unsupported":
        return False
    if isinstance(value, dict):
        return all(_contains_no_marker(v) for v in value.values())
    if isinstance(value, list):
        return all(_contains_no_marker(v) for v in value)
    return True


class _Color(Enum):
    RED = "red"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"a": _Color.RED}, {"a": "red"}),
        ({"a": (1, 2)}, {"a": [1, 2]}),
        ({"a": {3, 1, 2}}, {"a": [1, 2, 3]}),
        ({"a": Decimal("1.5")}, {"a": 1.5}),
        ({"a": float("nan"), "b": 1}, {"b": 1}),
        ({1: "x", UNSUPPORTED: "y"}, {"1": "x"}),
        ({"a": object(), "b": None, "c": True}, {"b": None, "c": True}),
        ({"a": [UNSUPPORTED, {"b": UNSUPPORTED}]}, {"a": [{}]}),
    ],
)
def test_sanitize_makes_values_json_safe(value: Any, expected: Any) -> None:
    """Unsupported markers are dropped and plain Python values get a JSON form."""
    result = sanitize_schema(value)
    assert result == expected
    json.dumps(result)


@pytest.mark.parametrize("value", [UNSUPPORTED, None, "x", [1], 3])
def test_sanitize_non_object_result_is_the_empty_object(value: Any) -> None:
    """A schema that is not an object at all never reaches the gateway as-is."""
    assert sanitize_schema(value) == EMPTY_OBJECT_SCHEMA


def test_sanitize_does_not_alter_a_clean_schema() -> None:
    """A normal schema comes back unchanged."""
    clean = {
        "type": "object",
        "properties": {"a": {"type": "string", "enum": ["x", "y"]}, "n": {"type": "integer"}},
        "required": ["a"],
    }
    assert sanitize_schema(clean) == clean


class _Tool:
    """A minimal llm.Tool lookalike."""

    name = "HassTurnOn"
    description = "Turn something on"

    def __init__(self, parameters: Any) -> None:
        self.parameters = parameters


def test_conversation_format_tool_is_json_safe() -> None:
    """The conversation path formats a marker-yielding tool schema safely."""
    spec = _format_tool(
        _Tool(_schema_with_opaque_field()), _vo_unsupported_serializer
    )

    json.dumps(spec)
    assert spec["type"] == "function"
    assert spec["function"]["name"] == "HassTurnOn"
    assert spec["function"]["description"] == "Turn something on"
    assert "opaque" not in spec["function"]["parameters"]["properties"]


def test_conversation_format_tool_with_real_llm_serializer() -> None:
    """HA's own selector_serializer output formats and serializes as before."""
    spec = _format_tool(
        _Tool(vol.Schema({vol.Required("name"): str})), llm.selector_serializer
    )
    json.dumps(spec)
    assert spec["function"]["parameters"]["required"] == ["name"]
