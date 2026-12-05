"""Constants for the 2N integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "two_n"
MANUFACTURER: Final = "2N"

CONF_ENABLE_EVENTS: Final = "enable_events"
CONF_ENABLE_RTSP: Final = "enable_rtsp"

DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 10
MAX_SCAN_INTERVAL: Final = 300
DEFAULT_ENABLE_EVENTS: Final = True
DEFAULT_ENABLE_RTSP: Final = False

# Fallback polling period when the options are not set yet.
DEFAULT_UPDATE_INTERVAL: Final = timedelta(seconds=DEFAULT_SCAN_INTERVAL)

# Real-time events
EVENT_TWO_N: Final = "two_n_event"
SIGNAL_EVENT: Final = "two_n_event_{}"
