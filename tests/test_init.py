"""Tests for setting up and unloading the 2N integration."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.two_n.api import (
    Protocol,
    TwoNAuthError,
    TwoNConnectionError,
    TwoNNotSupportedError,
    TwoNPermissionError,
)
from custom_components.two_n.const import DOMAIN

from .conftest import ENTRY_DATA, RESULTS, SERIAL, FakeClients


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, SERIAL), config_entry.entry_id
    )
    assert device is not None
    assert device.manufacturer == "2N"
    assert device.model == "2N IP Verso"
    assert device.name == "2N IP Verso"
    assert device.serial_number == SERIAL
    assert device.sw_version == "2.50.2.76.6"
    assert device.hw_version == "570v8"
    assert device.configuration_url == "https://192.0.2.10"
    assert (dr.CONNECTION_NETWORK_MAC, "7c:1e:b3:00:00:00") in device.connections

    caps = config_entry.runtime_data.capabilities
    assert [s["switch"] for s in caps.switches if s["enabled"]] == [1, 2]
    assert caps.camera is not None
    assert caps.phone and caps.calls
    assert len(caps.events) == 52

    status = config_entry.runtime_data.data
    assert status.switches[1]["active"] is False
    assert status.ports["Wiegand.tamper"]["state"] == 1
    assert status.boot_time is not None
    assert not ir.async_get(hass).issues

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_unreachable(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    fake_clients.side_effects["get_system_info"] = TwoNConnectionError("timeout")
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_starts_reauth(hass, fake_clients: FakeClients, config_entry):
    fake_clients.side_effects["get_system_info"] = TwoNAuthError(9)
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_setup_other_device_at_address(
    hass, fake_clients: FakeClients, config_entry
):
    fake_clients.side_effects["get_system_info"] = [
        {**RESULTS["get_system_info"], "serialNumber": "54-9999-9999"}
    ]
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR


async def test_missing_rights_hide_services(
    hass, fake_clients: FakeClients, config_entry
):
    fake_clients.side_effects.update(
        {
            "get_switch_caps": TwoNPermissionError(10),
            "get_io_caps": TwoNPermissionError(10),
            "get_phone_status": TwoNPermissionError(10),
            "get_call_status": TwoNNotSupportedError(1),
            "get_camera_caps": [{"jpegResolution": []}],
        }
    )
    await _setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    coordinator = config_entry.runtime_data
    caps = coordinator.capabilities
    assert caps.switches is None and caps.ports is None and caps.camera is None
    assert not caps.phone and not caps.calls
    client = fake_clients.created[-1]
    client.get_switch_status.assert_not_called()
    client.get_io_status.assert_not_called()
    assert coordinator.data.switches == {}


async def test_poll_failures(
    hass, fake_clients: FakeClients, config_entry, freezer: FrozenDateTimeFactory
):  # Refreshes are triggered directly; the polling timer is HA's own business.
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    boot = coordinator.data.boot_time
    client = fake_clients.created[-1]

    # Boot time stays put despite clock jitter.
    client.get_system_status.return_value = {"upTime": 1817676 + 34}
    freezer.tick(timedelta(seconds=31))
    await coordinator.async_refresh()
    assert coordinator.data.boot_time == boot

    # A restart moves it.
    client.get_system_status.return_value = {"upTime": 5}
    freezer.tick(timedelta(seconds=31))
    await coordinator.async_refresh()
    assert coordinator.data.boot_time > boot

    client.get_system_status.side_effect = TwoNConnectionError("down")
    freezer.tick(timedelta(seconds=31))
    await coordinator.async_refresh()
    assert not coordinator.last_update_success

    client.get_system_status.side_effect = TwoNAuthError(9)
    freezer.tick(timedelta(seconds=31))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]


async def test_scan_interval_option(hass, fake_clients: FakeClients):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data=dict(ENTRY_DATA),
        options={"scan_interval": 15},
    )
    await _setup(hass, entry)
    assert entry.runtime_data.update_interval == timedelta(seconds=15)


async def test_http_entry_warns(hass, fake_clients: FakeClients):
    fake_clients.info_errors[Protocol.HTTPS] = TwoNConnectionError("refused")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Portail",
        unique_id=SERIAL,
        data={**ENTRY_DATA, "protocol": "http"},
    )
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["protocol"] == "http"
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, f"insecure_http_{entry.entry_id}"
    )
    assert issue is not None
    assert issue.translation_placeholders == {"title": "Portail"}

    await hass.config_entries.async_remove(entry.entry_id)
    assert not ir.async_get(hass).issues


async def test_http_entry_moves_to_https(hass, fake_clients: FakeClients):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data={**ENTRY_DATA, "protocol": "http", "authentication": "basic"},
    )
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.data["protocol"] == "https"
    assert entry.data["authentication"] == "digest"
    assert not ir.async_get(hass).issues


async def test_http_entry_ignores_https_of_other_device(
    hass, fake_clients: FakeClients
):
    https_info = {**RESULTS["get_system_info"], "serialNumber": "54-9999-9999"}
    fake_clients.side_effects["get_system_info"] = [
        https_info,
        RESULTS["get_system_info"],
    ]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data={**ENTRY_DATA, "protocol": "http"},
    )
    await _setup(hass, entry)
    assert entry.data["protocol"] == "http"
