"""The 2N integration."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_PROTOCOL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from .api import Protocol, TwoNError
from .connection import async_detect_device, create_client
from .const import CONF_ENABLE_EVENTS, DEFAULT_ENABLE_EVENTS, DOMAIN, MANUFACTURER
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .events import TwoNEventListener

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: TwoNConfigEntry) -> bool:
    """Set up a 2N device from a config entry."""
    if entry.data.get(CONF_PROTOCOL) == Protocol.HTTP:
        await _async_try_https(hass, entry)
    _async_update_http_issue(hass, entry)

    client = create_client(hass, entry.data)
    coordinator = TwoNCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    caps = coordinator.capabilities
    if entry.unique_id and caps.serial != entry.unique_id:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="wrong_device",
            translation_placeholders={"host": client.config.host},
        )

    info = caps.info
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, caps.serial)},
        connections=(
            {(dr.CONNECTION_NETWORK_MAC, dr.format_mac(info["macAddr"]))}
            if info.get("macAddr")
            else set()
        ),
        manufacturer=MANUFACTURER,
        model=info.get("variant"),
        name=info.get("deviceName") or info.get("variant"),
        serial_number=caps.serial,
        hw_version=info.get("hwVersion"),
        sw_version=info.get("swVersion"),
        configuration_url=str(client.config.base_url),
    )

    coordinator.events_enabled = bool(caps.events) and entry.options.get(
        CONF_ENABLE_EVENTS, DEFAULT_ENABLE_EVENTS
    )
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if coordinator.events_enabled:
        listener = TwoNEventListener(hass, entry, coordinator)
        listener.async_start()
        entry.async_on_unload(listener.async_stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TwoNConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: TwoNConfigEntry) -> None:
    """Clean up what outlives the entry."""
    ir.async_delete_issue(hass, DOMAIN, f"insecure_http_{entry.entry_id}")


async def _async_try_https(hass: HomeAssistant, entry: TwoNConfigEntry) -> None:
    """Move an HTTP entry to HTTPS as soon as the device offers it."""
    try:
        device = await async_detect_device(
            hass, entry.data, protocols=(Protocol.HTTPS,)
        )
    except TwoNError:
        return
    if device.serial != entry.unique_id:
        return
    _LOGGER.info("%s now answers over HTTPS, switching to it", entry.title)
    hass.config_entries.async_update_entry(entry, data=device.entry_data())


def _async_update_http_issue(hass: HomeAssistant, entry: TwoNConfigEntry) -> None:
    """Warn while the device is only reachable over plain HTTP."""
    issue_id = f"insecure_http_{entry.entry_id}"
    if entry.data.get(CONF_PROTOCOL) == Protocol.HTTP:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="insecure_http",
            translation_placeholders={"title": entry.title},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
