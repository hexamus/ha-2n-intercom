"""Client for the 2N HTTP API.

Kept free of Home Assistant imports so it can be tested on its own and, later,
published as a standalone library.

Device behaviour this client relies on (captured on a 2N IP Verso, firmware
2.50.2.76.6, see tests/fixtures/README.md):

* Every JSON answer is ``{"success": bool, "result"|"error": {...}}``.
  Application errors may come back with HTTP 200.
* ``/api/system/info`` is public; credentials are only checked on protected
  endpoints, which answer HTTP 401 with error code 9.
* A 401 carries two ``WWW-Authenticate`` headers, Basic first, then Digest, and
  the Digest realm depends on the rights group of the endpoint. aiohttp's own
  ``DigestAuthMiddleware`` reads only the first header, hence ``DigestAuth``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
import hashlib
from http import HTTPStatus
import os
import re
from typing import Any, Final

import aiohttp
from yarl import URL

REQUEST_TIMEOUT: Final = 10
JSON_CONTENT_TYPE: Final = "application/json"


class Protocol(StrEnum):
    """Transport protocol."""

    HTTP = "http"
    HTTPS = "https"


class AuthMethod(StrEnum):
    """HTTP authentication scheme."""

    BASIC = "basic"
    DIGEST = "digest"


class SwitchAction(StrEnum):
    """Actions accepted by ``/api/switch/ctrl``."""

    ON = "on"
    OFF = "off"
    TRIGGER = "trigger"
    LOCK = "lock"
    UNLOCK = "unlock"


class ApiErrorCode(IntEnum):
    """Error codes documented by the 2N HTTP API."""

    NOT_SUPPORTED = 1
    INVALID_PATH = 2
    INVALID_METHOD = 3
    DISABLED = 4
    INVALID_CONNECTION_TYPE = 7
    INVALID_AUTHENTICATION_METHOD = 8
    AUTHORIZATION_REQUIRED = 9
    INSUFFICIENT_PRIVILEGES = 10
    MISSING_PARAMETER = 11
    INVALID_PARAMETER_VALUE = 12
    PARAMETER_DATA_TOO_BIG = 13
    PROCESSING_ERROR = 14
    NO_DATA_AVAILABLE = 15
    PARAMETER_COLLISION = 17
    REJECTED = 18
    FILE_VERSION_UNSUPPORTED = 19


class TwoNError(Exception):
    """Base class for errors raised by this client."""


class TwoNConnectionError(TwoNError):
    """The device could not be reached or did not answer in time."""


class TwoNSSLError(TwoNConnectionError):
    """HTTPS answered but its certificate was rejected."""


class TwoNInvalidResponseError(TwoNError):
    """The device answered something that is not a 2N API response."""


class TwoNApiError(TwoNError):
    """The device rejected the request."""

    def __init__(self, code: int, description: str | None = None) -> None:
        """Store the 2N error code and its description."""
        super().__init__(f"2N API error {code}: {description or 'no description'}")
        self.code = code
        self.description = description


class TwoNAuthError(TwoNApiError):
    """Credentials are missing, wrong, or use a disabled scheme."""


class TwoNPermissionError(TwoNApiError):
    """The account is valid but lacks the rights for this API service."""


class TwoNNotSupportedError(TwoNApiError):
    """The device does not offer this API function (model or licence)."""


_AUTH_CODES: Final = {
    ApiErrorCode.AUTHORIZATION_REQUIRED,
    ApiErrorCode.INVALID_AUTHENTICATION_METHOD,
    ApiErrorCode.INVALID_CONNECTION_TYPE,
}
_UNSUPPORTED_CODES: Final = {
    ApiErrorCode.NOT_SUPPORTED,
    ApiErrorCode.INVALID_PATH,
    ApiErrorCode.DISABLED,
}


def _raise_api_error(error: Mapping[str, Any]) -> None:
    code = int(error.get("code", 0))
    description = error.get("description")
    if code in _AUTH_CODES:
        raise TwoNAuthError(code, description)
    if code == ApiErrorCode.INSUFFICIENT_PRIVILEGES:
        raise TwoNPermissionError(code, description)
    if code in _UNSUPPORTED_CODES:
        raise TwoNNotSupportedError(code, description)
    raise TwoNApiError(code, description)


# --------------------------------------------------------------------------
# Digest authentication
# --------------------------------------------------------------------------

_CHALLENGE_PARAM = re.compile(r'(\w+)=(?:"([^"]*)"|([^,\s]+))')


def parse_digest_challenge(headers: list[str]) -> dict[str, str] | None:
    """Return the parameters of the first Digest challenge among ``headers``."""
    for header in headers:
        start = header.lower().find("digest ")
        if start == -1:
            continue
        params = {
            key.lower(): quoted if quoted else bare
            for key, quoted, bare in _CHALLENGE_PARAM.findall(header[start + 7 :])
        }
        if "nonce" in params and "realm" in params:
            return params
    return None


def _md5(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


class DigestAuth:
    """aiohttp client middleware for HTTP Digest (RFC 7616, MD5, qop=auth).

    Unlike ``aiohttp.DigestAuthMiddleware`` it looks at every
    ``WWW-Authenticate`` header. The 2N realm changes with the endpoint's rights
    group, so the last challenge is used pre-emptively and the request is
    replayed once whenever the device issues a new one.
    """

    def __init__(self, username: str, password: str) -> None:
        """Store the credentials."""
        self._username = username
        self._password = password
        self._challenge: dict[str, str] | None = None
        self._nonce_count = 0

    def _authorization(self, method: str, url: URL) -> str:
        challenge = self._challenge
        assert challenge is not None
        self._nonce_count += 1
        uri = url.raw_path_qs
        nc = f"{self._nonce_count:08x}"
        cnonce = os.urandom(8).hex()
        ha1 = _md5(f"{self._username}:{challenge['realm']}:{self._password}")
        ha2 = _md5(f"{method}:{uri}")
        qops = [q.strip() for q in challenge.get("qop", "").split(",") if q.strip()]
        fields = {
            "username": self._username,
            "realm": challenge["realm"],
            "nonce": challenge["nonce"],
            "uri": uri,
            "algorithm": "MD5",
        }
        if "auth" in qops:
            fields["response"] = _md5(
                f"{ha1}:{challenge['nonce']}:{nc}:{cnonce}:auth:{ha2}"
            )
            parts = [f'{key}="{value}"' for key, value in fields.items()]
            parts += ["qop=auth", f"nc={nc}", f'cnonce="{cnonce}"']
        else:
            fields["response"] = _md5(f"{ha1}:{challenge['nonce']}:{ha2}")
            parts = [f'{key}="{value}"' for key, value in fields.items()]
        if "opaque" in challenge:
            parts.append(f'opaque="{challenge["opaque"]}"')
        return "Digest " + ", ".join(parts)

    async def __call__(
        self, request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
    ) -> aiohttp.ClientResponse:
        """Send the request, answering a Digest challenge once if needed."""
        if self._challenge is not None:
            request.headers[aiohttp.hdrs.AUTHORIZATION] = self._authorization(
                request.method, request.url
            )
        response = await handler(request)
        if response.status != HTTPStatus.UNAUTHORIZED:
            return response
        challenge = parse_digest_challenge(
            response.headers.getall(aiohttp.hdrs.WWW_AUTHENTICATE, [])
        )
        if challenge is None or challenge == self._challenge:
            return response
        self._challenge = challenge
        self._nonce_count = 0
        response.release()
        request.headers[aiohttp.hdrs.AUTHORIZATION] = self._authorization(
            request.method, request.url
        )
        return await handler(request)


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ConnectionConfig:
    """How to reach and authenticate against a device."""

    host: str
    username: str
    password: str
    protocol: Protocol = Protocol.HTTPS
    port: int | None = None
    verify_ssl: bool = False
    auth_method: AuthMethod = AuthMethod.DIGEST

    @property
    def base_url(self) -> URL:
        """Root URL of the device."""
        return URL.build(scheme=self.protocol, host=self.host, port=self.port)


class TwoNClient:
    """Asynchronous client for one 2N device."""

    def __init__(
        self, session: aiohttp.ClientSession, config: ConnectionConfig
    ) -> None:
        """Bind the client to an aiohttp session (owned by the caller)."""
        self._session = session
        self._config = config
        self._headers: dict[str, str] = (
            {
                aiohttp.hdrs.AUTHORIZATION: aiohttp.encode_basic_auth(
                    config.username, config.password
                )
            }
            if config.auth_method is AuthMethod.BASIC
            else {}
        )
        self._middlewares: tuple[DigestAuth, ...] = (
            (DigestAuth(config.username, config.password),)
            if config.auth_method is AuthMethod.DIGEST
            else ()
        )

    @property
    def config(self) -> ConnectionConfig:
        """Connection settings."""
        return self._config

    async def _request(
        self,
        method: str,
        endpoint: str,
        params: Mapping[str, str | int] | None = None,
        *,
        request_timeout: float = REQUEST_TIMEOUT,
        expect_json: bool = True,
    ) -> Any:
        url = self._config.base_url.with_path(f"/api/{endpoint}")
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                headers=self._headers,
                middlewares=self._middlewares,
                ssl=self._config.verify_ssl,
                timeout=aiohttp.ClientTimeout(total=request_timeout),
            ) as response:
                if response.content_type == JSON_CONTENT_TYPE:
                    payload = await response.json()
                elif not expect_json and response.status == HTTPStatus.OK:
                    return await response.read()
                elif response.status == HTTPStatus.UNAUTHORIZED:
                    raise TwoNAuthError(ApiErrorCode.AUTHORIZATION_REQUIRED)
                else:
                    raise TwoNInvalidResponseError(
                        f"HTTP {response.status}, content type "
                        f"{response.content_type!r} from {endpoint}"
                    )
        except TimeoutError as err:
            raise TwoNConnectionError(f"Timeout while calling {endpoint}") from err
        except aiohttp.ClientSSLError as err:
            raise TwoNSSLError(str(err) or type(err).__name__) from err
        except aiohttp.ClientConnectionError as err:
            raise TwoNConnectionError(str(err) or type(err).__name__) from err
        except aiohttp.ClientError as err:
            raise TwoNInvalidResponseError(str(err)) from err
        except ValueError as err:
            raise TwoNInvalidResponseError(f"Invalid JSON from {endpoint}") from err

        if not isinstance(payload, dict) or "success" not in payload:
            raise TwoNInvalidResponseError(f"Malformed response from {endpoint}")
        if not payload["success"]:
            _raise_api_error(payload.get("error") or {})
        return payload.get("result", {})

    # System -----------------------------------------------------------------

    async def get_system_info(self) -> dict[str, Any]:
        """Return model, serial number, versions (public endpoint)."""
        result: dict[str, Any] = await self._request("GET", "system/info")
        return result

    async def get_system_status(self) -> dict[str, Any]:
        """Return ``systemTime`` and ``upTime`` (protected endpoint)."""
        result: dict[str, Any] = await self._request("GET", "system/status")
        return result

    async def validate_credentials(self) -> None:
        """Raise ``TwoNAuthError`` unless the credentials are accepted.

        ``system/info`` is public, so a protected endpoint is used.
        """
        await self.get_system_status()

    async def restart(self) -> None:
        """Restart the device."""
        await self._request("POST", "system/restart")

    # Switches and I/O ---------------------------------------------------------

    async def get_switch_caps(self) -> list[dict[str, Any]]:
        """Return the configuration of every switch."""
        result = await self._request("GET", "switch/caps")
        return list(result.get("switches", []))

    async def get_switch_status(self) -> list[dict[str, Any]]:
        """Return the state of every switch."""
        result = await self._request("GET", "switch/status")
        return list(result.get("switches", []))

    async def control_switch(self, switch: int, action: SwitchAction) -> None:
        """Operate a switch (door strike, relay...)."""
        await self._request(
            "GET", "switch/ctrl", {"switch": switch, "action": str(action)}
        )

    async def get_io_caps(self) -> list[dict[str, Any]]:
        """Return the physical inputs and outputs."""
        result = await self._request("GET", "io/caps")
        return list(result.get("ports", []))

    async def get_io_status(self) -> list[dict[str, Any]]:
        """Return the level of every input and output."""
        result = await self._request("GET", "io/status")
        return list(result.get("ports", []))

    async def set_output(self, port: str, on: bool) -> None:
        """Set a logical output."""
        await self._request(
            "GET", "io/ctrl", {"port": port, "action": "on" if on else "off"}
        )

    # Camera -------------------------------------------------------------------

    async def get_camera_caps(self) -> dict[str, Any]:
        """Return JPEG resolutions and video sources."""
        result: dict[str, Any] = await self._request("GET", "camera/caps")
        return result

    async def get_snapshot(self, width: int, height: int) -> bytes:
        """Return a JPEG snapshot; the size must be one of ``jpegResolution``."""
        data: bytes = await self._request(
            "GET",
            "camera/snapshot",
            {"width": width, "height": height},
            expect_json=False,
        )
        return data

    # Calls and phone ------------------------------------------------------------

    async def get_call_status(self) -> list[dict[str, Any]]:
        """Return the active call sessions."""
        result = await self._request("GET", "call/status")
        return list(result.get("sessions", []))

    async def dial(self, number: str) -> dict[str, Any]:
        """Start an outgoing call."""
        result: dict[str, Any] = await self._request(
            "GET", "call/dial", {"number": number}
        )
        return result

    async def answer(self, session: int) -> None:
        """Answer a ringing incoming call."""
        await self._request("GET", "call/answer", {"session": session})

    async def hangup(self, session: int) -> None:
        """End a call session."""
        await self._request("GET", "call/hangup", {"session": session})

    async def get_phone_status(self) -> list[dict[str, Any]]:
        """Return the SIP accounts and their registration state."""
        result = await self._request("GET", "phone/status")
        return list(result.get("accounts", []))

    # Event log ----------------------------------------------------------------

    async def get_log_caps(self) -> list[str]:
        """Return the names of the events the device can report."""
        result = await self._request("GET", "log/caps")
        return list(result.get("events", []))

    async def log_subscribe(
        self, events: list[str] | None = None, duration: int = 90
    ) -> int:
        """Open an event channel; it expires after ``duration`` s without pull."""
        params: dict[str, str | int] = {"include": "new", "duration": duration}
        if events:
            params["filter"] = ",".join(events)
        result = await self._request("GET", "log/subscribe", params)
        return int(result["id"])

    async def log_pull(self, channel: int, wait: int = 0) -> list[dict[str, Any]]:
        """Wait up to ``wait`` s for events on a channel (long polling)."""
        result = await self._request(
            "GET",
            "log/pull",
            {"id": channel, "timeout": wait},
            request_timeout=wait + REQUEST_TIMEOUT,
        )
        return list(result.get("events", []))

    async def log_unsubscribe(self, channel: int) -> None:
        """Close an event channel."""
        await self._request("GET", "log/unsubscribe", {"id": channel})
