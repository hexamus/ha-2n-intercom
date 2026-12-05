"""Switches for 2N devices: bistable switches and logical outputs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import SwitchAction
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TwoNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add bistable switches and outputs."""
    coordinator = entry.runtime_data
    caps = coordinator.capabilities
    entities: list[SwitchEntity] = [
        TwoNBistableSwitch(coordinator, int(sw["switch"]))
        for sw in caps.switches or []
        if sw.get("enabled") and sw.get("mode") == "bistable"
    ]
    entities += [
        TwoNOutputSwitch(coordinator, str(port["port"]))
        for port in caps.ports or []
        if port.get("type") == "output"
    ]
    async_add_entities(entities)


class TwoNBistableSwitch(TwoNEntity, SwitchEntity):
    """A switch configured as bistable on the device."""

    _attr_translation_key = "switch"

    def __init__(self, coordinator: TwoNCoordinator, switch: int) -> None:
        """Create the entity for one switch."""
        super().__init__(coordinator, f"switch_{switch}")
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

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate."""
        await self._async_call(
            self.coordinator.client.control_switch(self._switch, SwitchAction.ON)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deactivate."""
        await self._async_call(
            self.coordinator.client.control_switch(self._switch, SwitchAction.OFF)
        )


class TwoNOutputSwitch(TwoNEntity, SwitchEntity):
    """A logical output (relay, output, LED...).

    Disabled by default: outputs are usually driven by the device's own
    switches, and toggling them by hand bypasses that logic.
    """

    _attr_translation_key = "output"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: TwoNCoordinator, port: str) -> None:
        """Create the entity for one output."""
        super().__init__(coordinator, f"io_{port}")
        self._port = port
        self._attr_translation_placeholders = {"port": port}

    @property
    def available(self) -> bool:
        """Unavailable when the last poll lacks this port."""
        return super().available and self._port in self.coordinator.data.ports

    @property
    def is_on(self) -> bool:
        """Whether the output is on."""
        return bool(self.coordinator.data.ports[self._port].get("state"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the output on."""
        await self._async_call(self.coordinator.client.set_output(self._port, True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the output off."""
        await self._async_call(self.coordinator.client.set_output(self._port, False))
