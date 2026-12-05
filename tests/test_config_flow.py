"""Tests for the 2N config flow."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.two_n.api import (
    AuthMethod,
    Protocol,
    TwoNApiError,
    TwoNAuthError,
    TwoNConnectionError,
    TwoNInvalidResponseError,
    TwoNPermissionError,
    TwoNSSLError,
)
from custom_components.two_n.const import DOMAIN

from .conftest import ENTRY_DATA, RESULTS, SERIAL, FakeClients

USER_INPUT = {
    "host": " 192.0.2.10 ",
    "verify_ssl": False,
    "username": "ha",
    "password": "secret",
}


@pytest.fixture(autouse=True)
def no_setup():
    """Do not set the entry up after the flow creates it."""
    with patch("custom_components.two_n.async_setup_entry", return_value=True):
        yield


async def _start(hass: HomeAssistant, user_input=USER_INPUT):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}
    return await hass.config_entries.flow.async_configure(result["flow_id"], user_input)


async def test_user_https_digest(hass: HomeAssistant, fake_clients: FakeClients):
    result = await _start(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "2N IP Verso"
    assert result["result"].unique_id == SERIAL
    assert result["data"] == ENTRY_DATA
    # HTTPS was tried first and was enough.
    assert {c.config.protocol for c in fake_clients.created} == {Protocol.HTTPS}


async def test_user_falls_back_to_http(hass, fake_clients: FakeClients):
    fake_clients.info_errors[Protocol.HTTPS] = TwoNConnectionError("refused")

    result = await _start(hass, {**USER_INPUT, "port": 8080})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["protocol"] == "http"
    assert result["data"]["port"] == 8080
    tried = [c.config.protocol for c in fake_clients.created]
    assert tried[:2] == [Protocol.HTTPS, Protocol.HTTP]


async def test_user_rejected_certificate_does_not_downgrade(
    hass, fake_clients: FakeClients
):
    fake_clients.info_errors[Protocol.HTTPS] = TwoNSSLError("self-signed")

    result = await _start(hass, {**USER_INPUT, "verify_ssl": True})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "ssl_error"}
    assert {c.config.protocol for c in fake_clients.created} == {Protocol.HTTPS}


async def test_user_falls_back_to_basic(hass, fake_clients: FakeClients):
    fake_clients.auth_errors[AuthMethod.DIGEST] = TwoNAuthError(8)

    result = await _start(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["authentication"] == "basic"


@pytest.mark.parametrize(
    ("setup", "error"),
    [
        (
            lambda f: f.info_errors.update(
                {
                    Protocol.HTTPS: TwoNConnectionError(),
                    Protocol.HTTP: TwoNConnectionError(),
                }
            ),
            "cannot_connect",
        ),
        (
            lambda f: f.info_errors.update(
                {
                    Protocol.HTTPS: TwoNInvalidResponseError(),
                    Protocol.HTTP: TwoNInvalidResponseError(),
                }
            ),
            "not_2n_device",
        ),
        (
            lambda f: f.side_effects.update(
                {"get_system_info": [{"variant": "no serial"}] * 2}
            ),
            "not_2n_device",
        ),
        (
            lambda f: f.auth_errors.update(
                {
                    AuthMethod.DIGEST: TwoNAuthError(9),
                    AuthMethod.BASIC: TwoNAuthError(9),
                }
            ),
            "invalid_auth",
        ),
        (
            lambda f: f.side_effects.update(
                {"validate_credentials": TwoNPermissionError(10)}
            ),
            "insufficient_rights",
        ),
        (
            lambda f: f.side_effects.update({"validate_credentials": TwoNApiError(14)}),
            "unknown",
        ),
    ],
)
async def test_user_errors_then_recover(hass, fake_clients: FakeClients, setup, error):
    setup(fake_clients)
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    fake_clients.info_errors.clear()
    fake_clients.auth_errors.clear()
    fake_clients.side_effects.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_already_configured_updates_host(
    hass, fake_clients: FakeClients, config_entry: MockConfigEntry
):
    config_entry.add_to_hass(hass)
    result = await _start(hass, {**USER_INPUT, "host": "192.0.2.20"})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert config_entry.data["host"] == "192.0.2.20"


async def test_reauth(hass, fake_clients: FakeClients, config_entry: MockConfigEntry):
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    fake_clients.auth_errors[AuthMethod.DIGEST] = TwoNAuthError(9)
    fake_clients.auth_errors[AuthMethod.BASIC] = TwoNAuthError(9)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "ha", "password": "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    fake_clients.auth_errors.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "ha2", "password": "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data["username"] == "ha2"
    assert config_entry.data["password"] == "new"


async def test_reauth_wrong_device(
    hass, fake_clients: FakeClients, config_entry: MockConfigEntry
):
    config_entry.add_to_hass(hass)
    fake_clients.side_effects["get_system_info"] = [
        {**RESULTS["get_system_info"], "serialNumber": "54-9999-9999"}
    ]
    result = await config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "ha", "password": "secret"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"


async def test_reconfigure(
    hass, fake_clients: FakeClients, config_entry: MockConfigEntry
):
    config_entry.add_to_hass(hass)
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    fake_clients.info_errors[Protocol.HTTPS] = TwoNConnectionError()
    fake_clients.info_errors[Protocol.HTTP] = TwoNConnectionError()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.0.2.99", "verify_ssl": False}
    )
    assert result["errors"] == {"base": "cannot_connect"}

    fake_clients.info_errors.clear()
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.0.2.30", "port": 8443, "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data["host"] == "192.0.2.30"
    assert config_entry.data["port"] == 8443
    assert config_entry.data["password"] == "secret"


async def test_reconfigure_wrong_device(
    hass, fake_clients: FakeClients, config_entry: MockConfigEntry
):
    config_entry.add_to_hass(hass)
    fake_clients.side_effects["get_system_info"] = [
        {**RESULTS["get_system_info"], "serialNumber": "54-9999-9999"}
    ]
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "192.0.2.40", "verify_ssl": False}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert config_entry.data["host"] == "192.0.2.10"


async def test_options(hass, config_entry: MockConfigEntry):
    config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"scan_interval": 15.0, "enable_events": False, "enable_rtsp": True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == {
        "scan_interval": 15,
        "enable_events": False,
        "enable_rtsp": True,
    }
