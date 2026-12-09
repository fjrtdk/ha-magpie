"""Sensor platform for the Magpie integration.

Every value here comes from data the gateway actually reported through
:class:`~custom_components.magpie.coordinator.MagpieCoordinator`. Nothing is
estimated: the cost sensor only exists when the gateway reported a cost, and a
value is `unknown` rather than invented.

Quota sensors are created and removed dynamically, one per
:class:`~custom_components.magpie.coordinator.QuotaWindow`, so the entity set
follows the gateway's own list of subscription windows.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    CURRENCY_DOLLAR,
    PERCENTAGE,
    EntityCategory,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MagpieConfigEntry
from .const import slug
from .coordinator import MagpieCoordinator, MagpieData, QuotaWindow
from .entity import MagpieEntity, async_migrate_unique_ids, async_remove_orphaned_entities

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class MagpieSensorDescription(SensorEntityDescription):
    """Description of a gateway-wide telemetry sensor."""

    value_fn: Callable[[MagpieData], Any]
    attributes_fn: Callable[[MagpieData], dict[str, Any]] | None = None


def _usage_bucket(usage: dict) -> dict:
    """Return the newest daily bucket of a usage payload, or an empty dict."""
    series = usage.get("series") or []
    if not series:
        return {}
    bucket = series[-1]
    return bucket if isinstance(bucket, dict) else {}


def _daily_tokens(data: MagpieData) -> int | None:
    """Tokens (prompt + completion) recorded in the newest daily bucket."""
    bucket = _usage_bucket(data.usage)
    if not bucket:
        return None
    return int(bucket.get("input") or 0) + int(bucket.get("output") or 0)


def _daily_tokens_attributes(data: MagpieData) -> dict[str, Any]:
    """Break the daily token count down the way the gateway reported it."""
    bucket = _usage_bucket(data.usage)
    if not bucket:
        return {}
    return {
        "date": bucket.get("time"),
        "label": bucket.get("label"),
        "input": bucket.get("input"),
        "output": bucket.get("output"),
        "cache_read": bucket.get("cache_read"),
        "calls": bucket.get("calls"),
    }


def _reported_cost(data: MagpieData) -> float | None:
    """The cost the gateway reported, or None when it reported none."""
    value = data.usage.get("cost")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


SENSOR_DESCRIPTIONS: tuple[MagpieSensorDescription, ...] = (
    MagpieSensorDescription(
        key="latency",
        translation_key="latency",
        name="Latency",
        icon="mdi:timer-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: (
            None if data.latency_ms is None else round(data.latency_ms, 1)
        ),
    ),
    MagpieSensorDescription(
        key="model_count",
        translation_key="model_count",
        name="Model count",
        icon="mdi:format-list-bulleted",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: len(data.models),
        attributes_fn=lambda data: {"chat_models": len(data.chat_models)},
    ),
    MagpieSensorDescription(
        key="routing_group_count",
        translation_key="routing_group_count",
        name="Routing group count",
        icon="mdi:call-split",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: len(data.routing_groups),
    ),
    MagpieSensorDescription(
        key="daily_tokens",
        translation_key="daily_tokens",
        name="Daily tokens",
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_daily_tokens,
        attributes_fn=_daily_tokens_attributes,
    ),
    MagpieSensorDescription(
        key="cost",
        translation_key="cost",
        name="Estimated cost",
        icon="mdi:currency-usd",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY_DOLLAR,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=_reported_cost,
        attributes_fn=lambda data: {"period": data.usage.get("period")},
    ),
    MagpieSensorDescription(
        key="version",
        translation_key="version",
        name="Version",
        icon="mdi:information-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda data: data.version,
    ),
)


def _available_descriptions(data: MagpieData) -> list[MagpieSensorDescription]:
    """Return the sensors the gateway's payload can back.

    Daily tokens exists even before usage polling is enabled (it simply stays
    unknown). Cost only exists when the gateway itself reported a cost, so the
    integration never has to estimate one.
    """
    keys = {
        "latency",
        "model_count",
        "routing_group_count",
        "daily_tokens",
        "version",
    }
    if _reported_cost(data) is not None:
        keys.add("cost")
    return [description for description in SENSOR_DESCRIPTIONS if description.key in keys]


def _window_is_percentage(window: QuotaWindow) -> bool:
    """Return True when the gateway's used/remaining pair is a percentage.

    The gateway reports `used`/`remaining` as percent-like numbers (0..100)
    even when the window carries a `unit` such as `credits`; `amount`/`limit`
    carry the real resource. A window is a percentage when it has no unit at
    all, or when used + remaining adds up to 100.
    """
    if window.remaining is None:
        return False
    if window.unit is None:
        return True
    if window.used is None:
        return False
    return abs(float(window.used) + float(window.remaining) - 100) <= 0.5


def _window_unit(window: QuotaWindow) -> str | None:
    """Unit to display for a quota window."""
    if window.remaining is None:
        return None
    return PERCENTAGE if _window_is_percentage(window) else window.unit


def _window_limit(window: QuotaWindow) -> float | None:
    """The window's scale: used + remaining, else the limit the gateway gave."""
    if window.used is not None and window.remaining is not None:
        return window.used + window.remaining
    if window.limit is not None:
        return window.limit
    return None


def _provider_label(provider: str) -> str:
    """Human label for a provider id ("workbuddy-ai" -> "Workbuddy Ai")."""
    return provider.replace("-", " ").replace("_", " ").title()


