"""The bounded webhook sender and the webhook queue's timing (#7544, #7537; JOB-1.8 #7906).

What is proved here:

* only the first ``max_bytes`` of an answer are read, however long it is;
* reading stops at the total deadline even while bytes keep arriving — against a fake clock and
  against a real local server that answers ``200`` and then drips one byte at a time forever;
* the status and headers of an answer cut short are kept, so the attempt is recorded as usual;
* the three senders (push, export, contract webhooks) return within the deadline from such a
  receiver;
* the lease can never be shorter than what a tick may hold a delivery for.
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Any, Dict, Iterator, List
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app import webhook_http
from app.config import settings
from app.webhook_http import (
    MAX_RESPONSE_BYTES,
    delivery_deadline_seconds,
    delivery_join_timeout_seconds,
    delivery_lease_seconds,
    delivery_timeout,
    send_bounded,
)


def _client(handler: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class _TickingClock:
    """A monotonic clock that moves ``step`` seconds every time it is read."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


# --- The body cap --------------------------------------------------------------------------------


def test_only_the_first_max_bytes_of_a_long_answer_are_kept() -> None:
    with _client(lambda request: httpx.Response(200, content=b"a" * 1_000_000)) as client:
        answer = send_bounded(client, "POST", "https://hooks.example/in", content=b"{}", headers={})
    assert answer.status_code == 200
    assert len(answer.content) == MAX_RESPONSE_BYTES and answer.truncated


def test_a_short_answer_is_kept_whole_with_its_status_and_headers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.content == b'{"k":"v"}' and request.headers["X-Apiome-Event"] == "e"
        return httpx.Response(429, text="slow down", headers={"Retry-After": "120"})

    with _client(handler) as client:
        answer = send_bounded(
            client, "POST", "https://hooks.example/in", content=b'{"k":"v"}', headers={"X-Apiome-Event": "e"}
        )
    assert (answer.status_code, answer.text, answer.truncated) == (429, "slow down", False)
    assert answer.headers["Retry-After"] == "120" and answer.reason_phrase == "Too Many Requests"


def test_a_character_cut_at_the_limit_does_not_break_the_text() -> None:
    body = "é" * 10  # two bytes each
    with _client(lambda request: httpx.Response(200, content=body.encode("utf-8"))) as client:
        answer = send_bounded(client, "POST", "https://x.example/", content=b"", headers={}, max_bytes=5)
    assert answer.content == body.encode("utf-8")[:5]
    assert answer.text == "éé�"


def test_a_negative_limit_keeps_nothing() -> None:
    with _client(lambda request: httpx.Response(200, content=b"abc")) as client:
        answer = send_bounded(client, "POST", "https://x.example/", content=b"", headers={}, max_bytes=-1)
    assert (answer.content, answer.truncated) == (b"", True)


def test_an_unknown_charset_falls_back_to_utf8() -> None:
    headers = {"Content-Type": "text/plain; charset=no-such-charset"}
    with _client(lambda request: httpx.Response(200, content=b"ok", headers=headers)) as client:
        answer = send_bounded(client, "POST", "https://x.example/", content=b"", headers={})
    assert answer.text == "ok"


# --- The total deadline --------------------------------------------------------------------------


def test_reading_stops_at_the_deadline_while_bytes_keep_coming() -> None:
    produced: List[int] = []

    def endless() -> Iterator[bytes]:
        while True:
            produced.append(1)
            yield b"."

    with _client(lambda request: httpx.Response(200, content=endless())) as client:
        answer = send_bounded(
            client, "POST", "https://x.example/", content=b"", headers={}, deadline_seconds=5, clock=_TickingClock(1.0)
        )
    assert answer.status_code == 200 and answer.truncated
    # The clock moves one second a read: the deadline passes after a handful of bytes.
    assert 1 <= len(answer.content) <= 5 and len(produced) <= 6


