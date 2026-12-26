"""Unit tests for the SSRF guard (#3612).

The guard vets user-supplied URLs before the import-from-URL and public
repository-registration paths fetch them. DNS resolution is the only external
dependency, so it is mocked to return controlled addresses; every other check
runs in-process.
"""

import asyncio
import time
from unittest.mock import patch

import httpcore
import httpx
import pytest

from app import ssrf_guard
from app.ssrf_guard import SSRFError, build_guarded_async_client, build_guarded_client, validate_url


def _resolve_to(*ips):
    """Patch host resolution so ``validate_url`` sees ``ips`` for any host."""
    return patch.object(ssrf_guard, "_resolve_host_ips", lambda host: list(ips))


# ===========================================================================
# Scheme / credential / shape checks (always enforced)
# ===========================================================================


@pytest.mark.parametrize("url", ["ftp://example.com/x", "file:///etc/passwd", "gopher://h/1"])
def test_validate_url_rejects_non_http_schemes(url):
    with pytest.raises(SSRFError, match="scheme"):
        validate_url(url)


def test_validate_url_rejects_credentials_in_url():
    with _resolve_to("93.184.216.34"):
        with pytest.raises(SSRFError, match="credentials"):
            validate_url("https://user:pass@example.com/spec.json")


def test_validate_url_rejects_missing_host():
    with pytest.raises(SSRFError):
        validate_url("http:///nohost")


# ===========================================================================
# IP filtering — internal targets are blocked, public ones allowed
# ===========================================================================


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",        # loopback
        "10.0.0.5",         # RFC1918
        "172.16.4.4",       # RFC1918
        "192.168.1.10",     # RFC1918
        "169.254.169.254",  # link-local / cloud metadata
        "0.0.0.0",          # unspecified
        "100.64.1.1",       # CGNAT / shared
        "::1",              # IPv6 loopback
        "fd00::1",          # IPv6 unique-local
        "::ffff:10.0.0.1",  # IPv4-mapped private
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254 (AGX-2.3 / SIM-3.2 parity)
        "64:ff9b::a00:1",   # NAT64 of 10.0.0.1
        "2002:a00:1::",     # 6to4
    ],
)
def test_validate_url_blocks_internal_addresses(ip):
    with _resolve_to(ip):
        with pytest.raises(SSRFError, match="non-public"):
            validate_url("https://attacker.example/spec.json")


def test_validate_url_allows_a_nat64_public_address():
    with _resolve_to("64:ff9b::808:808"):  # NAT64 of 8.8.8.8
        validate_url("https://example.com/openapi.json")  # no raise


@pytest.mark.parametrize(
    ("address", "blocked"),
    [
        ("169.254.169.254", True),
        ("100.100.100.200", True),  # Alibaba metadata (CGNAT range)
        ("fd00:ec2::254", True),    # AWS IPv6 metadata (unique-local)
        ("fe80::1%eth0", True),     # zone index ignored
        ("64:ff9b::7f00:1", True),  # NAT64 of loopback
        ("not-an-ip", True),        # unparseable fails closed
        ("", True),
        ("93.184.216.34", False),
        ("2606:4700::1111", False),
    ],
)
def test_is_disallowed_address(address, blocked):
    assert ssrf_guard.is_disallowed_address(address) is blocked


def test_validate_url_allows_public_address():
    with _resolve_to("93.184.216.34"):
        validate_url("https://example.com/openapi.json")  # no raise


def test_validate_url_blocks_when_any_resolved_ip_is_internal():
    # DNS that returns one public and one internal address must be rejected
    # (defends against round-robin / rebinding that mixes records).
    with _resolve_to("93.184.216.34", "127.0.0.1"):
        with pytest.raises(SSRFError, match="non-public"):
            validate_url("https://mixed.example/spec.json")


def test_validate_url_blocks_unresolvable_host():
    def _boom(host):
        raise SSRFError(f"could not resolve host '{host}'")

    with patch.object(ssrf_guard, "_resolve_host_ips", _boom):
        with pytest.raises(SSRFError, match="resolve"):
            validate_url("https://does-not-exist.invalid/x")


# ===========================================================================
# Dev opt-out: APIOME_SSRF_ALLOW_PRIVATE skips IP filtering only
# ===========================================================================


def test_allow_private_skips_ip_checks_but_keeps_scheme_check():
    with patch.object(ssrf_guard.settings, "ssrf_allow_private", True):
        # Internal IP now allowed...
        with _resolve_to("127.0.0.1"):
            validate_url("http://localhost/spec.json")
        # ...but scheme is still enforced.
        with pytest.raises(SSRFError, match="scheme"):
            validate_url("file:///etc/passwd")


