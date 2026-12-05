"""Binary sensors for 2N devices: switch activity and inputs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SIGNAL_EVENT
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TwoNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor per enabled switch and per input."""
    coordinator = entry.runtime_data
    caps = coordinator.capabilities
    entities: list[BinarySensorEntity] = [
        TwoNSwitchActiveSensor(coordinator, int(sw["switch"]))
        for sw in caps.switches or []
        if sw.get("enabled")
    ]
    entities += [
        TwoNInputSensor(coordinator, str(port["port"]))
        for port in caps.ports or []
        if port.get("type") == "input"
    ]
    if coordinator.events_enabled and caps.has_event("MotionDetected"):
        entities.append(TwoNMotionSensor(coordinator))
    async_add_entities(entities)


class TwoNSwitchActiveSensor(TwoNEntity, BinarySensorEntity):
    """On while a 2N switch is active (door strike energised...)."""

    _attr_translation_key = "switch_active"

    def __init__(self, coordinator: TwoNCoordinator, switch: int) -> None:
        """Create the sensor for one switch."""
        super().__init__(coordinator, f"switch_{switch}_active")
        self._switch = switch
        self._attr_translation_placeholders = {"switch": str(switch)}

    @property
    def available(self) -> bool:
        """Unavailable when the last poll lacks this switch."""
        return super().available and self._switch in self.coordinator.data.switches

    @property
    def is_on(self) -> bool:
        """Whether the switch is active."""
        return bool(self.coordinator.data.switches[self._switch].get("active"))


class TwoNInputSensor(TwoNEntity, BinarySensorEntity):
    """A physical or logical input of the device."""

    def __init__(self, coordinator: TwoNCoordinator, port: str) -> None:
        """Create the sensor for one input."""
        super().__init__(coordinator, f"io_{port}")
        self._port = port
        if port.lower().endswith("tamper"):
            self._attr_translation_key = "tamper"
            self._attr_device_class = BinarySensorDeviceClass.TAMPER
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
        else:
            self._attr_translation_key = "input"
        self._attr_translation_placeholders = {"port": port}

    @property
    def available(self) -> bool:
        """Unavailable when the last poll lacks this port."""
        return super().available and self._port in self.coordinator.data.ports

    @property
    def is_on(self) -> bool:
        """Whether the input is active."""
        return bool(self.coordinator.data.ports[self._port].get("state"))


class TwoNMotionSensor(TwoNEntity, BinarySensorEntity):
    """Camera motion detection, from real-time events only."""

    _attr_translation_key = "motion"
    _attr_device_class = BinarySensorDeviceClass.MOTION
    _attr_is_on = False

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "motion")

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
        if name == "MotionDetected" and params.get("state") in ("in", "out"):
            self._attr_is_on = params["state"] == "in"
            self.async_write_ha_state()