def test_a_network_failure_is_raised_for_the_sender_to_record() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with _client(handler) as client, pytest.raises(httpx.ConnectError):
        send_bounded(client, "POST", "https://x.example/", content=b"", headers={})


class _DripServer:
    """A local receiver that answers ``200`` at once and then sends one byte every ``interval`` s, forever."""

    def __init__(self, interval: float = 0.05, silent: bool = False) -> None:
        self.interval = interval
        #: Send the ``200`` headers and then nothing at all, until closed.
        self.silent = silent
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.sock.getsockname()[1]}/hook"

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self._drip, args=(conn,), daemon=True).start()

    def _drip(self, conn: socket.socket) -> None:
        try:
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n")
            while not self.stop.is_set():
                if not self.silent:
                    conn.sendall(b"1\r\nx\r\n")
                time.sleep(self.interval)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self.stop.set()
        self.sock.close()


@pytest.fixture
def drip() -> Iterator[_DripServer]:
    server = _DripServer()
    try:
        yield server
    finally:
        server.close()


def test_a_real_receiver_that_drips_forever_is_cut_off_at_the_deadline(drip: _DripServer) -> None:
    started = time.monotonic()
    with httpx.Client(timeout=delivery_timeout(1.0)) as client:
        answer = send_bounded(client, "POST", drip.url, content=b"{}", headers={}, deadline_seconds=1.0)
    elapsed = time.monotonic() - started
    assert answer.status_code == 200 and answer.truncated
    assert answer.content and set(answer.content) == {ord("x")}
    assert elapsed < 3.0, elapsed


@pytest.fixture
def silent() -> Iterator[_DripServer]:
    server = _DripServer(silent=True)
    try:
        yield server
    finally:
        server.close()


def test_a_real_receiver_that_goes_silent_after_its_headers_keeps_its_status(silent: _DripServer) -> None:
    started = time.monotonic()
    with httpx.Client(timeout=delivery_timeout(1.0)) as client:
        answer = send_bounded(client, "POST", silent.url, content=b"{}", headers={}, deadline_seconds=1.0)
    elapsed = time.monotonic() - started
    assert answer.status_code == 200 and answer.truncated and answer.content == b""
    assert elapsed < 3.0, elapsed


