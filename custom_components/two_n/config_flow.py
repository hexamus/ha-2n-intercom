"""Config flow for the 2N integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio as vol

from .api import (
    TwoNAuthError,
    TwoNConnectionError,
    TwoNError,
    TwoNInvalidResponseError,
    TwoNPermissionError,
    TwoNSSLError,
)
from .connection import DetectedDevice, async_detect_device
from .const import (
    CONF_ENABLE_EVENTS,
    CONF_ENABLE_RTSP,
    DEFAULT_ENABLE_EVENTS,
    DEFAULT_ENABLE_RTSP,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .coordinator import TwoNConfigEntry

_LOGGER = logging.getLogger(__name__)

PORT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=1, max=65535, mode=NumberSelectorMode.BOX)
)
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): TextSelector(),
        vol.Optional(CONF_PORT): PORT_SELECTOR,
        vol.Required(CONF_VERIFY_SSL, default=False): BooleanSelector(),
    }
)
CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): TextSelector(),
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
USER_SCHEMA = CONNECTION_SCHEMA.extend(CREDENTIALS_SCHEMA.schema)


def _clean(user_input: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(user_input)
    data[CONF_HOST] = str(data[CONF_HOST]).strip()
    data[CONF_PORT] = int(data[CONF_PORT]) if data.get(CONF_PORT) else None
    return data


async def _async_validate(
    flow: ConfigFlow, data: Mapping[str, Any], errors: dict[str, str]
) -> DetectedDevice | None:
    """Reach the device; fill ``errors`` and return ``None`` on failure."""
    try:
        return await async_detect_device(flow.hass, data)
    except TwoNSSLError:
        errors["base"] = "ssl_error"
    except TwoNConnectionError:
        errors["base"] = "cannot_connect"
    except TwoNInvalidResponseError:
        errors["base"] = "not_2n_device"
    except TwoNPermissionError:
        errors["base"] = "insufficient_rights"
    except TwoNAuthError:
        errors["base"] = "invalid_auth"
    except TwoNError:
        _LOGGER.exception("Unexpected answer from the 2N device")
        errors["base"] = "unknown"
    return None


class TwoNConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for 2N devices."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: TwoNConfigEntry) -> TwoNOptionsFlow:
        """Create the options flow."""
        return TwoNOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add a device."""
        errors: dict[str, str] = {}
        if user_input is not None:
            device = await _async_validate(self, _clean(user_input), errors)
            if device:
                await self.async_set_unique_id(device.serial)
                self._abort_if_unique_id_configured(updates=device.entry_data())
                return self.async_create_entry(
                    title=device.title, data=device.entry_data()
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication after the device rejected the credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            device = await _async_validate(self, {**entry.data, **user_input}, errors)
            if device:
                await self.async_set_unique_id(device.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data=device.entry_data()
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,
                user_input or {CONF_USERNAME: entry.data[CONF_USERNAME]},
            ),
            description_placeholders={"title": entry.title},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the address or certificate check of a device."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            device = await _async_validate(
                self, _clean({**entry.data, **user_input}), errors
            )
            if device:
                await self.async_set_unique_id(device.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data=device.entry_data()
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )


class TwoNOptionsFlow(OptionsFlowWithReload):
    """Polling interval and optional features."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            user_input[CONF_SCAN_INTERVAL] = int(user_input[CONF_SCAN_INTERVAL])
            return self.async_create_entry(data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_ENABLE_EVENTS, default=DEFAULT_ENABLE_EVENTS
                ): BooleanSelector(),
                vol.Required(
                    CONF_ENABLE_RTSP, default=DEFAULT_ENABLE_RTSP
                ): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options
            ),
        )
