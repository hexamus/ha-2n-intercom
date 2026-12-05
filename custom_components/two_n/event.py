"""Event entities for 2N devices: doorbell and access attempts."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SIGNAL_EVENT
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 0

# 2N event -> (event type when valid, event type when not)
CREDENTIAL_EVENTS = {
    "CodeEntered": ("code_valid", "code_invalid"),
    "CardEntered": ("card_valid", "card_invalid"),
    "FingerEntered": ("fingerprint_valid", "fingerprint_invalid"),
    "MobKeyEntered": ("mobile_key_valid", "mobile_key_invalid"),
}
USER_EVENTS = {
    "UserAuthenticated": "user_authenticated",
    "UserRejected": "user_rejected",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TwoNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add event entities when real-time events are on."""
    coordinator = entry.runtime_data
    if not coordinator.events_enabled:
        return
    caps = coordinator.capabilities
    entities: list[EventEntity] = []
    if caps.has_event("KeyPressed"):
        entities.append(TwoNDoorbellEvent(coordinator))
    if caps.has_event(*CREDENTIAL_EVENTS, *USER_EVENTS):
        entities.append(TwoNAccessEvent(coordinator))
    async_add_entities(entities)


class TwoNEventEntity(TwoNEntity, EventEntity):
    """Event entity fed by the device event log."""

    def __init__(self, coordinator: TwoNCoordinator, key: str) -> None:
        """Create the entity."""
        super().__init__(coordinator, key)
        self._attr_translation_key = key

    async def async_added_to_hass(self) -> None:
        """Listen to device events."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_EVENT.format(self.coordinator.config_entry.entry_id),
                self._async_device_event,
            )
        )

    @callback
    def _async_device_event(self, name: str, params: dict[str, Any]) -> None:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        """Events are independent of the last poll."""
        return True


class TwoNDoorbellEvent(TwoNEventEntity):
    """A call button (quick dial button) was pressed."""

    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_event_types = ["ring"]

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the doorbell."""
        super().__init__(coordinator, "doorbell")

    @callback
    def _async_device_event(self, name: str, params: dict[str, Any]) -> None:
        # Quick dial buttons are reported as "%1", "%2"...; plain keypad
        # digits are ignored so that typed PIN codes never show up.
        key = str(params.get("key", ""))
        if name == "KeyPressed" and key.startswith("%"):
            self._trigger_event("ring", {"button": key[1:]})
            self.async_write_ha_state()


class TwoNAccessEvent(TwoNEventEntity):
    """A code, card, fingerprint or mobile key was presented."""

    _attr_event_types = sorted(
        {t for pair in CREDENTIAL_EVENTS.values() for t in pair}
        | set(USER_EVENTS.values())
    )

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the access event entity."""
        super().__init__(coordinator, "access")

    @callback
    def _async_device_event(self, name: str, params: dict[str, Any]) -> None:
        if name in CREDENTIAL_EVENTS:
            valid, invalid = CREDENTIAL_EVENTS[name]
            event_type = valid if params.get("valid") else invalid
        elif name in USER_EVENTS:
            event_type = USER_EVENTS[name]
        else:
            return
        attributes: dict[str, Any] = {
            key: params[key] for key in ("direction", "reader") if key in params
        }
        if "name" in params:
            attributes["user"] = params["name"]
        self._trigger_event(event_type, attributes)
        self.async_write_ha_state()
