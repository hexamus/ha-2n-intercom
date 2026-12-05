"""Polling coordinator for a 2N device."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    TwoNAuthError,
    TwoNClient,
    TwoNError,
    TwoNNotSupportedError,
    TwoNPermissionError,
)
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

# Boot time is derived from upTime; ignore drifts smaller than this.
BOOT_TIME_TOLERANCE = timedelta(seconds=10)

type TwoNConfigEntry = ConfigEntry[TwoNCoordinator]


@dataclass(slots=True)
class TwoNCapabilities:
    """What the device offers to this account; read once at setup.

    ``None`` means the account cannot use that API service, or the model
    does not have it.
    """

    info: dict[str, Any]
    switches: list[dict[str, Any]] | None = None
    ports: list[dict[str, Any]] | None = None
    camera: dict[str, Any] | None = None
    events: list[str] | None = None
    phone: bool = False
    calls: bool = False

    @property
    def serial(self) -> str:
        """Device serial number."""
        return str(self.info["serialNumber"])

    def has_event(self, *names: str) -> bool:
        """Whether the device reports any of these events."""
        return bool(self.events) and any(name in (self.events or ()) for name in names)


@dataclass(slots=True)
class TwoNStatus:
    """State refreshed on every poll."""

    boot_time: datetime | None = None
    switches: dict[int, dict[str, Any]] = field(default_factory=dict)
    ports: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)
    accounts: list[dict[str, Any]] = field(default_factory=list)


async def _optional[T](call: Callable[[], Awaitable[T]]) -> T | None:
    """Return ``None`` when the account or the model lacks this service."""
    try:
        return await call()
    except (TwoNPermissionError, TwoNNotSupportedError) as err:
        _LOGGER.debug("Service unavailable: %s", err)
        return None


class TwoNCoordinator(DataUpdateCoordinator[TwoNStatus]):
    """Fetch the device state at a fixed interval."""

    config_entry: TwoNConfigEntry
    capabilities: TwoNCapabilities
    # Set at setup: real-time events are on and the device reports events.
    events_enabled: bool = False

    def __init__(
        self, hass: HomeAssistant, entry: TwoNConfigEntry, client: TwoNClient
    ) -> None:
        """Create the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client

    async def _async_setup(self) -> None:
        """Read the device capabilities once."""
        client = self.client
        try:
            info = await client.get_system_info()
            camera = await _optional(client.get_camera_caps)
            self.capabilities = TwoNCapabilities(
                info=info,
                switches=await _optional(client.get_switch_caps),
                ports=await _optional(client.get_io_caps),
                camera=camera if camera and camera.get("jpegResolution") else None,
                events=await _optional(client.get_log_caps),
                phone=await _optional(client.get_phone_status) is not None,
                calls=await _optional(client.get_call_status) is not None,
            )
        except TwoNAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except TwoNError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_update_data(self) -> TwoNStatus:
        """Fetch the current state."""
        caps = self.capabilities
        client = self.client
        status = TwoNStatus()
        try:
            system = await client.get_system_status()
            if caps.switches is not None:
                status.switches = {
                    s["switch"]: s for s in await client.get_switch_status()
                }
            if caps.ports is not None:
                status.ports = {p["port"]: p for p in await client.get_io_status()}
            if caps.calls:
                status.calls = await client.get_call_status()
            if caps.phone:
                status.accounts = await client.get_phone_status()
        except TwoNAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except TwoNError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err

        status.boot_time = self._boot_time(system)
        return status

    def _boot_time(self, system: dict[str, Any]) -> datetime | None:
        if "upTime" not in system:
            return None
        boot = dt_util.utcnow().replace(microsecond=0) - timedelta(
            seconds=int(system["upTime"])
        )
        previous = self.data.boot_time if self.data else None
        if previous and abs(boot - previous) < BOOT_TIME_TOLERANCE:
            return previous
        return boot