def _account_label(account: str | None) -> str | None:
    """Short, readable label for an account (an email shows as its local part)."""
    if not account:
        return None
    label = account.strip()
    if "@" in label:
        label = label.split("@", 1)[0] or label
    return label or None


def _quota_name(window: QuotaWindow) -> str:
    """Entity name for a quota window, with the account when the gateway gave one."""
    label = window.name or "quota"
    if label.lower() == "balance":
        name = f"{_provider_label(window.provider)} balance"
    else:
        name = f"{_provider_label(window.provider)} {label}"
    account = _account_label(window.account)
    return f"{name} ({account})" if account else name


def _current_windows(coordinator: MagpieCoordinator) -> dict[str, QuotaWindow]:
    """Map the stable slug of each quota window key to the window."""
    return {slug(window.key): window for window in coordinator.quota_windows()}


@callback
def _async_remove_entity(
    hass: HomeAssistant, entry: MagpieConfigEntry, entity: Entity
) -> None:
    """Remove a dynamically created entity from the registry and state machine."""
    if entity.registry_entry is not None:
        er.async_get(hass).async_remove(entity.entity_id)
    entry.async_create_task(hass, entity.async_remove(force_remove=True))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MagpieConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Magpie sensors."""
    coordinator = entry.runtime_data

    static_sensors: dict[str, MagpieSensor] = {}

    @callback
    def _sync_static_sensors() -> None:
        """Add a sensor for every description the payload can now back.

        The cost sensor only exists once the gateway has reported a cost, so
        the set is re-evaluated on every coordinator update instead of only at
        setup.
        """
        wanted = _available_descriptions(coordinator.data or MagpieData())
        new_entities: list[Entity] = []
        for description in wanted:
            if description.key in static_sensors:
                continue
            sensor = MagpieSensor(coordinator, entry, description)
            static_sensors[description.key] = sensor
            new_entities.append(sensor)
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_sync_static_sensors))
    _sync_static_sensors()

    quota_sensors: dict[str, MagpieQuotaSensor] = {}

    @callback
    def _sync_quota_sensors() -> None:
        """Create a sensor for each window the gateway reports, drop the rest."""
        windows = _current_windows(coordinator)
        prefix = f"{entry.entry_id}_sensor_quota_"
        async_migrate_unique_ids(
            hass,
            entry,
            "sensor",
            prefix,
            {
                slug(window.legacy_key): key
                for key, window in windows.items()
                if window.legacy_key
            },
        )
        # Only a successful quota fetch may retire entities; after a failed one
        # the windows are the last good copy and nothing is removed.
        fresh = coordinator.data is not None and coordinator.data.quotas_fresh
        if fresh:
            async_remove_orphaned_entities(hass, entry, prefix, set(windows))
        new_entities: list[Entity] = []

        for key, window in windows.items():
            sensor = quota_sensors.get(key)
            if sensor is None:
                sensor = MagpieQuotaSensor(coordinator, entry, window)
                quota_sensors[key] = sensor
                new_entities.append(sensor)
            else:
                sensor.window = window

        if new_entities:
            _LOGGER.debug("Adding %d quota sensors", len(new_entities))
            async_add_entities(new_entities)

        for key in list(quota_sensors):
            if fresh and key not in windows:
                _LOGGER.debug("Removing quota sensor %s", key)
                _async_remove_entity(hass, entry, quota_sensors.pop(key))

    entry.async_on_unload(coordinator.async_add_listener(_sync_quota_sensors))
    _sync_quota_sensors()


class MagpieSensor(MagpieEntity, SensorEntity):
    """A gateway-wide telemetry sensor."""

    entity_description: MagpieSensorDescription

    def __init__(
        self,
        coordinator: MagpieCoordinator,
        entry: MagpieConfigEntry,
        description: MagpieSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, entry)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_sensor_{description.key}"

    @property
    def unique_id(self) -> str | None:
        """Return the unique id.

        MagpieEntity.build_unique_id is a helper *method*, which shadows the
        Entity.unique_id property the platform reads. Restore the property.
        """
        return self._attr_unique_id

    @property
    def native_value(self) -> Any:
        """Return the current value from the coordinator data."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the description's attributes for the current data."""
        if self.entity_description.attributes_fn is None or self.coordinator.data is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)


class MagpieQuotaSensor(MagpieEntity, SensorEntity):
    """Remaining amount of one quota window reported by the gateway."""

    _attr_icon = "mdi:gauge"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(
        self,
        coordinator: MagpieCoordinator,
        entry: MagpieConfigEntry,
        window: QuotaWindow,
    ) -> None:
        """Initialize the quota sensor."""
        super().__init__(coordinator, entry)
        self.window = window
        self._attr_unique_id = f"{entry.entry_id}_sensor_quota_{slug(window.key)}"
        self._attr_name = _quota_name(window)

    @property
    def unique_id(self) -> str | None:
        """Return the unique id (see MagpieSensor.unique_id)."""
        return self._attr_unique_id

    @property
    def native_value(self) -> float | None:
        """Return the remaining amount of the window."""
        return self.window.remaining

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return "%" for percentage windows, else the window's own unit."""
        return _window_unit(self.window)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the window details the gateway reported."""
        window = self.window
        return {
            "provider": window.provider,
            "plan": window.plan,
            "window": window.name,
            "remaining": window.remaining,
            "limit": _window_limit(window),
            "resets_at": window.resets_at.isoformat() if window.resets_at else None,
            "display": window.display,
            "aside": window.aside,
            "error": window.error,
        }
