"""Shared fixtures for the 2N integration tests."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
import copy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.two_n.api import AuthMethod, ConnectionConfig, Protocol
from custom_components.two_n.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
SERIAL = "54-0000-0000"

ENTRY_DATA: dict[str, Any] = {
    "host": "192.0.2.10",
    "port": None,
    "username": "ha",
    "password": "secret",
    "verify_ssl": False,
    "protocol": "https",
    "authentication": "digest",
}


def load(name: str) -> Any:
    """Return the ``result`` part of a captured response."""
    return json.loads((FIXTURES / f"{name}.json").read_text())["result"]


RESULTS: dict[str, Any] = {
    "get_system_info": load("system_info"),
    "get_system_status": load("system_status"),
    "validate_credentials": None,
    "get_switch_caps": load("switch_caps")["switches"],
    "get_switch_status": load("switch_status")["switches"],
    "get_io_caps": load("io_caps")["ports"],
    "get_io_status": load("io_status")["ports"],
    "get_camera_caps": load("camera_caps"),
    "get_call_status": load("call_status")["sessions"],
    "get_phone_status": load("phone_status")["accounts"],
    "get_log_caps": load("log_caps")["events"],
    "get_snapshot": b"\xff\xd8jpeg\xff\xd9",
    # Commands
    "control_switch": None,
    "set_output": None,
    "restart": None,
    "dial": {"session": 1},
    "answer": None,
    "hangup": None,
    # Event log; log_pull is wired to the client's event queue below.
    "log_subscribe": 7,
    "log_unsubscribe": None,
}


def _copy_of_return_value(method: AsyncMock) -> Any:
    def side_effect(*args: Any, **kwargs: Any) -> Any:
        return copy.deepcopy(method.return_value)

    return side_effect


@dataclass
class FakeClients:
    """Builds mock ``TwoNClient``s whose behaviour tests can steer."""

    # Raised by get_system_info for a protocol (HTTPS missing, bad certificate)
    info_errors: dict[Protocol, Exception] = field(default_factory=dict)
    # Raised by validate_credentials for an auth scheme
    auth_errors: dict[AuthMethod, Exception] = field(default_factory=dict)
    # Side effect for a method, whatever the settings
    side_effects: dict[str, Any] = field(default_factory=dict)
    created: list[MagicMock] = field(default_factory=list)

    def __call__(self, session: Any, config: ConnectionConfig) -> MagicMock:
        client = MagicMock()
        client.config = config
        for name, result in RESULTS.items():
            effect = self.side_effects.get(name)
            if name == "get_system_info" and effect is None:
                effect = self.info_errors.get(config.protocol)
            if name == "validate_credentials" and effect is None:
                effect = self.auth_errors.get(config.auth_method)
            method = AsyncMock(return_value=result)
            # Hand out a copy each time, like a real request would, so that
            # events mutating the state never leak into later tests.
            method.side_effect = effect or _copy_of_return_value(method)
            setattr(client, name, method)
        # Each item put in ``client.events`` is one log_pull answer (a list of
        # events) or an exception to raise; log_pull waits when it is empty.
        client.events = asyncio.Queue()

        async def log_pull(channel: int, wait: int = 0) -> list[dict[str, Any]]:
            item = await client.events.get()
            if isinstance(item, BaseException):
                raise item
            return item

        client.log_pull = AsyncMock(
            side_effect=self.side_effects.get("log_pull", log_pull)
        )
        self.created.append(client)
        return client


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow Home Assistant to load the custom integration in every test."""
    return


@pytest.fixture
def fake_clients() -> Generator[FakeClients]:
    """Replace the 2N client everywhere it is created."""
    fake = FakeClients()
    with patch("custom_components.two_n.connection.TwoNClient", side_effect=fake):
        yield fake


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A config entry for the reference 2N IP Verso."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="2N IP Verso",
        unique_id=SERIAL,
        data=dict(ENTRY_DATA),
    )


async def enable_entities(hass, entry: MockConfigEntry, *keys: tuple[str, str]) -> None:
    """Enable entities disabled by default, given as (platform, key), and reload."""
    from homeassistant.helpers import entity_registry as er  # noqa: PLC0415

    registry = er.async_get(hass)
    for platform, key in keys:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
        assert entity_id, f"no {platform} entity for {key}"
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
