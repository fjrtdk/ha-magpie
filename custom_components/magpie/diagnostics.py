"""Diagnostics support for the Magpie integration."""
from __future__ import annotations

from collections import Counter
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_ENABLE_USAGE, CONF_URL, DOMAIN, config_entry_value
from .coordinator import MagpieCoordinator

TO_REDACT = {
    "api_key",
    "user",
    "email",
    "account",
    "callerKeyName",
    "callerKeyId",
    "id",  # usage series ids are account/session identifiers
}

# Usage payload keys that are safe to publish (counts, sizes, costs)
USAGE_SCALARS = (
    "period",
    "since",
    "calls",
    "errors",
    "retried",
    "canceled",
    "input",
    "output",
    "cache_read",
    "cache_write",
    "cache_unknown",
    "reasoning",
    "cost",
    "unpriced",
    "credits",
    "timed",
    "ttft_ms",
    "decode_ms",
    "sessionCount",
    "bucket",
)


def _usage_summary(usage: dict[str, Any]) -> dict[str, Any]:
    """Return the non-identifying part of the usage payload."""
    summary: dict[str, Any] = {
        key: usage[key] for key in USAGE_SCALARS if key in usage
    }
    for key, value in (
        ("models", usage.get("models")),
        ("providers", usage.get("providers")),
        ("accounts", usage.get("accounts")),
        ("sessions", usage.get("sessions")),
        ("callerKeys", usage.get("callerKeys")),
    ):
        summary[f"{key}_count"] = len(value) if isinstance(value, list) else 0
    return summary


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a Magpie config entry."""
    coordinator: MagpieCoordinator | None = getattr(entry, "runtime_data", None)
    data = coordinator.data if coordinator is not None else None

    models = data.models if data is not None else []
    kinds = Counter(model.kind or "chat" for model in models)
    raw_quotas = data.quotas if data is not None else []
    quotas = [async_redact_data(item, TO_REDACT) for item in raw_quotas]
    last_success = (
        getattr(coordinator, "last_update_success_time", None)
        if coordinator is not None
        else None
    )

    return {
        "entry": {
            "title": entry.title,
            "version": entry.version,
            "domain": DOMAIN,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "gateway": {
            "url": config_entry_value(entry, CONF_URL),
            "reachable": data.reachable if data is not None else None,
            "version": data.version if data is not None else None,
            "latency_ms": (
                round(data.latency_ms, 1)
                if data is not None and data.latency_ms is not None
                else None
            ),
            "last_update_success": (
                coordinator.last_update_success if coordinator is not None else None
            ),
            "last_update_success_time": (
                last_success.isoformat() if last_success is not None else None
            ),
            "updated_at": (
                data.updated_at.isoformat() if data is not None else None
            ),
        },
        "models": {
            "total": len(models),
            "by_kind": dict(sorted(kinds.items())),
            "chat": len(data.chat_models) if data is not None else 0,
            "routing_groups": len(data.routing_groups) if data is not None else 0,
            "vision": sum(1 for model in models if model.supports_vision),
            "tools": sum(1 for model in models if model.supports_tools),
        },
        "quotas": {
            "items": len(quotas),
            "providers": sorted(
                {
                    str(item.get("provider"))
                    for item in raw_quotas
                    if item.get("provider")
                }
            ),
            "windows": quotas,
        },
        "usage": {
            "enabled": bool(config_entry_value(entry, CONF_ENABLE_USAGE, False)),
            "summary": _usage_summary(data.usage if data is not None else {}),
        },
    }
