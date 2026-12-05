"""Build a 2N client from a config entry and detect how to reach a device.

HTTPS is always tried first; plain HTTP is used only when HTTPS does not
answer at all. A rejected certificate never falls back to HTTP, which would
silently downgrade the connection.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.const import (
    CONF_AUTHENTICATION,
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_PROTOCOL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    AuthMethod,
    ConnectionConfig,
    Protocol,
    TwoNAuthError,
    TwoNClient,
    TwoNConnectionError,
    TwoNError,
    TwoNInvalidResponseError,
    TwoNSSLError,
)


@dataclass(frozen=True, slots=True)
class DetectedDevice:
    """A device reached and authenticated, with the settings that worked."""

    client: TwoNClient
    info: dict[str, Any]

    @property
    def serial(self) -> str:
        """Serial number, used as the config entry unique ID."""
        return str(self.info["serialNumber"])

    @property
    def title(self) -> str:
        """Default config entry title."""
        return str(self.info.get("deviceName") or self.info.get("variant") or "2N")

    def entry_data(self) -> dict[str, Any]:
        """Config entry data describing the working connection."""
        config = self.client.config
        return {
            CONF_HOST: config.host,
            CONF_PORT: config.port,
            CONF_USERNAME: config.username,
            CONF_PASSWORD: config.password,
            CONF_VERIFY_SSL: config.verify_ssl,
            CONF_PROTOCOL: str(config.protocol),
            CONF_AUTHENTICATION: str(config.auth_method),
        }


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> TwoNClient:
    """Create a client from config entry data."""
    verify_ssl = bool(data.get(CONF_VERIFY_SSL, False))
    return TwoNClient(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        ConnectionConfig(
            host=data[CONF_HOST],
            port=data.get(CONF_PORT),
            username=data[CONF_USERNAME],
            password=data[CONF_PASSWORD],
            protocol=Protocol(data.get(CONF_PROTOCOL, Protocol.HTTPS)),
            verify_ssl=verify_ssl,
            auth_method=AuthMethod(data.get(CONF_AUTHENTICATION, AuthMethod.DIGEST)),
        ),
    )


async def async_detect_device(
    hass: HomeAssistant,
    data: Mapping[str, Any],
    protocols: tuple[Protocol, ...] = (Protocol.HTTPS, Protocol.HTTP),
) -> DetectedDevice:
    """Find a working protocol, then a working authentication scheme.

    Raises the last ``TwoNError`` met when nothing works.
    """
    info: dict[str, Any] | None = None
    protocol = protocols[0]
    last_error: TwoNError = TwoNConnectionError("No protocol to try")
    for protocol in protocols:
        try:
            info = await create_client(
                hass, {**data, CONF_PROTOCOL: protocol}
            ).get_system_info()
        except TwoNSSLError:
            raise
        except (TwoNConnectionError, TwoNInvalidResponseError) as err:
            last_error = err
            continue
        break
    if info is None:
        raise last_error
    if "serialNumber" not in info:
        raise TwoNInvalidResponseError("system/info has no serial number")

    for auth in (AuthMethod.DIGEST, AuthMethod.BASIC):
        client = create_client(
            hass, {**data, CONF_PROTOCOL: protocol, CONF_AUTHENTICATION: auth}
        )
        try:
            await client.validate_credentials()
        except TwoNAuthError as err:
            last_error = err
            continue
        return DetectedDevice(client, info)
    raise last_error
