"""Diagnostics support for the 2N integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import TwoNConfigEntry

TO_REDACT = {
    CONF_HOST,
    CONF_PASSWORD,
    CONF_USERNAME,
    "serialNumber",
    "macAddr",
    "bootUuid",
    "sipNumber",
    "peer",
    "number",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TwoNConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry, without personal data."""
    coordinator = entry.runtime_data
    return async_redact_data(
        {
            "entry": {
                "title": entry.title,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "capabilities": asdict(coordinator.capabilities),
            "status": asdict(coordinator.data) if coordinator.data else None,
        },
        TO_REDACT,
    )
