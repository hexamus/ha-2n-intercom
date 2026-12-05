"""Capture real-time events from a 2N device, read-only.

Usage:
    python scripts/capture_events.py HOST[:PORT] CREDENTIALS_FILE [SECONDS]

Subscribes to the device event log over HTTPS, prints every event for
SECONDS (default 120) while you ring, badge, type a code..., then closes the
channel. Codes, keypad digits, card numbers, SIP peers and user names are
masked (call buttons such as "%1" are kept); the
structure (event names, parameter names and value types) is kept.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import time
from typing import Any

import aiohttp

API_FILE = Path(__file__).resolve().parents[1] / "custom_components/two_n/api.py"
spec = importlib.util.spec_from_file_location("two_n_api", API_FILE)
assert spec and spec.loader
api = importlib.util.module_from_spec(spec)
sys.modules["two_n_api"] = api
spec.loader.exec_module(api)

MASKED = {"code", "uid", "card", "peer", "name", "user", "number", "uuid"}


def mask(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: mask(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [mask(v, key) for v in value]
    if key == "key" and isinstance(value, str) and not value.startswith("%"):
        return "#"  # a keypad digit, possibly part of a PIN
    if key.lower() in MASKED and isinstance(value, str) and value:
        # Keep the shape: "%1" stays a quick-dial key, digits become "#".
        return "".join("#" if c.isalnum() else c for c in value)
    return value


async def main() -> None:
    host, _, port = sys.argv[1].partition(":")
    cred_file = Path(sys.argv[2]).expanduser()
    seconds = int(sys.argv[3]) if len(sys.argv) > 3 else 120
    user, _, password = cred_file.read_text().strip().partition(":")
    async with aiohttp.ClientSession() as session:
        client = api.TwoNClient(
            session,
            api.ConnectionConfig(
                host=host,
                port=int(port) if port else None,
                username=user,
                password=password,
            ),
        )
        channel = await client.log_subscribe(duration=90)
        print(f"Subscribed (channel open). Listening {seconds} s: ring, badge...")
        deadline = time.monotonic() + seconds
        try:
            while (left := int(deadline - time.monotonic())) > 0:
                for event in await client.log_pull(channel, wait=min(left, 30)):
                    print(json.dumps(mask(event), ensure_ascii=False))
        finally:
            await client.log_unsubscribe(channel)
            print("Channel closed.")


asyncio.run(main())
