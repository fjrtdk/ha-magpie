"""Data coordinator for Magpie integration."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import (
    MagpieApiError,
    MagpieCannotConnect,
    MagpieClient,
    MagpieInvalidAuth,
    MagpieModel,
)
from .const import (
    CONF_ENABLE_USAGE,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MODELS_REFRESH_INTERVAL,
    config_entry_value,
    slug,
)

_LOGGER = logging.getLogger(__name__)


def account_ref(account: str | None, plan: str | None = None) -> str:
    """Return the unique_id fragment for a quota account.

    Accounts are usually emails, so new ids carry a short digest of the account
    instead of the address. Without an account the plan name (not PII) is used,
    exactly as before.
    """
    if account:
        return "acct_" + hashlib.sha256(account.strip().casefold().encode()).hexdigest()[:10]
    return slug(plan or "default")


@dataclass
class QuotaWindow:
    """Represents a quota window (subscription or balance item window)."""

    key: str  # Stable unique identifier (never contains the raw account)
    provider: str  # Provider ID
    plan: str | None = None  # Plan name
    account: str | None = None  # Account identifier (may be email)
    name: str = ""  # Window name
    used: float | None = None  # Used percentage (0-100)
    remaining: float | None = None  # Remaining percentage (0-100)
    limit: float | None = None  # Actual limit (from amount field)
    unit: str | None = None  # Unit (e.g., "API calls")
    display: str | None = None  # Human-readable display string
    resets_at: datetime | None = None  # When the window resets
    aside: bool = False  # True for secondary windows (hide by default)
    error: str | None = None  # Error message if window has an issue
    legacy_key: str = ""  # Pre-0.1.1 key (account slug in it); used to migrate unique_ids


@dataclass
class MagpieData:
    """Coordinator data for the Magpie integration."""

    reachable: bool = False  # Gateway is reachable
    latency_ms: float | None = None  # Gateway latency
    version: str | None = None  # Gateway version
    models: list[MagpieModel] = field(default_factory=list)  # Available models
    chat_models: list[str] = field(default_factory=list)  # Chat model IDs
    routing_groups: list[str] = field(default_factory=list)  # Routing group IDs
    quotas: list[dict] = field(default_factory=list)  # Raw quotas from API
    # True only when `quotas` came from a successful fetch in this update. On a
    # failed fetch `quotas` holds the last good copy and this stays False, so
    # platforms keep the quota entities instead of treating them as gone.
    quotas_fresh: bool = False
    usage: dict = field(default_factory=dict)  # Usage statistics
    providers: dict = field(default_factory=dict)  # Provider information
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class MagpieCoordinator(DataUpdateCoordinator[MagpieData]):
    """Coordinator for Magpie gateway data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry,
        client: MagpieClient,
    ):
        """Initialize the coordinator.
        
        Args:
            hass: Home Assistant instance
            entry: Config entry
            client: Magpie client instance
        """
        self.entry = entry
        self.client = client
        
        scan_interval_seconds = config_entry_value(
            entry,
            CONF_SCAN_INTERVAL,
            DEFAULT_SCAN_INTERVAL,
        )
        
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval_seconds),
        )

        self._last_models_update: datetime | None = None
        self._cached_models: list[MagpieModel] | None = None
        self._last_quotas: list[dict] = []

    async def _async_update_data(self) -> MagpieData:
        """Fetch data from the gateway.
        
        Always fetches: hello (latency + version) and quotas
        Sometimes fetches: models (cached for MODELS_REFRESH_INTERVAL)
        Conditionally fetches: usage (only if CONF_ENABLE_USAGE is true)
        """
        data = MagpieData()

        # Always fetch hello for liveness and version
        try:
            hello_start = asyncio.get_event_loop().time()
            hello = await self.client.async_hello()
            hello_end = asyncio.get_event_loop().time()
            
            data.reachable = True
            data.latency_ms = (hello_end - hello_start) * 1000
            data.version = hello.get("version")
        except MagpieCannotConnect as e:
            # DataUpdateCoordinator logs the UpdateFailed once per outage.
            _LOGGER.debug("Gateway unreachable: %s", e)
            raise UpdateFailed(f"Cannot reach gateway: {e}") from e
        except MagpieInvalidAuth as e:
            raise ConfigEntryAuthFailed(f"Gateway rejected the API key: {e}") from e
        except MagpieApiError as e:
            raise UpdateFailed(f"Gateway error: {e}") from e

        # Fetch models (with caching)
        try:
            await self._async_update_models(data)
        except MagpieInvalidAuth as e:
            raise ConfigEntryAuthFailed(f"Gateway rejected the API key: {e}") from e
        except Exception as e:
            _LOGGER.warning("Failed to update models, using cached: %s", e)
            if self._cached_models is not None:
                data.models = self._cached_models
                data.chat_models = [m.id for m in self._cached_models if m.is_chat]
                data.routing_groups = [
                    m.id
                    for m in self._cached_models
                    if m.is_routing_group
                ]

        # Fetch quotas. A failed fetch keeps the last good quotas so the quota
        # and rate-limit entities survive a blip; they are only dropped after a
        # successful fetch that no longer lists them.
        try:
            quotas_response = await self.client.async_quotas()
            quotas = quotas_response.get("data", [])
            data.quotas = quotas if isinstance(quotas, list) else []
            data.quotas_fresh = True
            self._last_quotas = data.quotas
        except MagpieInvalidAuth as e:
            raise ConfigEntryAuthFailed(f"Gateway rejected the API key: {e}") from e
        except Exception as e:
            _LOGGER.warning("Failed to fetch quotas, keeping the last known ones: %s", e)
            data.quotas = self._last_quotas

        # Fetch usage (conditional)
        if config_entry_value(self.entry, CONF_ENABLE_USAGE, False):
            try:
                usage = await self.client.async_usage("7d")
                data.usage = usage
            except MagpieInvalidAuth as e:
                raise ConfigEntryAuthFailed(f"Gateway rejected the API key: {e}") from e
            except Exception as e:
                _LOGGER.warning("Failed to fetch usage: %s", e)

        data.updated_at = datetime.now(timezone.utc)
        return data

    async def _async_update_models(self, data: MagpieData) -> None:
        """Update models if cache is stale."""
        now = datetime.now(timezone.utc)
        
        # Check if cache is still valid
        if (
            self._last_models_update is not None
            and (now - self._last_models_update).total_seconds() < MODELS_REFRESH_INTERVAL
            and self._cached_models is not None
        ):
            data.models = self._cached_models
            data.chat_models = [m.id for m in self._cached_models if m.is_chat]
            data.routing_groups = [m.id for m in self._cached_models if m.is_routing_group]
            return

        # Fetch fresh models
        models = await self.client.async_get_models("all")
        self._cached_models = models
        self._last_models_update = now

        data.models = models
        data.chat_models = [m.id for m in models if m.is_chat]
        data.routing_groups = [m.id for m in models if m.is_routing_group]

    async def async_refresh_models(self) -> None:
        """Force a refresh of the model list."""
        self._last_models_update = None
        self._cached_models = None
        await self.async_refresh()

    @property
    def chat_model_ids(self) -> list[str]:
        """Get list of chat model IDs."""
        return self.data.chat_models if self.data else []

    @property
    def routing_group_ids(self) -> list[str]:
        """Get list of routing group IDs."""
        return self.data.routing_groups if self.data else []

    def quota_windows(self) -> list[QuotaWindow]:
        """Generate QuotaWindow objects from the quotas data.
        
        Returns:
            Flattened list of QuotaWindow objects with stable keys
        """
        if not self.data:
            return []

        windows: list[QuotaWindow] = []
        # Collisions are counted separately for the new and the legacy key so
        # each window's legacy key is exactly what 0.1.0 generated for it.
        key_counts: dict[str, int] = {}
        legacy_counts: dict[str, int] = {}

        def unique(base: str, counts: dict[str, int], *, always_suffix: bool = False) -> str:
            counts[base] = counts.get(base, -1) + 1
            if counts[base] > 0 or always_suffix:
                return f"{base}_{counts[base]}"
            return base

        for item in self.data.quotas:
            provider = item.get("provider", "unknown")
            plan = item.get("plan")
            account = item.get("user")  # Email, PII - should be redacted in diagnostics
            kind = item.get("kind", "subscription")
            windows_list = item.get("windows", [])
            error = item.get("error")

            who = account_ref(account, plan)
            legacy_who = slug(account or plan or "default")

            if kind == "balance":
                # Balance items have no windows, create one for the item itself
                if error or not windows_list:
                    windows.append(
                        QuotaWindow(
                            key=unique(f"{provider}:balance:{who}", key_counts),
                            legacy_key=unique(
                                f"{provider}:balance:{legacy_who}", legacy_counts
                            ),
                            provider=provider,
                            plan=plan,
                            account=account,
                            name="balance",
                            remaining=None,
                            error=error,
                        )
                    )
            elif error and not windows_list:
                # A provider that failed to report (expired key, upstream 429)
                # still has to be visible, otherwise the outage is silent.
                windows.append(
                    QuotaWindow(
                        key=unique(f"{provider}:{who}:error", key_counts, always_suffix=True),
                        legacy_key=unique(
                            f"{provider}:{legacy_who}:error",
                            legacy_counts,
                            always_suffix=True,
                        ),
                        provider=provider,
                        plan=plan,
                        account=account,
                        name="error",
                        error=error,
                    )
                )
            else:
                # Subscription items have multiple windows
                for window in windows_list:
                    window_name = window.get("name", "unknown")

                    # Parse reset time
                    resets_at_str = window.get("resetsAt")
                    resets_at = None
                    if resets_at_str:
                        try:
                            resets_at = datetime.fromisoformat(resets_at_str.replace("Z", "+00:00"))
                        except (ValueError, AttributeError):
                            pass

                    windows.append(
                        QuotaWindow(
                            key=unique(f"{provider}:{who}:{slug(window_name)}", key_counts),
                            legacy_key=unique(
                                f"{provider}:{legacy_who}:{slug(window_name)}",
                                legacy_counts,
                            ),
                            provider=provider,
                            plan=plan,
                            account=account,
                            name=window_name,
                            used=window.get("used"),
                            remaining=window.get("remaining"),
                            limit=window.get("limit"),
                            unit=window.get("unit"),
                            display=window.get("display"),
                            resets_at=resets_at,
                            aside=window.get("aside", False),
                        )
                    )

        return windows

    def provider_limits(self) -> dict[str, dict]:
        """Extract provider-level limits from quotas."""
        providers = {}

        for window in self.quota_windows():
            if window.provider not in providers:
                providers[window.provider] = {
                    "windows": [],
                }
            providers[window.provider]["windows"].append(window)

        return providers
