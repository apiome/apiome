"""The live-discovery fetches bound what they read (RCH-37, #7560).

A live service is stood in for by an :class:`httpx.MockTransport` whose bodies are generators, so a
test can see how much of an answer was actually pulled from it.
"""

from __future__ import annotations

import gzip
import time
import tracemalloc
import zlib
from typing import Any, Callable, Dict, Iterator, List, Optional

import httpx
import pytest

from app import live_fetch
from app.import_source import ImportSourceError
from app.live_fetch import guarded_get, guarded_post_json

_URL = "https://svc.example.com/doc"
_KIB = 1024
_MIB = 1024 * 1024


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def _get(client: httpx.Client, *, max_bytes: int, headers: Optional[Dict[str, str]] = None) -> str:
    return guarded_get(client, _URL, accept="*/*", headers=headers or {}, what="document", max_bytes=max_bytes)


def _post(client: httpx.Client, *, max_bytes: int) -> str:
    return guarded_post_json(client, _URL, {"id": 1}, headers={}, what="document", max_bytes=max_bytes)


def _counted(produced: List[int], chunk: bytes, count: int, interval: float = 0.0) -> Iterator[bytes]:
    """``count`` copies of ``chunk``, noting each one pulled."""
    for _ in range(count):
        time.sleep(interval)
        produced.append(1)
        yield chunk


@pytest.mark.parametrize("fetch", [_get, _post])
def test_reading_stops_as_soon_as_the_body_passes_the_cap(fetch: Callable[..., str]) -> None:
    produced: List[int] = []
    handler = lambda request: httpx.Response(200, content=_counted(produced, b"a" * _KIB, 10_000))  # noqa: E731

    with _client(handler) as client, pytest.raises(ImportSourceError) as exc:
        fetch(client, max_bytes=10 * _KIB)

    assert exc.value.code == "INPUT_TOO_LARGE"
    assert len(produced) == 11


@pytest.mark.parametrize("size, code", [(100, None), (101, "INPUT_TOO_LARGE")])
def test_the_cap_is_the_largest_body_accepted(size: int, code: Optional[str]) -> None:
    with _client(lambda request: httpx.Response(200, content=b"a" * size)) as client:
        if code is None:
            assert _get(client, max_bytes=100) == "a" * size
        else:
            with pytest.raises(ImportSourceError) as exc:
                _get(client, max_bytes=100)
            assert exc.value.code == code


def _gzip(body: bytes) -> bytes:
    return gzip.compress(body)


def _raw_deflate(body: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    return compressor.compress(body) + compressor.flush()


def _encoded(encoding: str, wire: bytes) -> httpx.Client:
    """A client answering ``wire`` as a streamed body with ``Content-Encoding: encoding``."""
    return _client(
        lambda request: httpx.Response(200, content=iter([wire]), headers={"Content-Encoding": encoding})
    )


@pytest.mark.parametrize(
    "encoding, compress",
    [("gzip", _gzip), ("x-gzip", _gzip), ("deflate", zlib.compress), ("deflate", _raw_deflate)],
)
def test_a_compressed_document_is_decoded(encoding: str, compress: Callable[[bytes], bytes]) -> None:
    body = b"0123456789" * 50_000
    with _encoded(encoding, compress(body)) as client:
        assert _get(client, max_bytes=_MIB) == body.decode()


def test_a_gzip_bomb_is_not_inflated_past_the_cap() -> None:
    wire = gzip.compress(bytes(64 * _MIB))
    with _encoded("gzip", wire) as client:
        tracemalloc.start()
        try:
            with pytest.raises(ImportSourceError) as exc:
                _get(client, max_bytes=_MIB)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

    assert exc.value.code == "INPUT_TOO_LARGE"
    assert peak < 8 * _MIB, peak


@pytest.mark.parametrize("encoding", ["gzip, gzip", "br", "zstd"])
def test_an_encoding_that_cannot_be_bounded_is_refused(encoding: str) -> None:
    with _encoded(encoding, b"irrelevant") as client, pytest.raises(ImportSourceError) as exc:
        _get(client, max_bytes=_MIB)

    assert exc.value.code == "SOURCE_UNREACHABLE"
    assert "Content-Encoding" in str(exc.value)


def test_a_corrupt_compressed_body_is_unreachable() -> None:
    with _encoded("gzip", b"not gzip at all") as client, pytest.raises(ImportSourceError) as exc:
        _get(client, max_bytes=_MIB)

    assert exc.value.code == "SOURCE_UNREACHABLE"


def test_only_encodings_that_can_be_bounded_are_asked_for() -> None:
    seen: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["Accept-Encoding"])
        return httpx.Response(200, text="ok")

    with _client(handler) as client:
        _get(client, max_bytes=10)

    assert seen == ["gzip, deflate"]


def test_a_body_that_keeps_coming_is_cut_at_the_total_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_fetch, "LIVE_FETCH_DEADLINE_SECONDS", 0.2, raising=False)
    produced: List[int] = []
    handler = lambda request: httpx.Response(200, content=_counted(produced, b"a", 200, interval=0.02))  # noqa: E731

    with _client(handler) as client, pytest.raises(ImportSourceError) as exc:
        _get(client, max_bytes=_MIB)

    assert exc.value.code == "SOURCE_UNREACHABLE"
    assert "did not finish" in str(exc.value)
    assert len(produced) < 100


def test_a_redirect_is_followed_without_reading_its_body() -> None:
    produced: List[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/doc":
            return httpx.Response(302, headers={"Location": "/moved"}, content=_counted(produced, b"a", 10_000))
        return httpx.Response(200, text="found")

    with _client(handler) as client:
        assert _get(client, max_bytes=100) == "found"

    assert produced == []


def test_every_redirect_hop_passes_the_request_guard() -> None:
    hops: List[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/doc":
            return httpx.Response(302, headers={"Location": "/moved"})
        return httpx.Response(200, text="found")

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
        event_hooks={"request": [lambda request: hops.append(request.url.path)]},
    )
    with client:
        _get(client, max_bytes=100)

    assert hops == ["/doc", "/moved"]


def test_an_endless_redirect_chain_is_given_up() -> None:
    seen: List[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"Location": "/doc"})

    with _client(handler) as client, pytest.raises(ImportSourceError) as exc:
        _get(client, max_bytes=100)

    assert exc.value.code == "SOURCE_UNREACHABLE"
    assert len(seen) == client.max_redirects + 1


def test_slow_redirects_are_given_up_at_the_total_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_fetch, "LIVE_FETCH_DEADLINE_SECONDS", 0.05)
    seen: List[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        time.sleep(0.1)
        return httpx.Response(302, headers={"Location": "/doc"})

    with _client(handler) as client, pytest.raises(ImportSourceError) as exc:
        _get(client, max_bytes=100)

    assert exc.value.code == "SOURCE_UNREACHABLE"
    assert "did not finish" in str(exc.value)
    assert len(seen) == 1


def test_the_status_decides_before_the_size() -> None:
    with _client(lambda request: httpx.Response(404, content=b"a" * 1000)) as client:
        with pytest.raises(ImportSourceError) as exc:
            _get(client, max_bytes=10)

    assert exc.value.code == "SOURCE_NOT_FOUND"
