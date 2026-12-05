"""Binary sensors for 2N devices: switch activity, inputs and motion.

Inputs, tamper contacts and motion detection only matter when something is
wired to the device or the camera watches a scene, which Home Assistant cannot
know beforehand. Their entities start disabled and are enabled automatically
the first time they show activity: an input active at setup or changing state
later, or a motion event. An entity the user disabled is never touched.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, SIGNAL_EVENT
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 0

_LOGGER = logging.getLogger(__name__)

MOTION_KEY = "motion"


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
    inputs = [
        str(port["port"]) for port in caps.ports or [] if port.get("type") == "input"
    ]
    entities += [TwoNInputSensor(coordinator, port) for port in inputs]
    motion = coordinator.events_enabled and caps.has_event("MotionDetected")
    if motion:
        entities.append(TwoNMotionSensor(coordinator))
    async_add_entities(entities)
    _async_watch_activity(hass, entry, inputs, motion=motion)


def _input_key(port: str) -> str:
    return f"io_{port}"


def _is_tamper(port: str) -> bool:
    return port.lower().endswith("tamper")


@callback
def _async_enable(hass: HomeAssistant, coordinator: TwoNCoordinator, key: str) -> None:
    """Enable an entity the integration disabled, now that it shows activity."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        Platform.BINARY_SENSOR, DOMAIN, f"{coordinator.capabilities.serial}_{key}"
    )
    if entity_id is None:
        return
    entry = registry.async_get(entity_id)
    if entry is None or entry.disabled_by is not er.RegistryEntryDisabler.INTEGRATION:
        return
    _LOGGER.info("Activity detected, enabling %s", entity_id)
    # Home Assistant reloads the config entry shortly after to add the entity.
    registry.async_update_entity(entity_id, disabled_by=None)


@callback
def _async_watch_activity(
    hass: HomeAssistant, entry: TwoNConfigEntry, inputs: list[str], *, motion: bool
) -> None:
    """Enable input and motion entities on their first activity."""
    coordinator = entry.runtime_data
    ports = coordinator.data.ports
    # Tamper contacts read 1 at rest on some modules: only a change counts.
    baseline: dict[str, Any] = {}
    for port in inputs:
        state = ports.get(port, {}).get("state")
        if state and not _is_tamper(port):
            _async_enable(hass, coordinator, _input_key(port))
        else:
            baseline[port] = state

    remove_listener: Callable[[], None] | None = None

    @callback
    def _async_coordinator_update() -> None:
        nonlocal remove_listener
        for port, state in list(baseline.items()):
            current = coordinator.data.ports.get(port, {}).get("state")
            if current is None:
                continue
            if state is None:
                baseline[port] = current
            elif current != state:
                del baseline[port]
                _async_enable(hass, coordinator, _input_key(port))
        if not baseline:
            _async_stop_watching()

    @callback
    def _async_stop_watching() -> None:
        nonlocal remove_listener
        if remove_listener is not None:
            remove_listener()
            remove_listener = None

    if baseline:
        remove_listener = coordinator.async_add_listener(_async_coordinator_update)
        entry.async_on_unload(_async_stop_watching)

    if motion:

        @callback
        def _async_device_event(name: str, params: dict[str, Any]) -> None:
            if name == "MotionDetected" and params.get("state") == "in":
                _async_enable(hass, coordinator, MOTION_KEY)

        entry.async_on_unload(
            async_dispatcher_connect(
                hass, SIGNAL_EVENT.format(entry.entry_id), _async_device_event
            )
        )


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

    # Enabled on the first activity, see the module docstring.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: TwoNCoordinator, port: str) -> None:
        """Create the sensor for one input."""
        super().__init__(coordinator, _input_key(port))
        self._port = port
        if _is_tamper(port):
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
    # Enabled on the first motion, see the module docstring.
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, MOTION_KEY)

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
