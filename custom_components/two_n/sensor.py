"""Sensors for 2N devices: call state, SIP registration, boot time."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 0

CALL_IDLE = "idle"
CALL_OTHER = "other"
# Most significant first: with several sessions, the most advanced one wins.
CALL_STATES = ["connected", "ringing", "connecting"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TwoNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors the device supports."""
    coordinator = entry.runtime_data
    caps = coordinator.capabilities
    entities: list[SensorEntity] = [TwoNBootTimeSensor(coordinator)]
    if caps.calls:
        entities.append(TwoNCallStateSensor(coordinator))
    entities += [
        TwoNSipRegistrationSensor(coordinator, int(account["account"]))
        for account in (coordinator.data.accounts if caps.phone else [])
        if account.get("registrationEnabled")
    ]
    async_add_entities(entities)


class TwoNBootTimeSensor(TwoNEntity, SensorEntity):
    """When the device last started."""

    _attr_translation_key = "boot_time"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "boot_time")

    @property
    def native_value(self) -> datetime | None:
        """Boot time derived from the uptime."""
        return self.coordinator.data.boot_time


class TwoNCallStateSensor(TwoNEntity, SensorEntity):
    """State of the device's calls."""

    _attr_translation_key = "call_state"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [CALL_IDLE, *CALL_STATES, CALL_OTHER]

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "call_state")

    def _session(self) -> dict[str, Any] | None:
        sessions = self.coordinator.data.calls
        for state in CALL_STATES:
            for session in sessions:
                if session.get("state") == state:
                    return session
        return sessions[0] if sessions else None

    @property
    def native_value(self) -> str:
        """Idle, connecting, ringing, connected or other."""
        session = self._session()
        if session is None:
            return CALL_IDLE
        state = session.get("state")
        return state if state in CALL_STATES else CALL_OTHER

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Direction and session of the reported call, never the peer."""
        session = self._session()
        if session is None:
            return {}
        return {
            "direction": session.get("direction"),
            "session": session.get("session"),
        }


class TwoNSipRegistrationSensor(TwoNEntity, SensorEntity):
    """Registration of a SIP account with its server."""

    _attr_translation_key = "sip_registration"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["registered", "unregistered", "disabled"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: TwoNCoordinator, account: int) -> None:
        """Create the sensor for one account."""
        super().__init__(coordinator, f"sip_{account}")
        self._account = account
        self._attr_translation_placeholders = {"account": str(account)}
        self._attr_entity_registry_enabled_default = bool(
            (self._data() or {}).get("enabled")
        )

    def _data(self) -> dict[str, Any] | None:
        for account in self.coordinator.data.accounts:
            if account.get("account") == self._account:
                return account
        return None

    @property
    def available(self) -> bool:
        """Unavailable when the last poll lacks this account."""
        return super().available and self._data() is not None

    @property
    def native_value(self) -> str:
        """Registered, unregistered, or disabled."""
        account = self._data() or {}
        if not account.get("enabled"):
            return "disabled"
        return "registered" if account.get("registered") else "unregistered"
