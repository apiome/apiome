"""Outbound requests of the mock: callbacks and capture fetches (#7732, RMK-8).

Both features reach a URL a tenant chose. These tests drive the real transports (not the recording
doubles the dispatcher tests use) and check that a host is resolved off the event loop, that the
socket opens to the address that was checked, that only the mock's own allow-private setting counts,
and that size and total time are bounded. Nothing leaves the machine: names are answered by a fake
resolver, and the only servers are local.
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpcore
import pytest
from app import ssrf_guard

from apiome_mock import capture as capture_module
from apiome_mock.callback_dispatch import (
    CallbackDispatcher,
    DispatchRequest,
    HttpxCallbackTransport,
    OutboundRequest,
    TransportError,
)
from apiome_mock.callbacks import parse_callbacks
from apiome_mock.capture import CaptureTransportError, HttpxCaptureTransport, UpstreamRequest

PUBLIC_IP = "93.184.216.34"

#: Sends one GET through a feature's real transport: ``(url, allow_private, timeout) -> status``.
Fetch = Callable[..., Awaitable[int]]


async def _callback_fetch(url: str, *, allow_private: bool = False, timeout: float = 5.0) -> int:
    """GET ``url`` through the callback transport and return the status."""
    transport = HttpxCallbackTransport(allow_private_destinations=allow_private)
    try:
        return await transport.send(OutboundRequest("GET", url, (), None, timeout))
    finally:
        await transport.aclose()


async def _capture_fetch(url: str, *, allow_private: bool = False, timeout: float = 5.0) -> int:
    """GET ``url`` through the capture transport and return the status."""
    transport = HttpxCaptureTransport(allow_private_upstreams=allow_private, max_body_bytes=1024)
    try:
        return (await transport.fetch(UpstreamRequest("GET", url, (), None, timeout))).status
    finally:
        await transport.aclose()


both_features = pytest.mark.parametrize("fetch", [_callback_fetch, _capture_fetch], ids=["callback", "capture"])


class HeldLookups:
    """Keeps DNS lookups waiting until the test releases them, so a test needs no clock to see who waits."""

    def __init__(self) -> None:
        self._event = threading.Event()
        #: For each lookup that stopped waiting: whether the test released it, or it gave up.
        self.ended: list[bool] = []

    def wait(self) -> None:
        """Wait for :meth:`release`. Gives up in the end, so a lookup on the event loop fails the test, not hangs it."""
        self.ended.append(self._event.wait(10))

    def release(self) -> None:
        """Let every lookup answer."""
        self._event.set()


def _answer_dns(monkeypatch: pytest.MonkeyPatch, *answers: str | None, held: HeldLookups | None = None) -> list[str]:
    """Make every lookup return the next of ``answers`` (the last one repeats), once ``held`` lets it.

    ``None`` is a lookup that fails.

    Returns:
        The hosts looked up, in order (filled in as the test runs).
    """
    looked_up: list[str] = []

    def _getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> list[Any]:
        name = host.decode() if isinstance(host, bytes) else host
        looked_up.append(name)
        if held is not None:
            held.wait()
        address = answers[min(len(looked_up), len(answers)) - 1]
        if address is None:
            raise socket.gaierror(socket.EAI_AGAIN, "temporary failure in name resolution")
        return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)
    return looked_up


def _refuse_connections(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse every TCP connection and return the hosts connections were asked for."""
    asked: list[str] = []

    async def _connect_tcp(self: Any, host: str, port: int, **kwargs: Any) -> httpcore.AsyncNetworkStream:
        asked.append(host)
        raise httpcore.ConnectError("refused by the test")

    monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", _connect_tcp)
    return asked


async def _with_server(
    answer: Callable[[asyncio.StreamWriter], Awaitable[None]], use: Callable[[int], Awaitable[Any]]
) -> tuple[Any, int]:
    """Run ``use(port)`` beside a local HTTP server that answers with ``answer``.

    Returns:
        ``use``'s result, and how many requests the server received.
    """
    requests = 0

    async def _serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal requests
        try:
            await reader.readuntil(b"\r\n\r\n")
            requests += 1
            await answer(writer)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(_serve, "127.0.0.1", 0)
    try:
        return await use(server.sockets[0].getsockname()[1]), requests
    finally:
        server.close()


