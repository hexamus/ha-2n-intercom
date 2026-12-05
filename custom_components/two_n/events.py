"""Real-time events from the 2N device event log.

The device keeps a log of events (button pressed, card read, input changed,
call state...). The listener opens a subscription channel and long-polls it.
Each event:

* updates the coordinator data at once (inputs, outputs, switches, calls);
* is passed to event entities through the dispatcher;
* is fired on the Home Assistant bus as ``two_n_event``, without PIN codes.

Polling keeps running and corrects anything an event missed.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Final

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .api import (
    TwoNApiError,
    TwoNAuthError,
    TwoNConnectionError,
    TwoNInvalidResponseError,
    TwoNNotSupportedError,
    TwoNPermissionError,
)
from .const import DOMAIN, EVENT_TWO_N, SIGNAL_EVENT
from .coordinator import TwoNConfigEntry, TwoNCoordinator

_LOGGER = logging.getLogger(__name__)

# A channel the device has not been pulled from for this long is closed.
SUBSCRIPTION_DURATION: Final = 90
PULL_WAIT: Final = 30
BACKOFF_MIN: Final = 2.0
BACKOFF_MAX: Final = 300.0
UNSUBSCRIBE_TIMEOUT: Final = 5

# Event parameters never published (PIN codes typed on the keypad).
SECRET_PARAMS: Final = frozenset({"code"})
# Keypad events: digits are masked, call buttons ("%1"...) are kept.
KEY_EVENTS: Final = frozenset({"KeyPressed", "KeyReleased"})
# Events never published: DTMF digits sent during a call may be a door code.
SECRET_EVENTS: Final = frozenset({"DtmfEntered"})
MASKED_KEY: Final = "#"

CALL_ENDED_STATES: Final = frozenset({"terminated", "disconnected", "idle"})


class TwoNEventListener:
    """Long-polls the device event log for one config entry."""

    def __init__(
        self, hass: HomeAssistant, entry: TwoNConfigEntry, coordinator: TwoNCoordinator
    ) -> None:
        """Prepare the listener; ``async_start`` launches it."""
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.signal = SIGNAL_EVENT.format(entry.entry_id)
        self._task: asyncio.Task[None] | None = None
        self._channel: int | None = None
        self._unavailable_logged = False
        self._device_id: str | None = None

    @callback
    def async_start(self) -> None:
        """Start listening in the background."""
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, self.coordinator.capabilities.serial), self.entry.entry_id
        )
        self._device_id = device.id if device else None
        self._task = self.entry.async_create_background_task(
            self.hass, self._async_run(), f"{DOMAIN} event listener {self.entry.title}"
        )

    async def async_stop(self) -> None:
        """Stop listening and close the channel on the device."""
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._channel is not None:
            channel, self._channel = self._channel, None
            try:
                async with asyncio.timeout(UNSUBSCRIBE_TIMEOUT):
                    await self.coordinator.client.log_unsubscribe(channel)
            except (
                TimeoutError,
                TwoNApiError,
                TwoNConnectionError,
                TwoNInvalidResponseError,
            ) as err:
                _LOGGER.debug("Could not close event channel %s: %s", channel, err)

    async def _async_run(self) -> None:
        client = self.coordinator.client
        backoff = BACKOFF_MIN
        while True:
            try:
                self._channel = await client.log_subscribe(
                    duration=SUBSCRIPTION_DURATION
                )
                self._set_available()
                backoff = BACKOFF_MIN
                while True:
                    for event in await client.log_pull(self._channel, wait=PULL_WAIT):
                        self._handle(event)
            except TwoNAuthError:
                _LOGGER.debug("Event log rejected the credentials")
                self.entry.async_start_reauth(self.hass)
                return
            except (TwoNPermissionError, TwoNNotSupportedError) as err:
                _LOGGER.warning(
                    "Real-time events are unavailable for %s (%s); "
                    "grant the account the event log right or turn the option off",
                    self.entry.title,
                    err,
                )
                return
            except (TwoNConnectionError, TwoNInvalidResponseError) as err:
                self._set_unavailable(err)
            except TwoNApiError as err:
                # The channel expired or was dropped (device restart...).
                _LOGGER.debug("Event channel lost: %s", err)
            self._channel = None
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    def _set_available(self) -> None:
        if self._unavailable_logged:
            _LOGGER.info("Real-time events from %s are back", self.entry.title)
            self._unavailable_logged = False
            # Events may have been missed while away: resynchronise.
            self.entry.async_create_task(
                self.hass, self.coordinator.async_request_refresh()
            )

    def _set_unavailable(self, err: Exception) -> None:
        if not self._unavailable_logged:
            _LOGGER.warning(
                "Lost real-time events from %s, retrying: %s", self.entry.title, err
            )
            self._unavailable_logged = True

    @callback
    def _handle(self, event: dict[str, Any]) -> None:
        name = event.get("event")
        if not isinstance(name, str):
            return
        params = event.get("params")
        if not isinstance(params, dict):
            params = {}
        try:
            self._apply(name, params)
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.debug("Ignoring malformed %s event %s: %s", name, params, err)
        if name in SECRET_EVENTS:
            return
        public = _public_params(name, params)
        async_dispatcher_send(self.hass, self.signal, name, public)
        self.hass.bus.async_fire(
            EVENT_TWO_N,
            {
                "device_id": self._device_id,
                "event": name,
                "params": public,
                "utc_time": event.get("utcTime"),
            },
        )

    @callback
    def _apply(self, name: str, params: dict[str, Any]) -> None:
        """Mirror the event in the coordinator data."""
        data = self.coordinator.data
        if data is None:
            return
        changed = False
        if name in ("InputChanged", "OutputChanged"):
            port = data.ports.get(str(params["port"]))
            if port is not None:
                port["state"] = 1 if params["state"] else 0
                changed = True
        elif name == "SwitchStateChanged":
            switch = data.switches.get(int(params["switch"]))
            if switch is not None:
                switch["active"] = bool(params["state"])
                changed = True
        elif name == "CallStateChanged" and "session" in params:
            session = params["session"]
            calls = [c for c in data.calls if c.get("session") != session]
            if params.get("state") not in CALL_ENDED_STATES:
                calls.append(
                    {
                        "session": session,
                        "direction": params.get("direction"),
                        "state": params.get("state"),
                    }
                )
            data.calls = calls
            changed = True
        elif name == "RegistrationStateChanged":
            self.entry.async_create_task(
                self.hass, self.coordinator.async_request_refresh()
            )
        if changed:
            self.coordinator.async_update_listeners()


def _public_params(name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Drop what could reveal a PIN code before anything leaves the listener."""
    public = {k: v for k, v in params.items() if k not in SECRET_PARAMS}
    if name in KEY_EVENTS and not str(public.get("key", "")).startswith("%"):
        public["key"] = MASKED_KEY
    return public
