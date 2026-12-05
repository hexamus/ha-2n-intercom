"""Tests for the entities of the 2N integration."""

from __future__ import annotations

from homeassistant.components.button import DOMAIN as BUTTON, SERVICE_PRESS
from homeassistant.components.camera import async_get_image
from homeassistant.components.switch import DOMAIN as SWITCH
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    EntityCategory,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.two_n.api import SwitchAction, TwoNApiError
from custom_components.two_n.camera import pick_resolution
from custom_components.two_n.const import DOMAIN

from .conftest import ENTRY_DATA, RESULTS, SERIAL, FakeClients, enable_entities


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SERIAL}_{key}"
    )
    assert entity_id, f"no {platform} entity for {key}"
    return entity_id


def _client(fake: FakeClients):
    return fake.created[-1]


async def test_entities_from_reference_device(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
) -> None:
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id.removeprefix(f"{SERIAL}_"): e.domain
        for e in er.async_entries_for_config_entry(registry, config_entry.entry_id)
    }
    assert unique_ids == {
        "switch_1_open": "button",
        "switch_2_open": "button",
        "restart": "button",
        "switch_1_active": "binary_sensor",
        "switch_2_active": "binary_sensor",
        "io_input1": "binary_sensor",
        "io_Wiegand.input1": "binary_sensor",
        "io_Wiegand.tamper": "binary_sensor",
        "io_led_secured": "switch",
        "io_relay1": "switch",
        "io_output1": "switch",
        "io_Wiegand.output1": "switch",
        "boot_time": "sensor",
        "call_state": "sensor",
        "sip_1": "sensor",
        "sip_2": "sensor",
        "camera": "camera",
        # Real-time events (on by default)
        "doorbell": "event",
        "access": "event",
        "motion": "binary_sensor",
    }

    assert hass.states.get(_entity_id(hass, BUTTON, "switch_1_open")).name == (
        "2N IP Verso Open (switch 1)"
    )
    # Outputs, inputs, motion and the disabled SIP account start disabled.
    for key, domain in (
        ("io_relay1", "switch"),
        ("io_input1", "binary_sensor"),
        ("io_Wiegand.tamper", "binary_sensor"),
        ("motion", "binary_sensor"),
        ("sip_1", "sensor"),
    ):
        entry = registry.async_get(_entity_id(hass, domain, key))
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(_entity_id(hass, "sensor", "sip_2")).state == "registered"
    assert hass.states.get(_entity_id(hass, "sensor", "call_state")).state == "idle"
    boot = hass.states.get(_entity_id(hass, "sensor", "boot_time"))
    assert boot.state.startswith("20")
    assert hass.states.get(_entity_id(hass, "camera", "camera")).name == "2N IP Verso"


async def test_open_and_restart_buttons(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
) -> None:
    await _setup(hass, config_entry)
    client = _client(fake_clients)

    await hass.services.async_call(
        BUTTON,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: _entity_id(hass, BUTTON, "switch_2_open")},
        blocking=True,
    )
    client.control_switch.assert_awaited_once_with(2, SwitchAction.TRIGGER)

    await hass.services.async_call(
        BUTTON,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: _entity_id(hass, BUTTON, "restart")},
        blocking=True,
    )
    client.restart.assert_awaited_once()

    client.control_switch.side_effect = TwoNApiError(12, "invalid parameter value")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            BUTTON,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: _entity_id(hass, BUTTON, "switch_1_open")},
            blocking=True,
        )
    assert err.value.translation_key == "command_failed"


