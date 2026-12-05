"""Tests for the 2N HTTP API client, against a fake device."""

import asyncio
from collections.abc import AsyncIterator
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.client_reqrep import ConnectionKey
from aiohttp.test_utils import TestServer
import pytest

from custom_components.two_n.api import (
    AuthMethod,
    ConnectionConfig,
    Protocol,
    SwitchAction,
    TwoNApiError,
    TwoNAuthError,
    TwoNClient,
    TwoNConnectionError,
    TwoNInvalidResponseError,
    TwoNNotSupportedError,
    TwoNPermissionError,
    TwoNSSLError,
    _raise_api_error,
    parse_digest_challenge,
)

from .fake_device import JPEG, PASSWORD, USERNAME, FakeTwoN


@pytest.fixture
async def device(socket_enabled) -> AsyncIterator[tuple[FakeTwoN, TestServer]]:
    fake = FakeTwoN()
    server = TestServer(fake.app, host="127.0.0.1")
    await server.start_server()
    yield fake, server
    await server.close()


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


def make_client(
    session: aiohttp.ClientSession,
    server: TestServer,
    auth: AuthMethod = AuthMethod.DIGEST,
    password: str = PASSWORD,
) -> TwoNClient:
    return TwoNClient(
        session,
        ConnectionConfig(
            host="127.0.0.1",
            port=server.port,
            protocol=Protocol.HTTP,
            username=USERNAME,
            password=password,
            auth_method=auth,
        ),
    )


@pytest.mark.parametrize("auth", list(AuthMethod))
async def test_reads_every_endpoint(device, session, auth) -> None:
    _, server = device
    client = make_client(session, server, auth)

    info = await client.get_system_info()
    assert info["variant"] == "2N IP Verso"
    assert info["swVersion"] == "2.50.2.76.6"
    assert (await client.get_system_status())["upTime"] == 1817676
    switches = await client.get_switch_caps()
    assert [s["switch"] for s in switches if s["enabled"]] == [1, 2]
    assert len(await client.get_switch_status()) == 4
    assert {p["port"] for p in await client.get_io_caps()} >= {"relay1", "input1"}
    assert (await client.get_io_status())[-1] == {"port": "Wiegand.tamper", "state": 1}
    assert len((await client.get_camera_caps())["jpegResolution"]) == 12
    assert await client.get_call_status() == []
    assert [a["account"] for a in await client.get_phone_status()] == [1, 2, 3, 4, 5]
    assert "CallStateChanged" in await client.get_log_caps()
    assert await client.get_snapshot(640, 480) == JPEG


async def test_digest_switches_realm_between_rights_groups(device, session) -> None:
    fake, server = device
    client = make_client(session, server)
    for _ in range(2):
        await client.get_system_status()  # group 1
        await client.get_switch_caps()  # group 2
        await client.get_io_caps()  # group 3
    # One challenge per realm change, then the cached challenge is reused.
    assert len(fake.requests) == 12
    await client.get_system_status()
    assert len(fake.requests) == 14


async def test_digest_reuses_challenge_within_a_realm(device, session) -> None:
    fake, server = device
    client = make_client(session, server)
    await client.get_switch_caps()
    await client.get_switch_status()
    await client.control_switch(1, SwitchAction.TRIGGER)
    assert len(fake.requests) == 4
    assert fake.requests[-1] == (
        "GET",
        "switch/ctrl",
        {"switch": "1", "action": "trigger"},
    )


@pytest.mark.parametrize("auth", list(AuthMethod))
async def test_wrong_password(device, session, auth) -> None:
    _, server = device
    client = make_client(session, server, auth, password="wrong")
    # Public endpoint: the device does not check credentials there.
    await client.get_system_info()
    with pytest.raises(TwoNAuthError) as err:
        await client.validate_credentials()
    assert err.value.code == 9


async def test_basic_disabled_on_device(device, session) -> None:
    fake, server = device
    fake.basic_enabled = False
    with pytest.raises(TwoNAuthError):
        await make_client(session, server, AuthMethod.BASIC).validate_credentials()
    await make_client(session, server, AuthMethod.DIGEST).validate_credentials()


async def test_error_with_http_200(device, session) -> None:
    _, server = device
    client = make_client(session, server)
    with pytest.raises(TwoNNotSupportedError) as err:
        await client._request("GET", "audio/caps")
    assert err.value.code == 2
    assert err.value.description == "invalid request path"


async def test_actions_without_result(device, session) -> None:
    fake, server = device
    client = make_client(session, server)
    await client.set_output("relay1", True)
    await client.restart()
    assert fake.requests[-1][:2] == ("POST", "system/restart")


