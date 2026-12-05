"""Read-only check of the 2N API client against a real device.

Usage:
    python scripts/probe_device.py HOST[:PORT] CREDENTIALS_FILE

CREDENTIALS_FILE holds ``user:password`` on one line. Only GET requests on
read endpoints are sent, over HTTPS only; nothing on the device is changed.
The output shows results and counts, never serial numbers, MAC addresses or
SIP numbers.
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys

import aiohttp

API_FILE = Path(__file__).resolve().parents[1] / "custom_components/two_n/api.py"
spec = importlib.util.spec_from_file_location("two_n_api", API_FILE)
assert spec and spec.loader
api = importlib.util.module_from_spec(spec)
sys.modules["two_n_api"] = api
spec.loader.exec_module(api)


async def probe(
    session: aiohttp.ClientSession,
    host: str,
    user: str,
    password: str,
    protocol: str,
    auth: str,
) -> None:
    host, _, port = host.partition(":")
    config = api.ConnectionConfig(
        host=host,
        port=int(port) if port else None,
        username=user,
        password=password,
        protocol=api.Protocol(protocol),
        auth_method=api.AuthMethod(auth),
    )
    client = api.TwoNClient(session, config)
    wrong = api.TwoNClient(
        session,
        api.ConnectionConfig(
            host=host,
            port=config.port,
            username=user,
            password=password + "-wrong",
            protocol=api.Protocol(protocol),
            auth_method=api.AuthMethod(auth),
        ),
    )
    checks = {
        "system/info (variant)": client.get_system_info,
        "validate_credentials": client.validate_credentials,
        "system/status": client.get_system_status,
        "switch/caps": client.get_switch_caps,
        "switch/status": client.get_switch_status,
        "io/caps": client.get_io_caps,
        "io/status": client.get_io_status,
        "camera/caps": client.get_camera_caps,
        "camera/snapshot 640x480": lambda: client.get_snapshot(640, 480),
        "call/status": client.get_call_status,
        "phone/status": client.get_phone_status,
        "log/caps": client.get_log_caps,
        "wrong password -> TwoNAuthError": wrong.validate_credentials,
        "audio/caps -> TwoNNotSupportedError": lambda: client._request(
            "GET", "audio/caps"
        ),
    }
    print(f"\n== {protocol.upper()} + {auth}")
    for name, call in checks.items():
        try:
            result = await call()
        except api.TwoNError as err:
            print(f"  {name:38} {type(err).__name__} {getattr(err, 'code', '')}")
            continue
        if name.startswith("system/info"):
            shown = result.get("variant")
        elif isinstance(result, bytes):
            is_jpeg = result.startswith(b"\xff\xd8")
            shown = f"{len(result)} bytes, JPEG={is_jpeg}"
        elif isinstance(result, (list, dict)):
            shown = f"OK ({len(result)} items)"
        else:
            shown = "OK"
        print(f"  {name:38} {shown}")


async def main() -> None:
    host, cred_file = sys.argv[1], Path(sys.argv[2]).expanduser()
    user, _, password = cred_file.read_text().strip().partition(":")
    async with aiohttp.ClientSession() as session:
        for protocol in ("https",):
            for auth in ("digest", "basic"):
                await probe(session, host, user, password, protocol, auth)


asyncio.run(main())
