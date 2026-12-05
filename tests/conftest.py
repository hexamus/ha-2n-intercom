"""Shared fixtures for the 2N integration tests."""

from __future__ import annotations

from collections.abc import Generator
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
}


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
            setattr(client, name, AsyncMock(return_value=result, side_effect=effect))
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