@pytest.mark.parametrize(
    ("code", "exc"),
    [
        (9, TwoNAuthError),
        (8, TwoNAuthError),
        (10, TwoNPermissionError),
        (1, TwoNNotSupportedError),
        (4, TwoNNotSupportedError),
        (12, TwoNApiError),
    ],
)
async def test_error_mapping(code, exc) -> None:
    with pytest.raises(exc) as err:
        _raise_api_error({"code": code, "description": "x"})
    assert type(err.value) is exc


async def test_unreachable(socket_enabled, session) -> None:
    client = TwoNClient(
        session,
        ConnectionConfig(
            host="127.0.0.1", port=9, protocol=Protocol.HTTP, username="u", password="p"
        ),
    )
    with pytest.raises(TwoNConnectionError):
        await client.get_system_info()


async def test_not_a_2n_device(socket_enabled, session) -> None:
    app = web.Application()

    async def html(_: web.Request) -> web.Response:
        return web.Response(text="<html>")

    async def not_an_object(_: web.Request) -> web.Response:
        return web.json_response([1])

    async def bad_json(_: web.Request) -> web.Response:
        return web.Response(text="{", content_type="application/json")

    async def slow(_: web.Request) -> web.Response:
        await asyncio.sleep(1)
        return web.json_response({})

    app.router.add_get("/api/system/info", html)
    app.router.add_get("/api/system/status", not_an_object)
    app.router.add_get("/api/switch/caps", bad_json)
    app.router.add_get("/api/io/caps", slow)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        client = make_client(session, server)
        with pytest.raises(TwoNInvalidResponseError):
            await client.get_system_info()
        with pytest.raises(TwoNInvalidResponseError):
            await client.get_system_status()
        with pytest.raises(TwoNInvalidResponseError):
            await client.get_switch_caps()
        with (
            patch("custom_components.two_n.api.REQUEST_TIMEOUT", 0.05),
            pytest.raises(TwoNConnectionError),
        ):
            await client._request("GET", "io/caps", request_timeout=0.05)
    finally:
        await server.close()


def test_parse_digest_challenge() -> None:
    headers = [
        'Basic realm="HTTP API (1/00000001)"',
        'Digest realm="HTTP API (1/00000001)", nonce="abc", qop="auth", opaque=xyz',
    ]
    assert parse_digest_challenge(headers) == {
        "realm": "HTTP API (1/00000001)",
        "nonce": "abc",
        "qop": "auth",
        "opaque": "xyz",
    }
    assert parse_digest_challenge(headers[:1]) is None
    assert parse_digest_challenge(['Digest realm="r"']) is None


async def test_calls_and_events(device, session) -> None:
    fake, server = device
    fake.results = {
        "call/dial": {"session": 3},
        "log/subscribe": {"id": 42},
        "log/pull": {"events": [{"id": 1, "event": "KeyPressed"}]},
    }
    client = make_client(session, server)
    assert await client.dial("101") == {"session": 3}
    await client.answer(3)
    await client.hangup(3)
    assert await client.log_subscribe(["KeyPressed", "CallStateChanged"]) == 42
    assert await client.log_pull(42, wait=1) == [{"id": 1, "event": "KeyPressed"}]
    await client.log_unsubscribe(42)

    sent = [(e, q) for _, e, q in fake.requests]
    assert ("call/hangup", {"session": "3"}) in sent
    assert (
        "log/subscribe",
        {"include": "new", "duration": "90", "filter": "KeyPressed,CallStateChanged"},
    ) in sent
    assert ("log/pull", {"id": "42", "timeout": "1"}) in sent


async def test_https_certificate_rejected(socket_enabled, session) -> None:
    """A plain-HTTP server reached over HTTPS fails the TLS handshake."""
    fake = FakeTwoN()
    server = TestServer(fake.app, host="127.0.0.1")
    await server.start_server()
    try:
        client = TwoNClient(
            session,
            ConnectionConfig(
                host="127.0.0.1",
                port=server.port,
                protocol=Protocol.HTTPS,
                username=USERNAME,
                password=PASSWORD,
                verify_ssl=True,
            ),
        )
        with pytest.raises(TwoNConnectionError):
            await client.get_system_info()
    finally:
        await server.close()


async def test_ssl_error_is_distinct(session) -> None:
    client = TwoNClient(
        session,
        ConnectionConfig(host="192.0.2.10", username="u", password="p"),
    )
    cert_error = aiohttp.ClientConnectorCertificateError(
        connection_key=ConnectionKey(
            "192.0.2.10", 443, True, True, None, None, None, None
        ),
        certificate_error=Exception("self-signed"),
    )
    with (
        patch.object(session, "request", side_effect=cert_error),
        pytest.raises(TwoNSSLError),
    ):
        await client.get_system_info()
