"""Base entity for the 2N integration."""

from __future__ import annotations

from collections.abc import Awaitable

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import TwoNError
from .const import DOMAIN
from .coordinator import TwoNCoordinator


class TwoNEntity(CoordinatorEntity[TwoNCoordinator]):
    """An entity attached to a 2N device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TwoNCoordinator, key: str) -> None:
        """Bind the entity to the device; ``key`` makes the unique ID."""
        super().__init__(coordinator)
        serial = coordinator.capabilities.serial
        self._attr_unique_id = f"{serial}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, serial)})

    async def _async_call(self, call: Awaitable[object]) -> None:
        """Run a device command, report failures, then refresh the state."""
        try:
            await call
        except TwoNError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.coordinator.async_request_refresh()