# ===========================================================================
# Guarded client: the request hook validates every hop (incl. redirects)
# ===========================================================================


def test_guarded_client_blocks_request_to_internal_host():
    # A MockTransport stands in for the network; the guard hook should fire and
    # raise before the transport is ever reached for an internal target.
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    with _resolve_to("169.254.169.254"):
        with build_guarded_client(transport=transport) as client:
            with pytest.raises(SSRFError):
                client.get("http://metadata.internal/latest/meta-data/")


def test_guarded_client_allows_request_to_public_host():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    with _resolve_to("93.184.216.34"):
        with build_guarded_client(transport=transport) as client:
            resp = client.get("https://example.com/spec.json")
    assert resp.status_code == 200
    assert resp.text == "ok"


def test_guarded_client_allows_private_when_flag_set():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    with build_guarded_client(transport=transport, allow_private=True) as client:
        resp = client.get("http://127.0.0.1:8775/mock/pets")
    assert resp.status_code == 200
    assert resp.text == "ok"


def test_guarded_client_private_still_rejects_bad_scheme():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    with build_guarded_client(transport=transport, allow_private=True) as client:
        with pytest.raises(SSRFError, match="scheme"):
            client.get("file:///etc/passwd")


def test_guarded_client_blocks_redirect_to_internal_host():
    # First hop is public and returns a 302 to an internal host; the guard must
    # reject the second hop. Resolution maps the public host to a public IP and
    # the internal host to a loopback IP.
    def _resolve(host):
        return ["127.0.0.1"] if host == "internal.example" else ["93.184.216.34"]

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"Location": "http://internal.example/secrets"})
        return httpx.Response(200, text="should-not-reach")

    transport = httpx.MockTransport(_handler)
    with patch.object(ssrf_guard, "_resolve_host_ips", _resolve):
        with build_guarded_client(transport=transport, follow_redirects=True) as client:
            with pytest.raises(SSRFError, match="non-public"):
                client.get("https://public.example/start")


# ===========================================================================
# Pinned connections: the socket opens to the address that was checked (#7732)
# ===========================================================================

PUBLIC_IP = "93.184.216.34"
OK_RESPONSE = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"


class _Wire:
    """Stands in for the network under a guarded client and records what reaches it.

    ``refuse`` names addresses that do not accept a connection.
    """

    def __init__(self, monkeypatch, refuse=()):
        self.connected = []  # hosts/addresses a socket was asked for
        self.server_names = []  # SNI names
        self.sent = b""
        wire = self

        class _Stream(httpcore.MockStream):
            def write(self, buffer, timeout=None):
                wire.sent += buffer

            def start_tls(self, ssl_context, server_hostname=None, timeout=None):
                wire.server_names.append(server_hostname)
                return self

        class _AsyncStream(httpcore.AsyncMockStream):
            async def write(self, buffer, timeout=None):
                wire.sent += buffer

            async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
                wire.server_names.append(server_hostname)
                return self

        def _open(host):
            wire.connected.append(host)
            if host in refuse:
                raise httpcore.ConnectError("refused by the test")

        def _connect(self, host, port, **kwargs):
            _open(host)
            return _Stream([OK_RESPONSE])

        async def _async_connect(self, host, port, **kwargs):
            _open(host)
            return _AsyncStream([OK_RESPONSE])

        monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", _connect)
        monkeypatch.setattr(httpcore.AnyIOBackend, "connect_tcp", _async_connect)


def _get(kind, url, **kwargs):
    """GET ``url`` through the sync or async guarded client."""
    if kind == "sync":
        with build_guarded_client(**kwargs) as client:
            return client.get(url)

    async def _run():
        async with build_guarded_async_client(**kwargs) as client:
            return await client.get(url)

    return asyncio.run(_run())


@pytest.fixture
def no_proxy_env(monkeypatch):
    """No proxy, whatever the machine running the tests has configured."""
    monkeypatch.setattr("httpx._utils.getproxies", dict)
    monkeypatch.setattr(ssrf_guard.settings, "ssrf_allow_private", False)


both_clients = pytest.mark.parametrize("kind", ["sync", "async"])


