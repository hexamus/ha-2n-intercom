"""Tests for the real-time event listener and the event entities."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.two_n.api import (
    TwoNApiError,
    TwoNAuthError,
    TwoNConnectionError,
    TwoNPermissionError,
)
from custom_components.two_n.const import DOMAIN, EVENT_TWO_N

from .conftest import ENTRY_DATA, SERIAL, FakeClients, enable_entities


@pytest.fixture(autouse=True)
def no_backoff():
    """Retry at once."""
    with patch("custom_components.two_n.events.BACKOFF_MIN", 0):
        yield


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, fake: FakeClients):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return fake.created[-1]


async def _deliver(hass: HomeAssistant, client, *items: Any) -> None:
    for item in items:
        client.events.put_nowait(item)
    for _ in range(10):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


def _event(name: str, /, **params: Any) -> dict[str, Any]:
    return {"id": 1, "utcTime": 1796471300, "event": name, "params": params}


def _entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SERIAL}_{key}"
    )
    assert entity_id
    return entity_id


async def test_doorbell(hass, fake_clients: FakeClients, config_entry) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    client.log_subscribe.assert_awaited_once_with(duration=90)
    doorbell = _entity_id(hass, "event", "doorbell")
    assert hass.states.get(doorbell).state == STATE_UNKNOWN

    # Keypad digits never ring (and never leak a PIN).
    await _deliver(hass, client, [_event("KeyPressed", key="5")])
    assert hass.states.get(doorbell).state == STATE_UNKNOWN

    await _deliver(hass, client, [_event("KeyPressed", key="%1")])
    state = hass.states.get(doorbell)
    assert state.state != STATE_UNKNOWN
    assert state.attributes["event_type"] == "ring"
    assert state.attributes["button"] == "1"
    assert state.attributes["device_class"] == "doorbell"


async def test_access_and_bus(hass, fake_clients: FakeClients, config_entry) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    bus = async_capture_events(hass, EVENT_TWO_N)
    access = _entity_id(hass, "event", "access")

    await _deliver(
        hass,
        client,
        [_event("CodeEntered", session=1, direction="in", code="1234", valid=True)],
    )
    state = hass.states.get(access)
    assert state.attributes["event_type"] == "code_valid"
    assert state.attributes["direction"] == "in"
    assert "1234" not in str(state.attributes)
    assert bus[-1].data["event"] == "CodeEntered"
    assert bus[-1].data["params"] == {"session": 1, "direction": "in", "valid": True}
    assert bus[-1].data["utc_time"] == 1796471300
    device_id = bus[-1].data["device_id"]
    assert device_id is not None

    await _deliver(hass, client, [_event("CardEntered", reader="ext", valid=False)])
    state = hass.states.get(access)
    assert state.attributes["event_type"] == "card_invalid"
    assert state.attributes["reader"] == "ext"

    await _deliver(hass, client, [_event("UserAuthenticated", name="Alice")])
    assert hass.states.get(access).attributes["user"] == "Alice"
    await _deliver(hass, client, [_event("UserRejected")])
    assert hass.states.get(access).attributes["event_type"] == "user_rejected"

    # Keypad digits are masked, call buttons kept, DTMF never published.
    await _deliver(
        hass,
        client,
        [
            _event("KeyPressed", key="7"),
            _event("KeyReleased", key="%2"),
            _event("DtmfEntered", dtmf="1234"),
        ],
    )
    assert [(e.data["event"], e.data["params"]) for e in bus[-2:]] == [
        ("KeyPressed", {"key": "#"}),
        ("KeyReleased", {"key": "%2"}),
    ]

    # Unrelated events only reach the bus.
    await _deliver(hass, client, [_event("DoorOpenTooLong")])
    assert hass.states.get(access).attributes["event_type"] == "user_rejected"
    assert bus[-1].data["event"] == "DoorOpenTooLong"


async def test_events_update_entities(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    await _setup(hass, config_entry, fake_clients)
    await enable_entities(
        hass, config_entry, ("binary_sensor", "io_input1"), ("binary_sensor", "motion")
    )
    client = fake_clients.created[-1]
    input1 = _entity_id(hass, "binary_sensor", "io_input1")
    switch1 = _entity_id(hass, "binary_sensor", "switch_1_active")
    call = _entity_id(hass, "sensor", "call_state")
    motion = _entity_id(hass, "binary_sensor", "motion")
    polls = client.get_system_status.await_count

    await _deliver(
        hass,
        client,
        [
            _event("InputChanged", port="input1", state=True),
            _event("SwitchStateChanged", switch=1, state=True),
            _event("OutputChanged", port="relay1", state=True),
            _event(
                "CallStateChanged", session=3, direction="outgoing", state="ringing"
            ),
            _event("MotionDetected", state="in"),
        ],
    )
    assert hass.states.get(input1).state == STATE_ON
    assert hass.states.get(switch1).state == STATE_ON
    assert config_entry.runtime_data.data.ports["relay1"]["state"] == 1
    assert hass.states.get(call).state == "ringing"
    assert hass.states.get(call).attributes["direction"] == "outgoing"
    assert hass.states.get(motion).state == STATE_ON
    # No poll was needed.
    assert client.get_system_status.await_count == polls

    await _deliver(
        hass,
        client,
        [
            _event("CallStateChanged", session=3, state="connected"),
            _event("InputChanged", port="input1", state=False),
            _event("MotionDetected", state="out"),
        ],
    )
    assert hass.states.get(call).state == "connected"
    assert hass.states.get(input1).state == STATE_OFF
    assert hass.states.get(motion).state == STATE_OFF

    await _deliver(
        hass, client, [_event("CallStateChanged", session=3, state="terminated")]
    )
    assert hass.states.get(call).state == "idle"

    # Unknown ports and switches are ignored.
    await _deliver(
        hass,
        client,
        [
            _event("InputChanged", port="nope", state=True),
            _event("SwitchStateChanged", switch=9, state=True),
        ],
    )


async def test_registration_change_refreshes(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    before = client.get_phone_status.await_count
    await _deliver(hass, client, [_event("RegistrationStateChanged", sipAccount=2)])
    assert client.get_phone_status.await_count > before


async def test_malformed_events(hass, fake_clients: FakeClients, config_entry) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    bus = async_capture_events(hass, EVENT_TWO_N)
    await _deliver(
        hass,
        client,
        [
            {"id": 1},
            {"event": "InputChanged"},
            {"event": "SwitchStateChanged", "params": {"switch": "x"}},
            {"event": "KeyPressed", "params": "bad"},
        ],
    )
    assert [e.data["event"] for e in bus] == [
        "InputChanged",
        "SwitchStateChanged",
        "KeyPressed",
    ]
    # Still listening.
    await _deliver(hass, client, [_event("InputChanged", port="input1", state=True)])
    assert config_entry.runtime_data.data.ports["input1"]["state"] == 1


async def test_reconnects(
    hass, fake_clients: FakeClients, config_entry, caplog: pytest.LogCaptureFixture
) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    caplog.set_level(logging.INFO)

    refreshes = client.get_system_status.await_count
    # The pull fails, then the device stays unreachable for two retries.
    client.log_subscribe.side_effect = [
        TwoNConnectionError("down"),
        TwoNConnectionError("still down"),
        7,
        7,
    ]
    await _deliver(hass, client, TwoNConnectionError("reset"))
    assert caplog.text.count("Lost real-time events") == 1
    assert client.log_subscribe.await_count == 4

    # Back: events may have been missed, so the state is read again.
    assert "are back" in caplog.text
    assert client.get_system_status.await_count > refreshes
    await _deliver(hass, client, [_event("InputChanged", port="input1", state=True)])

    # A lost channel (device restart) is reopened without a warning.
    caplog.clear()
    await _deliver(hass, client, TwoNApiError(12, "invalid parameter value"))
    assert client.log_subscribe.await_count == 5
    assert "Lost" not in caplog.text


async def test_auth_failure_starts_reauth(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    await _deliver(hass, client, TwoNAuthError(9))
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    assert client.log_subscribe.await_count == 1


async def test_missing_right_stops(
    hass, fake_clients: FakeClients, config_entry, caplog
) -> None:
    fake_clients.side_effects["log_subscribe"] = TwoNPermissionError(10)
    client = await _setup(hass, config_entry, fake_clients)
    await _deliver(hass, client)
    assert "Real-time events are unavailable" in caplog.text
    assert client.log_subscribe.await_count == 1


async def test_unload_closes_channel(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    await _deliver(hass, client)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    client.log_unsubscribe.assert_awaited_once_with(7)


async def test_unload_tolerates_unsubscribe_failure(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    fake_clients.side_effects["log_unsubscribe"] = TwoNConnectionError("gone")
    client = await _setup(hass, config_entry, fake_clients)
    await _deliver(hass, client)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    client.log_unsubscribe.assert_awaited_once()


async def test_events_option_off(hass, fake_clients: FakeClients) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data=dict(ENTRY_DATA),
        options={"enable_events": False},
    )
    client = await _setup(hass, entry, fake_clients)
    client.log_subscribe.assert_not_called()
    registry = er.async_get(hass)
    for platform, key in (
        ("event", "doorbell"),
        ("event", "access"),
        ("binary_sensor", "motion"),
    ):
        assert not registry.async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")


async def test_device_without_events(hass, fake_clients: FakeClients, config_entry):
    fake_clients.side_effects["get_log_caps"] = TwoNPermissionError(10)
    client = await _setup(hass, config_entry, fake_clients)
    client.log_subscribe.assert_not_called()
    assert not config_entry.runtime_data.events_enabled


async def test_activity_enables_entities(
    hass, fake_clients: FakeClients, config_entry
) -> None:
    client = await _setup(hass, config_entry, fake_clients)
    registry = er.async_get(hass)
    input1 = _entity_id(hass, "binary_sensor", "io_input1")
    wiegand = _entity_id(hass, "binary_sensor", "io_Wiegand.input1")
    motion = _entity_id(hass, "binary_sensor", "motion")
    for entity_id in (input1, wiegand, motion):
        assert registry.async_get(entity_id).disabled
    # The user's choice is kept.
    registry.async_update_entity(wiegand, disabled_by=er.RegistryEntryDisabler.USER)

    await _deliver(
        hass,
        client,
        [
            _event("MotionDetected", state="out"),
            _event("InputChanged", port="input1", state=False),
        ],
    )
    assert registry.async_get(motion).disabled
    assert registry.async_get(input1).disabled

    await _deliver(
        hass,
        client,
        [
            _event("MotionDetected", state="in"),
            _event("InputChanged", port="input1", state=True),
            _event("InputChanged", port="Wiegand.input1", state=True),
        ],
    )
    assert not registry.async_get(motion).disabled
    assert not registry.async_get(input1).disabled
    assert registry.async_get(wiegand).disabled_by is er.RegistryEntryDisabler.USER