async def test_bistable_switch(hass: HomeAssistant, fake_clients: FakeClients):
    caps = [dict(s) for s in RESULTS["get_switch_caps"]]
    caps[1]["mode"] = "bistable"
    fake_clients.side_effects["get_switch_caps"] = [caps]
    entry = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data=dict(ENTRY_DATA))
    await _setup(hass, entry)
    client = _client(fake_clients)

    # Switch 2 becomes a switch entity instead of an "open" button.
    registry = er.async_get(hass)
    assert not registry.async_get_entity_id(BUTTON, DOMAIN, f"{SERIAL}_switch_2_open")
    entity_id = _entity_id(hass, SWITCH, "switch_2")
    assert hass.states.get(entity_id).state == STATE_OFF

    status = [dict(s) for s in RESULTS["get_switch_status"]]
    status[1]["active"] = True
    client.get_switch_status.return_value = status
    await hass.services.async_call(
        SWITCH, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    client.control_switch.assert_awaited_with(2, SwitchAction.ON)
    await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    assert hass.states.get(entity_id).state == STATE_ON

    await hass.services.async_call(
        SWITCH, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    client.control_switch.assert_awaited_with(2, SwitchAction.OFF)


async def test_output_switch(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
):
    await _setup(hass, config_entry)
    entity_id = _entity_id(hass, SWITCH, "io_output1")
    await enable_entities(
        hass, config_entry, (SWITCH, "io_output1"), ("binary_sensor", "io_input1")
    )
    client = _client(fake_clients)

    assert hass.states.get(entity_id).state == STATE_OFF
    await hass.services.async_call(
        SWITCH, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    client.set_output.assert_awaited_with("output1", True)
    await hass.services.async_call(
        SWITCH, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    client.set_output.assert_awaited_with("output1", False)

    # A port missing from the poll makes its entities unavailable.
    client.get_io_status.return_value = [
        p for p in RESULTS["get_io_status"] if p["port"] not in ("output1", "input1")
    ]
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    input_id = _entity_id(hass, "binary_sensor", "io_input1")
    assert hass.states.get(input_id).state == STATE_UNAVAILABLE


async def test_inputs_enabled_on_activity(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
) -> None:
    # Something wired on input1 keeps it active at setup.
    def io_status(active: str, *_: object) -> list[dict]:
        return [
            {**p, "state": int(not p["state"])} if p["port"] == active else dict(p)
            for p in RESULTS["get_io_status"]
        ]

    fake_clients.side_effects["get_io_status"] = lambda: io_status("input1")
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    input1 = _entity_id(hass, "binary_sensor", "io_input1")
    wiegand = _entity_id(hass, "binary_sensor", "io_Wiegand.input1")
    tamper = _entity_id(hass, "binary_sensor", "io_Wiegand.tamper")
    assert not registry.async_get(input1).disabled
    # Tamper contacts are active at rest: that alone enables nothing.
    assert registry.async_get(tamper).disabled
    assert registry.async_get(wiegand).disabled

    # A change seen by polling enables the entity.
    client = _client(fake_clients)
    client.get_io_status.side_effect = lambda: [
        {**p, "state": 0} if p["port"] == "Wiegand.tamper" else p
        for p in io_status("input1")
    ]
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert not registry.async_get(tamper).disabled
    assert registry.async_get(wiegand).disabled

    await enable_entities(hass, config_entry)
    state = hass.states.get(tamper)
    assert state.attributes["device_class"] == "tamper"
    assert registry.async_get(tamper).entity_category is EntityCategory.DIAGNOSTIC
    assert hass.states.get(input1).state == STATE_ON


async def test_call_state(hass: HomeAssistant, fake_clients: FakeClients, config_entry):
    await _setup(hass, config_entry)
    client = _client(fake_clients)
    entity_id = _entity_id(hass, "sensor", "call_state")
    coordinator = config_entry.runtime_data

    client.get_call_status.return_value = [
        {"session": 4, "direction": "outgoing", "state": "connecting"},
        {"session": 5, "direction": "incoming", "state": "ringing"},
    ]
    await coordinator.async_refresh()
    state = hass.states.get(entity_id)
    assert state.state == "ringing"
    assert state.attributes["direction"] == "incoming"
    assert state.attributes["session"] == 5

    client.get_call_status.return_value = [{"session": 6, "state": "terminating"}]
    await coordinator.async_refresh()
    assert hass.states.get(entity_id).state == "other"

    client.get_call_status.return_value = []
    await coordinator.async_refresh()
    state = hass.states.get(entity_id)
    assert state.state == "idle"
    assert "direction" not in state.attributes


async def test_sip_states(hass: HomeAssistant, fake_clients: FakeClients, config_entry):
    await _setup(hass, config_entry)
    client = _client(fake_clients)
    entity_id = _entity_id(hass, "sensor", "sip_2")
    accounts = [dict(a) for a in RESULTS["get_phone_status"]]

    accounts[1]["registered"] = False
    client.get_phone_status.return_value = accounts
    await config_entry.runtime_data.async_refresh()
    assert hass.states.get(entity_id).state == "unregistered"

    accounts[1]["enabled"] = False
    await config_entry.runtime_data.async_refresh()
    assert hass.states.get(entity_id).state == "disabled"

    client.get_phone_status.return_value = accounts[:1]
    await config_entry.runtime_data.async_refresh()
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE


async def test_camera_snapshot(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
) -> None:
    await _setup(hass, config_entry)
    client = _client(fake_clients)
    entity_id = _entity_id(hass, "camera", "camera")

    image = await async_get_image(hass, entity_id)
    assert image.content == RESULTS["get_snapshot"]
    client.get_snapshot.assert_awaited_with(640, 480)

    client.get_snapshot.side_effect = TwoNApiError(14)
    with pytest.raises(HomeAssistantError):
        await async_get_image(hass, entity_id)

    camera = hass.data["entity_components"]["camera"].get_entity(entity_id)
    assert await camera.stream_source() is None


async def test_camera_rtsp(hass: HomeAssistant, fake_clients: FakeClients) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL,
        data={**ENTRY_DATA, "username": "ha user", "password": "p@ss:é"},
        options={"enable_rtsp": True},
    )
    await _setup(hass, entry)
    entity_id = _entity_id(hass, "camera", "camera")
    camera = hass.data["entity_components"]["camera"].get_entity(entity_id)
    assert camera.supported_features & 2
    assert await camera.stream_source() == (
        "rtsp://ha%20user:p%40ss%3A%C3%A9@192.0.2.10:554/h264_stream"
    )


async def test_no_camera_without_resolutions(
    hass: HomeAssistant, fake_clients: FakeClients, config_entry
) -> None:
    fake_clients.side_effects["get_camera_caps"] = [{"jpegResolution": []}]
    await _setup(hass, config_entry)
    assert not er.async_get(hass).async_get_entity_id(
        "camera", DOMAIN, f"{SERIAL}_camera"
    )


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (None, None, (640, 480)),
        (1000, None, (1024, 600)),
        (None, 700, (1280, 720)),
        (300, 200, (320, 240)),
        (4000, 3000, (1280, 960)),
    ],
)
def test_pick_resolution(width, height, expected) -> None:
    sizes = [
        (r["width"], r["height"]) for r in RESULTS["get_camera_caps"]["jpegResolution"]
    ]
    assert pick_resolution(sizes, width, height) == expected


def test_pick_resolution_without_default() -> None:
    assert pick_resolution([(320, 240), (1280, 720)], None, None) == (1280, 720)