@both_clients
def test_the_socket_opens_to_the_checked_address(monkeypatch, no_proxy_env, kind):
    """DNS answers public, then loopback: one lookup, and the loopback answer is never used."""
    wire = _Wire(monkeypatch)
    answers = iter([[PUBLIC_IP], ["127.0.0.1"]])
    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", lambda host: next(answers))
    assert _get(kind, "https://rebind.example/spec.json").status_code == 200
    assert wire.connected == [PUBLIC_IP]


@both_clients
def test_host_header_and_sni_keep_the_name(monkeypatch, no_proxy_env, kind):
    wire = _Wire(monkeypatch)
    with _resolve_to(PUBLIC_IP):
        _get(kind, "https://api.example/spec.json")
    assert wire.server_names == ["api.example"]
    assert b"\r\nhost: api.example\r\n" in wire.sent.lower()


@both_clients
@pytest.mark.parametrize("ips", [["10.0.0.5"], [PUBLIC_IP, "127.0.0.1"]])
def test_a_private_answer_opens_no_socket(monkeypatch, no_proxy_env, kind, ips):
    wire = _Wire(monkeypatch)
    with _resolve_to(*ips), pytest.raises(SSRFError, match="non-public"):
        _get(kind, "https://internal.example/")
    assert wire.connected == []


@both_clients
def test_the_next_checked_address_is_tried(monkeypatch, no_proxy_env, kind):
    wire = _Wire(monkeypatch, refuse=["2606:4700::1111"])
    with _resolve_to("2606:4700::1111", PUBLIC_IP):
        assert _get(kind, "https://dual.example/").status_code == 200
    assert wire.connected == ["2606:4700::1111", PUBLIC_IP]


@both_clients
def test_no_reachable_address_is_a_connect_error(monkeypatch, no_proxy_env, kind):
    _Wire(monkeypatch, refuse=[PUBLIC_IP])
    with _resolve_to(PUBLIC_IP), pytest.raises(httpx.ConnectError):
        _get(kind, "https://down.example/")


@both_clients
@pytest.mark.parametrize(
    ("setting", "allow_private", "allowed"),
    [
        (True, None, True),
        (False, None, False),
        (True, False, False),  # the caller's False wins over APIOME_SSRF_ALLOW_PRIVATE
        (False, True, True),
    ],
)
def test_the_caller_decides_and_the_setting_is_the_default(
    monkeypatch, no_proxy_env, kind, setting, allow_private, allowed
):
    wire = _Wire(monkeypatch)
    monkeypatch.setattr(ssrf_guard.settings, "ssrf_allow_private", setting)
    if allowed:
        assert _get(kind, "http://127.0.0.1/", allow_private=allow_private).status_code == 200
    else:
        with pytest.raises(SSRFError, match="non-public"):
            _get(kind, "http://127.0.0.1/", allow_private=allow_private)
        assert wire.connected == []


@both_clients
def test_behind_a_proxy_the_name_is_still_checked(monkeypatch, no_proxy_env, kind):
    """The proxy resolves the host, so the guard connects to the proxy but checks the name first."""
    wire = _Wire(monkeypatch)
    monkeypatch.setattr("httpx._utils.getproxies", lambda: {"http": "http://10.1.1.1:3128"})
    with _resolve_to("10.0.0.5"), pytest.raises(SSRFError, match="non-public"):
        _get(kind, "http://internal.example/")
    assert wire.connected == []
    with _resolve_to(PUBLIC_IP):
        assert _get(kind, "http://api.example/").status_code == 200
    assert wire.connected == ["10.1.1.1"]


def test_async_lookups_time_out_with_the_connection(monkeypatch, no_proxy_env):
    wire = _Wire(monkeypatch)

    def _slow(host):
        time.sleep(0.3)
        return [PUBLIC_IP]

    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", _slow)
    with pytest.raises(httpx.ConnectTimeout):
        _get("async", "https://slow.example/", timeout=0.05)
    assert wire.connected == []


@both_clients
def test_a_local_socket_transport_is_refused(no_proxy_env, kind):
    transport = httpx.HTTPTransport if kind == "sync" else httpx.AsyncHTTPTransport
    with pytest.raises(SSRFError, match="local socket"):
        _get(kind, "http://example.com/", transport=transport(uds="/tmp/none.sock"))


def test_an_unknown_transport_layout_fails_loudly(monkeypatch):
    """If httpx/httpcore change, building the client fails instead of dropping the guard."""
    transport = httpx.HTTPTransport()
    transport._pool = object()
    with pytest.raises(RuntimeError, match="cannot install the SSRF guard"):
        build_guarded_client(transport=transport)
