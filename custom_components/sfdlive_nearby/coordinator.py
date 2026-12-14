"""Coordinator for SFD Live Nearby."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import REQUEST_TIMEOUT_SECONDS, SfdLiveClient, SfdLiveConfig, SfdLiveError
from .const import (
    CONF_LATITUDE,
    CONF_LONGITUDE,
    CONF_MAX_INCIDENTS,
    CONF_RADIUS_MI,
    CONF_SCAN_INTERVAL,
    DEFAULT_MAX_INCIDENTS,
    DEFAULT_RADIUS_MI,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class SfdLiveCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """DataUpdateCoordinator for SFD Live Nearby."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        config = _entry_config(entry)
        self.client = SfdLiveClient(async_get_clientsession(hass), config)
        scan_interval = int(_entry_value(entry, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))

        self._max_age = 2 * scan_interval + REQUEST_TIMEOUT_SECONDS
        self._last_success_monotonic: float | None = None
        self._cancel_expiry: Callable[[], None] | None = None
        self._stopped = False

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=scan_interval),
        )

    @property
    def data_is_fresh(self) -> bool:
        """Whether a successful local fetch is recent enough to expose."""
        return (
            not self._stopped
            and self.last_update_success
            and self._last_success_monotonic is not None
            and monotonic() - self._last_success_monotonic < self._max_age
        )

    @property
    def current_data(self) -> dict[str, Any] | None:
        """Do not expose the retained last-good snapshot as current data."""
        return self.data if self.data_is_fresh else None

    @callback
    def _cancel_freshness_expiry(self) -> None:
        if self._cancel_expiry is not None:
            self._cancel_expiry()
            self._cancel_expiry = None

    @callback
    def _async_expire_data(self, _now: datetime) -> None:
        """Publish unavailability even if no new polling result arrives."""
        self._cancel_expiry = None
        if self._stopped:
            return
        if self.last_update_success and not self.data_is_fresh:
            self.async_set_update_error(UpdateFailed("SFD Live data is stale"))
        elif self.last_update_success and self._last_success_monotonic is not None:
            # Event-loop timers may fire slightly early.
            remaining = self._max_age - (monotonic() - self._last_success_monotonic)
            self._cancel_expiry = async_call_later(
                self.hass, max(0, remaining), self._async_expire_data
            )

    async def async_shutdown(self) -> None:
        """Cancel the freshness timer on config-entry unload or shutdown."""
        self._stopped = True
        self._cancel_freshness_expiry()
        await super().async_shutdown()

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.client.async_get_nearby_incidents()
        except SfdLiveError as exc:
            self._cancel_freshness_expiry()
            # Let Home Assistant retain the last successful snapshot, mark
            # entities unavailable, retry setup/polling and log recovery.
            raise UpdateFailed(str(exc)) from exc

        self._last_success_monotonic = monotonic()
        self._cancel_freshness_expiry()
        if not self._stopped:
            self._cancel_expiry = async_call_later(
                self.hass, self._max_age, self._async_expire_data
            )
        return data


def _entry_config(entry: ConfigEntry) -> SfdLiveConfig:
    return SfdLiveConfig(
        latitude=float(_entry_value(entry, CONF_LATITUDE, 0.0)),
        longitude=float(_entry_value(entry, CONF_LONGITUDE, 0.0)),
        radius_mi=float(_entry_value(entry, CONF_RADIUS_MI, DEFAULT_RADIUS_MI)),
        max_incidents=int(_entry_value(entry, CONF_MAX_INCIDENTS, DEFAULT_MAX_INCIDENTS)),
    )


def _entry_value(entry: ConfigEntry, key: str, default: Any) -> Any:
    return entry.options.get(key, entry.data.get(key, default))
