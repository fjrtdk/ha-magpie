"""Binary sensor platform for the Magpie integration.

Two things are derived here, and only when the gateway's own payload supports
them: whether the gateway answers at all, and whether a provider has run out of
quota (remaining <= 0) or reported a 429. Nothing else is guessed.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MagpieConfigEntry
from .const import slug
from .coordinator import MagpieCoordinator, QuotaWindow
from .entity import MagpieEntity, async_remove_orphaned_entities

_LOGGER = logging.getLogger(__name__)

REACHABLE_DESCRIPTION = BinarySensorEntityDescription(
    key="reachable",
    translation_key="reachable",
    name="Reachable",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


def _provider_label(provider: str) -> str:
    """Human label for a provider id ("workbuddy-ai" -> "Workbuddy Ai")."""
    return provider.replace("-", " ").replace("_", " ").title()


def _mentions_rate_limit(error: str | None) -> bool:
    """Return True when an error string says the provider rate limited us."""
    return bool(error) and "429" in str(error)


def _rate_limit_summary(
    windows: list[QuotaWindow],
) -> tuple[bool, datetime | None] | None:
    """Return (rate limited, resets_at) for a provider, or None if not derivable.

    Derivable means at least one window carries a remaining value, or an error
    that names a 429. Opaque balance rows (no windows, no numeric remaining)
    cannot answer the question, so they get no entity.
    """
    if not windows:
        return None

    errored = [window for window in windows if _mentions_rate_limit(window.error)]
    exhausted = [
        window
        for window in windows
        if window.remaining is not None and window.remaining <= 0
    ]
    if not errored and not exhausted and not any(
        window.remaining is not None for window in windows
    ):
        return None

    limited = bool(errored or exhausted)
    relevant = errored + exhausted if limited else windows
    resets = [window.resets_at for window in relevant if window.resets_at is not None]
    if not resets:
        resets = [window.resets_at for window in windows if window.resets_at is not None]

    return limited, (min(resets) if resets else None)


def _windows_by_provider(
    coordinator: MagpieCoordinator,
) -> dict[str, list[QuotaWindow]]:
    """Group the coordinator's quota windows by provider."""
    grouped: dict[str, list[QuotaWindow]] = {}
    for window in coordinator.quota_windows():
        grouped.setdefault(window.provider, []).append(window)
    return grouped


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
    """Set up the Magpie binary sensors."""
    coordinator = entry.runtime_data

    async_add_entities([MagpieReachableBinarySensor(coordinator, entry)])

    provider_sensors: dict[str, MagpieProviderRateLimitSensor] = {}

    @callback
    def _sync_provider_sensors() -> None:
        """Keep one rate-limit sensor per provider the payload can speak for."""
        grouped = _windows_by_provider(coordinator)
        # Only a successful quota fetch may retire entities (see sensor.py).
        fresh = coordinator.data is not None and coordinator.data.quotas_fresh
        if fresh:
            async_remove_orphaned_entities(
                hass,
                entry,
                f"{entry.entry_id}_binary_sensor_rate_limit_",
                {
                    slug(provider)
                    for provider, windows in grouped.items()
                    if _rate_limit_summary(windows) is not None
                },
            )
        new_entities: list[Entity] = []

        for provider, windows in grouped.items():
            if _rate_limit_summary(windows) is None:
                continue
            key = slug(provider)
            if key not in provider_sensors:
                sensor = MagpieProviderRateLimitSensor(coordinator, entry, provider)
                provider_sensors[key] = sensor
                new_entities.append(sensor)

        if new_entities:
            async_add_entities(new_entities)

        for key, sensor in list(provider_sensors.items()):
            if fresh and _rate_limit_summary(grouped.get(sensor.provider, [])) is None:
                _async_remove_entity(hass, entry, provider_sensors.pop(key))

    entry.async_on_unload(coordinator.async_add_listener(_sync_provider_sensors))
    _sync_provider_sensors()


class MagpieReachableBinarySensor(MagpieEntity, BinarySensorEntity):
    """Whether the gateway answered the last telemetry poll."""

    entity_description = REACHABLE_DESCRIPTION

    def __init__(
        self, coordinator: MagpieCoordinator, entry: MagpieConfigEntry
    ) -> None:
        """Initialize the reachability sensor."""
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_binary_sensor_reachable"

    @property
    def unique_id(self) -> str | None:
        """Return the unique id.

        MagpieEntity.build_unique_id is a helper *method*, which shadows the
        Entity.unique_id property the platform reads. Restore the property.
        """
        return self._attr_unique_id

    @property
    def available(self) -> bool:
        """Always available: this sensor is how the outage becomes visible."""
        return True

    @property
    def is_on(self) -> bool:
        """Return True only while the gateway is answering."""
        data = self.coordinator.data
        if data is None:
            return False
        return bool(data.reachable) and self.coordinator.last_update_success


class MagpieProviderRateLimitSensor(MagpieEntity, BinarySensorEntity):
    """Whether a provider has exhausted its quota or answered 429."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:speedometer-slow"

    def __init__(
        self, coordinator: MagpieCoordinator, entry: MagpieConfigEntry, provider: str
    ) -> None:
        """Initialize the provider rate-limit sensor."""
        super().__init__(coordinator, entry)
        self.provider = provider
        self._attr_unique_id = (
            f"{entry.entry_id}_binary_sensor_rate_limit_{slug(provider)}"
        )
        self._attr_name = f"{_provider_label(provider)} rate limit"

    @property
    def unique_id(self) -> str | None:
        """Return the unique id (see MagpieReachableBinarySensor.unique_id)."""
        return self._attr_unique_id

    def _summary(self) -> tuple[bool, datetime | None] | None:
        """Return this provider's rate-limit summary from the current data."""
        if self.coordinator.data is None:
            return None
        return _rate_limit_summary(
            _windows_by_provider(self.coordinator).get(self.provider, [])
        )

    @property
    def is_on(self) -> bool | None:
        """Return True when the provider is rate limiting us."""
        summary = self._summary()
        return None if summary is None else summary[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the provider and when the limit is expected to reset."""
        summary = self._summary()
        resets_at = summary[1] if summary else None
        return {
            "provider": self.provider,
            "resets_at": resets_at.isoformat() if resets_at else None,
        }
