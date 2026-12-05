"""Buttons for 2N devices: door opening and restart."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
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
    """Add a button per monostable switch, and a restart button."""
    coordinator = entry.runtime_data
    entities: list[ButtonEntity] = [
        TwoNOpenButton(coordinator, int(caps["switch"]))
        for caps in coordinator.capabilities.switches or []
        if caps.get("enabled") and caps.get("mode") == "monostable"
    ]
    entities.append(TwoNRestartButton(coordinator))
    async_add_entities(entities)


class TwoNOpenButton(TwoNEntity, ButtonEntity):
    """Fire a monostable switch (door strike) for its configured time."""

    _attr_translation_key = "open"

    def __init__(self, coordinator: TwoNCoordinator, switch: int) -> None:
        """Create the button for one switch."""
        super().__init__(coordinator, f"switch_{switch}_open")
        self._switch = switch
        self._attr_translation_placeholders = {"switch": str(switch)}

    async def async_press(self) -> None:
        """Open."""
        await self._async_call(
            self.coordinator.client.control_switch(self._switch, SwitchAction.TRIGGER)
        )


class TwoNRestartButton(TwoNEntity, ButtonEntity):
    """Restart the device."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: TwoNCoordinator) -> None:
        """Create the restart button."""
        super().__init__(coordinator, "restart")

    async def async_press(self) -> None:
        """Restart."""
        await self._async_call(self.coordinator.client.restart())