async def _ok(writer: asyncio.StreamWriter) -> None:
    """Answer ``200 ok``."""
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")


# --- resolution -------------------------------------------------------------------------------------


@both_features
def test_a_slow_dns_server_does_not_stall_the_event_loop(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    held = HeldLookups()
    looked_up = _answer_dns(monkeypatch, PUBLIC_IP, held=held)
    _refuse_connections(monkeypatch)

    async def _run() -> None:
        """Release the lookup from the event loop, which only a loop that is not waiting for it can do."""
        request = asyncio.ensure_future(fetch("http://slow-dns.example/hook", timeout=30.0))
        while not looked_up and not request.done():
            await asyncio.sleep(0.01)
        held.release()
        with pytest.raises((TransportError, CaptureTransportError)):
            await request

    asyncio.run(_run())
    assert held.ended == [True]


@both_features
def test_the_socket_opens_to_the_address_that_was_checked(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    """A name that answers public and then private is looked up once, and only its checked answer is used."""
    looked_up = _answer_dns(monkeypatch, PUBLIC_IP, "127.0.0.1")
    connected = _refuse_connections(monkeypatch)
    with pytest.raises((TransportError, CaptureTransportError)):
        asyncio.run(fetch("http://rebind.example/hook"))
    assert looked_up == ["rebind.example"]
    assert connected == [PUBLIC_IP]


@both_features
def test_dns_time_counts_against_the_deadline(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    held = HeldLookups()
    _answer_dns(monkeypatch, PUBLIC_IP, held=held)
    connected = _refuse_connections(monkeypatch)
    try:
        with pytest.raises((TransportError, CaptureTransportError)):
            asyncio.run(fetch("http://slow-dns.example/hook", timeout=0.1))
        assert held.ended == []  # the request gave up while the lookup was still waiting
    finally:
        held.release()
    assert connected == []


@both_features
def test_outbound_proxy_variables_are_ignored(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    """A proxy would resolve the host itself, outside the check."""
    monkeypatch.setenv("HTTP_PROXY", "http://10.1.1.1:3128")
    _answer_dns(monkeypatch, PUBLIC_IP)
    connected = _refuse_connections(monkeypatch)
    with pytest.raises((TransportError, CaptureTransportError)):
        asyncio.run(fetch("http://hooks.example/hook"))
    assert connected == [PUBLIC_IP]


# --- the allow-private setting ----------------------------------------------------------------------


@both_features
def test_the_rest_allow_private_setting_does_not_open_the_mock(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    monkeypatch.setattr(ssrf_guard.settings, "ssrf_allow_private", True)

    async def _use(port: int) -> None:
        with pytest.raises((TransportError, CaptureTransportError), match="non-public"):
            await fetch(f"http://127.0.0.1:{port}/internal")

    _, requests = asyncio.run(_with_server(_ok, _use))
    assert requests == 0


@both_features
def test_the_mock_setting_opens_private_addresses(monkeypatch: pytest.MonkeyPatch, fetch: Fetch) -> None:
    monkeypatch.setattr(ssrf_guard.settings, "ssrf_allow_private", False)
    status, requests = asyncio.run(
        _with_server(_ok, lambda port: fetch(f"http://127.0.0.1:{port}/hook", allow_private=True))
    )
    assert (status, requests) == (200, 1)


# --- bounds -----------------------------------------------------------------------------------------


@both_features
def test_an_answer_that_trickles_is_cut_off_at_the_deadline(fetch: Fetch) -> None:
    """Each byte arrives well inside the read timeout, so only a total deadline ends this."""

    async def _trickle(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n")
        for _ in range(30):
            writer.write(b"x")
            await writer.drain()
            await asyncio.sleep(0.1)

    async def _use(port: int) -> float:
        started = time.perf_counter()
        with pytest.raises((TransportError, CaptureTransportError)):
            await fetch(f"http://127.0.0.1:{port}/slow", allow_private=True, timeout=0.4)
        return time.perf_counter() - started

    elapsed, _ = asyncio.run(_with_server(_trickle, _use))
    assert elapsed < 1.5


async def _endless(writer: asyncio.StreamWriter) -> None:
    """Answer 200 with a body that never ends (until the client hangs up)."""
    writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
    while True:
        writer.write(b"x" * 65_536)
        await writer.drain()


def test_a_callback_receiver_with_an_endless_body_is_still_delivered() -> None:
    """Only the status matters to a callback, so reading stops at the cap."""
    status, _ = asyncio.run(
        _with_server(_endless, lambda port: _callback_fetch(f"http://127.0.0.1:{port}/", allow_private=True))
    )
    assert status == 200


def test_capture_refuses_an_answer_over_the_relay_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(capture_module, "MAX_RELAY_BODY_BYTES", 100_000)

    async def _use(port: int) -> None:
        with pytest.raises(CaptureTransportError, match="larger than 100000 bytes"):
            await _capture_fetch(f"http://127.0.0.1:{port}/", allow_private=True)

    asyncio.run(_with_server(_endless, _use))


def test_capture_relays_a_body_too_large_to_store() -> None:
    """Past the storage limit the caller still gets the whole answer; it is only marked truncated."""

    async def _large(writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5000\r\n\r\n" + b"x" * 5000)

    async def _use(port: int) -> Any:
        transport = HttpxCaptureTransport(allow_private_upstreams=True, max_body_bytes=1024)
        try:
            return await transport.fetch(UpstreamRequest("GET", f"http://127.0.0.1:{port}/", (), None, 5.0))
        finally:
            await transport.aclose()

    response, _ = asyncio.run(_with_server(_large, _use))
    assert (len(response.body), response.truncated) == (5000, True)


# --- what the dispatcher makes of a refusal ---------------------------------------------------------


def _dispatch(url: str) -> Any:
    """Deliver one callback to ``url`` through the real transport, with three attempts allowed."""
    definition = parse_callbacks(
        {
            "callbacks": {
                "order-created": {
                    "callbackFormat": "apiome.mock.callback/v1",
                    "destinations": [url],
                    "request": {"body": {"id": "1"}},
                    "retry": {"maxAttempts": 3, "backoffMs": 1, "retryOn": [503]},
                }
            }
        }
    )["order-created"]

    async def _run() -> Any:
        dispatcher = CallbackDispatcher()
        try:
            return await dispatcher.dispatch(definition, DispatchRequest())
        finally:
            await dispatcher.aclose()

    return asyncio.run(_run())


def test_a_name_that_resolves_to_a_private_address_is_rejected_without_an_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    looked_up = _answer_dns(monkeypatch, "10.0.0.5")
    connected = _refuse_connections(monkeypatch)
    record = _dispatch("https://internal.example/hook")
    assert record.outcome == "rejected"
    assert "outbound network policy" in record.detail
    assert record.attempts == ()
    assert record.status is None
    assert looked_up == ["internal.example"]
    assert connected == []


def test_a_name_that_turns_private_between_attempts_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first attempt is recorded, the second is refused, and there is no third."""
    looked_up = _answer_dns(monkeypatch, PUBLIC_IP, "169.254.169.254")
    connected = _refuse_connections(monkeypatch)
    record = _dispatch("https://rebind.example/hook")
    assert record.outcome == "rejected"
    assert len(record.attempts) == 1
    assert len(looked_up) == 2
    assert connected == [PUBLIC_IP]


def test_a_dns_failure_on_a_retry_does_not_end_the_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """A lookup that fails is an attempt without an answer, not a refusal, so the third attempt is made."""
    looked_up = _answer_dns(monkeypatch, PUBLIC_IP, None, PUBLIC_IP)
    connected = _refuse_connections(monkeypatch)
    record = _dispatch("https://flaky-dns.example/hook")
    assert record.outcome == "failed"
    assert [attempt.attempt for attempt in record.attempts] == [1, 2, 3]
    assert record.attempts[1].error == "could not resolve host 'flaky-dns.example'"
    assert len(looked_up) == 3
    assert connected == [PUBLIC_IP, PUBLIC_IP]


def test_a_name_that_never_resolves_fails_after_every_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    looked_up = _answer_dns(monkeypatch, None)
    connected = _refuse_connections(monkeypatch)
    record = _dispatch("https://missing.example/hook")
    assert record.outcome == "failed"
    assert "could not resolve host" in record.detail
    assert len(record.attempts) == len(looked_up) == 3
    assert connected == []