def _settings(monkeypatch: pytest.MonkeyPatch, **values: Any) -> None:
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def test_the_push_sender_returns_from_a_dripping_receiver(drip: _DripServer, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.push_webhook_delivery import deliver_one_due_event

    _settings(monkeypatch, webhook_delivery_timeout_seconds=1, ssrf_allow_private=True)  # a local receiver (#7530)
    database = MagicMock()
    row = {
        "event_id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
        "subscription_id": "22222222-2222-2222-2222-222222222222",
        "event_type": "test.event",
        "payload": {"k": "v"},
        "attempt_count": 0,
        "subscription_url": drip.url,
        "subscription_active": True,
        "signing_secret_encrypted": b"x",
    }
    started = time.monotonic()
    with patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"):
        deliver_one_due_event(database, row)
    assert time.monotonic() - started < 3.0
    outcome = database.finalize_push_webhook_delivery_attempt.call_args.kwargs
    assert outcome["new_status"] == "delivered" and outcome["http_status"] == 200


def test_the_push_sender_records_a_silent_200_as_delivered(
    silent: _DripServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.push_webhook_delivery import deliver_one_due_event

    _settings(monkeypatch, webhook_delivery_timeout_seconds=1, ssrf_allow_private=True)  # a local receiver (#7530)
    database = MagicMock()
    row = {
        "event_id": "11111111-1111-1111-1111-111111111111",
        "tenant_id": "550e8400-e29b-41d4-a716-446655440000",
        "subscription_id": "22222222-2222-2222-2222-222222222222",
        "event_type": "test.event",
        "payload": {"k": "v"},
        "attempt_count": 0,
        "subscription_url": silent.url,
        "subscription_active": True,
        "signing_secret_encrypted": b"x",
    }
    started = time.monotonic()
    with patch("app.push_webhook_delivery.decrypt_signing_secret", return_value="secret"):
        deliver_one_due_event(database, row)
    assert time.monotonic() - started < 3.0
    outcome = database.finalize_push_webhook_delivery_attempt.call_args.kwargs
    assert outcome["new_status"] == "delivered" and outcome["http_status"] == 200


def test_the_export_sender_returns_from_a_dripping_receiver(drip: _DripServer, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.export_webhook_delivery_pipeline import send_attempt

    _settings(monkeypatch, webhook_delivery_timeout_seconds=1)
    started = time.monotonic()
    result = send_attempt(
        drip.url, b"{}", "sha256=00", delivery_id="run-1", attempt_number=1,
        client_factory=lambda **kw: httpx.Client(**kw),
    )
    assert time.monotonic() - started < 3.0
    assert result.http_status == 200 and result.delivered
    assert result.response_preview and set(result.response_preview) == {"x"}


def test_the_contract_webhook_sender_returns_from_a_dripping_receiver(
    drip: _DripServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.pact_webhook import RenderedRequest
    from app.pact_webhook_delivery import send_request

    _settings(monkeypatch, webhook_delivery_timeout_seconds=1)
    rendered = RenderedRequest(method="POST", url=drip.url, headers={}, body=b"{}", secrets=[])
    started = time.monotonic()
    with patch("app.pact_webhook_delivery.build_guarded_client", side_effect=lambda **kw: httpx.Client(**kw)):
        result = send_request(rendered, event_type="pact.test")
    assert time.monotonic() - started < 3.0
    assert result.status == 200 and result.success
    assert result.response_body and set(result.response_body) == {"x"}


# --- Settings ------------------------------------------------------------------------------------


def test_the_deadline_and_join_timeout_come_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, webhook_delivery_timeout_seconds=12, webhook_delivery_join_timeout_seconds=40)
    assert delivery_deadline_seconds() == 12.0
    assert delivery_join_timeout_seconds() == 40.0
    timeout = delivery_timeout()
    assert (timeout.read, timeout.write, timeout.pool, timeout.connect) == (12.0, 12.0, 12.0, 10.0)
    assert delivery_timeout(4).connect == 4.0


def test_a_bad_deadline_is_never_below_one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch, webhook_delivery_timeout_seconds=0)
    assert delivery_deadline_seconds() == 1.0
    monkeypatch.setattr(settings, "webhook_delivery_timeout_seconds", "soon", raising=False)
    assert delivery_deadline_seconds() == webhook_http.DEFAULT_DEADLINE_SECONDS


def test_the_join_timeout_never_abandons_an_attempt_that_keeps_to_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _settings(monkeypatch, webhook_delivery_timeout_seconds=30, webhook_delivery_join_timeout_seconds=5)
    assert delivery_join_timeout_seconds() == 30.0


def test_the_lease_is_the_setting_when_it_is_long_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(
        monkeypatch,
        webhook_delivery_lease_seconds=600,
        webhook_delivery_tick_seconds=60,
        webhook_delivery_join_timeout_seconds=60,
        webhook_delivery_timeout_seconds=30,
    )
    assert delivery_lease_seconds() == 600


def test_the_lease_never_takes_back_a_delivery_a_tick_may_still_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(
        monkeypatch,
        webhook_delivery_lease_seconds=10,
        webhook_delivery_tick_seconds=120,
        webhook_delivery_join_timeout_seconds=90,
        webhook_delivery_timeout_seconds=30,
    )
    # A claimed delivery may wait for the whole tick, then run one attempt the join may wait for.
    assert delivery_lease_seconds() == 120 + 90 + 2 * 30


def test_the_settings_have_the_documented_defaults() -> None:
    fields: Dict[str, Any] = type(settings).model_fields
    assert fields["webhook_delivery_timeout_seconds"].default == 30
    assert fields["webhook_delivery_join_timeout_seconds"].default == 60
    assert fields["webhook_delivery_lease_seconds"].default == 600
