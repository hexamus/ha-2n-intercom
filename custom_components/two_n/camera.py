"""Camera for 2N devices: JPEG snapshots and optional RTSP stream."""

from __future__ import annotations

from urllib.parse import quote

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import TwoNError
from .const import CONF_ENABLE_RTSP, DEFAULT_ENABLE_RTSP
from .coordinator import TwoNConfigEntry, TwoNCoordinator
from .entity import TwoNEntity

PARALLEL_UPDATES = 0

DEFAULT_SIZE = (640, 480)
RTSP_PORT = 554
RTSP_PATH = "h264_stream"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TwoNConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the camera when the device has one."""
    coordinator = entry.runtime_data
    if coordinator.capabilities.camera:
        async_add_entities(
            [
                TwoNCamera(
                    coordinator,
                    rtsp=entry.options.get(CONF_ENABLE_RTSP, DEFAULT_ENABLE_RTSP),
                )
            ]
        )


def pick_resolution(
    resolutions: list[tuple[int, int]], width: int | None, height: int | None
) -> tuple[int, int]:
    """Pick a size the device supports.

    With a requested size, the smallest supported size that covers it (or the
    largest one); otherwise 640x480 if offered, else the largest.
    """
    by_area = sorted(resolutions, key=lambda size: size[0] * size[1])
    if width or height:
        for size in by_area:
            if size[0] >= (width or 0) and size[1] >= (height or 0):
                return size
        return by_area[-1]
    return DEFAULT_SIZE if DEFAULT_SIZE in resolutions else by_area[-1]


class TwoNCamera(TwoNEntity, Camera):
    """The device's camera."""

    _attr_name = None

    def __init__(self, coordinator: TwoNCoordinator, *, rtsp: bool) -> None:
        """Create the camera."""
        TwoNEntity.__init__(self, coordinator, "camera")
        Camera.__init__(self)
        caps = coordinator.capabilities.camera or {}
        self._resolutions = [
            (int(r["width"]), int(r["height"])) for r in caps["jpegResolution"]
        ]
        self._rtsp = rtsp
        if rtsp:
            self._attr_supported_features = CameraEntityFeature.STREAM

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a JPEG snapshot."""
        size = pick_resolution(self._resolutions, width, height)
        try:
            return await self.coordinator.client.get_snapshot(*size)
        except TwoNError as err:
            self.coordinator.logger.debug("Snapshot failed: %s", err)
            return None

    async def stream_source(self) -> str | None:
        """RTSP URL of the H.264 stream, when enabled in the options."""
        if not self._rtsp:
            return None
        data = self.coordinator.config_entry.data
        user = quote(data[CONF_USERNAME], safe="")
        password = quote(data[CONF_PASSWORD], safe="")
        host = self.coordinator.client.config.host
        return f"rtsp://{user}:{password}@{host}:{RTSP_PORT}/{RTSP_PATH}"
