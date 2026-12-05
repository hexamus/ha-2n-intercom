"""An aiohttp server that behaves like the 2N IP Verso the fixtures come from."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import secrets

from aiohttp import web

from custom_components.two_n.api import parse_digest_challenge

FIXTURES = Path(__file__).parent / "fixtures"
USERNAME = "ha"
PASSWORD = "s3cret:é"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"

# endpoint -> (fixture, rights-group realm); realm None means public.
ROUTES: dict[str, tuple[str, str | None]] = {
    "system/info": ("system_info", None),
    "system/status": ("system_status", "HTTP API (1/00000001)"),
    "switch/caps": ("switch_caps", "HTTP API (2/00000100)"),
    "switch/status": ("switch_status", "HTTP API (2/00000100)"),
    "io/caps": ("io_caps", "HTTP API (3/00000020)"),
    "io/status": ("io_status", "HTTP API (3/00000020)"),
    "camera/caps": ("camera_caps", "HTTP API (4/00000004)"),
    "call/status": ("call_status", "HTTP API (5/00000002)"),
    "phone/status": ("phone_status", "HTTP API (5/00000002)"),
    "log/caps": ("log_caps", "HTTP API (6/00000010)"),
    "display/caps": ("display_caps", "HTTP API (7/00000008)"),
    "audio/caps": ("error_invalid_path", None),
}


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


class FakeTwoN:
    """Records requests and enforces Basic or Digest like the real device."""

    def __init__(self) -> None:
        self.nonces: set[str] = set()
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.basic_enabled = True
        # endpoint -> result for action endpoints the fixtures do not cover
        self.results: dict[str, dict] = {}
        self.app = web.Application()
        self.app.router.add_route("*", "/api/{endpoint:.+}", self.handle)

    def _unauthorized(self, realm: str) -> web.Response:
        nonce = secrets.token_hex(16)
        self.nonces.add(nonce)
        response = web.json_response(fixture("error_auth_required"), status=401)
        response.headers.add("WWW-Authenticate", f'Basic realm="{realm}"')
        response.headers.add(
            "WWW-Authenticate", f'Digest realm="{realm}", nonce="{nonce}", qop="auth"'
        )
        return response

    def _authorized(self, request: web.Request, realm: str) -> bool:
        header = request.headers.get("Authorization", "")
        if header.startswith("Basic ") and self.basic_enabled:
            user, _, pwd = base64.b64decode(header[6:]).decode().partition(":")
            return (user, pwd) == (USERNAME, PASSWORD)
        if not header.startswith("Digest "):
            return False
        params = parse_digest_challenge([header]) or {}
        if params.get("realm") != realm or params.get("nonce") not in self.nonces:
            return False
        ha1 = _md5(f"{USERNAME}:{realm}:{PASSWORD}")
        ha2 = _md5(f"{request.method}:{params['uri']}")
        expected = _md5(
            f"{ha1}:{params['nonce']}:{params['nc']}:{params['cnonce']}:auth:{ha2}"
        )
        return params.get("response") == expected and params["uri"] == str(
            request.rel_url
        )

    async def handle(self, request: web.Request) -> web.StreamResponse:
        endpoint = request.match_info["endpoint"]
        self.requests.append((request.method, endpoint, dict(request.query)))
        if endpoint == "camera/snapshot":
            realm: str | None = "HTTP API (4/00000004)"
            body: web.StreamResponse = web.Response(
                body=JPEG, content_type="image/jpeg"
            )
        elif endpoint in self.results:
            realm = "HTTP API (5/00000002)"
            body = web.json_response(
                {"success": True, "result": self.results[endpoint]}
            )
        elif endpoint in ROUTES:
            name, realm = ROUTES[endpoint]
            body = web.json_response(fixture(name))
        elif endpoint in ("switch/ctrl", "io/ctrl", "system/restart") or (
            endpoint.startswith(("call/", "log/"))
        ):
            realm = "HTTP API (2/00000100)"
            body = web.json_response({"success": True})
        else:
            realm, body = None, web.json_response(fixture("error_invalid_path"))
        if realm is not None and not self._authorized(request, realm):
            return self._unauthorized(realm)
        return body
