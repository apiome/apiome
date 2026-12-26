"""SSRF protection for outbound fetches of user-supplied URLs (#3612).

Import-from-URL (``import_ingestion``) and public repository registration
(``repository_validation``) both fetch URLs that a tenant controls. Without a
guard, a caller could point those at internal-only addresses — the cloud
metadata endpoint (``169.254.169.254``), ``localhost`` services, or RFC1918
hosts — and use the server as a confused deputy (SSRF).

This module centralizes the vetting:

* only ``http`` / ``https`` schemes are accepted;
* a URL may not embed credentials (``user:pass@host``);
* the hostname is resolved and **every** resolved IP must be a public, global
  address — private, loopback, link-local (incl. the metadata IP), multicast,
  reserved, and unspecified ranges are rejected, for both IPv4 and IPv6
  (including IPv4-mapped IPv6).

The guarded clients (:func:`build_guarded_client`, :func:`build_guarded_async_client`)
apply it to every request, including every hop of a redirect chain, in two places:

* an httpx *request* event hook checks the URL's shape;
* the connection itself resolves the host **once**, checks every address, and opens the
  socket to a checked address, never to the name (#7732). A DNS answer that changes
  between the check and the connect (DNS rebinding) therefore cannot steer the socket.
  The ``Host`` header, SNI and certificate check still use the name. The async client
  resolves on a thread, so a slow DNS server does not stall the event loop.

Residual risk: behind an outbound proxy (``HTTPS_PROXY``) the proxy resolves the host, so
its connection cannot be pinned; the hook then checks the name just before the request.

Set ``APIOME_SSRF_ALLOW_PRIVATE=true`` to disable IP filtering for local
development (the scheme/credential checks always apply). It is the default for callers
that say nothing; ``allow_private=True`` or ``False`` from the caller wins over it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable, List, Optional

import httpcore
import httpx

from .config import settings

# Schemes we are willing to fetch. Everything else (file://, gopher://, ftp://,
# data:, etc.) is rejected outright.
_ALLOWED_SCHEMES = ("http", "https")

#: Threads that resolve hosts for async callers. They are the guard's own, so lookups stuck on a
#: tenant's slow DNS server never use up the event loop's shared thread pool.
_DNS_THREADS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="ssrf-dns")


class SSRFError(ValueError):
    """A user-supplied URL was rejected as unsafe to fetch.

    Subclasses ``ValueError`` so existing call sites that already translate
    ``ValueError`` into a user-facing 4xx keep working unchanged.
    """


class HostUnresolvedError(SSRFError):
    """A host did not resolve. No address was refused, and a later lookup may succeed."""


#: The well-known NAT64 prefix (RFC 6052). A NAT64 gateway turns ``64:ff9b::a.b.c.d`` into a
#: connection to ``a.b.c.d``, so such an address is judged by the IPv4 address it embeds.
_NAT64_PREFIX = ipaddress.IPv6Network("64:ff9b::/96")


def _ip_is_disallowed(ip: ipaddress._BaseAddress) -> bool:
    """Return True when ``ip`` is anything other than a public, global address.

    IPv4-mapped IPv6 addresses (``::ffff:10.0.0.1``) and NAT64 addresses
    (``64:ff9b::10.0.0.1``) are unwrapped so an internal IPv4 target cannot be
    smuggled through an IPv6 literal — the same rule as the SIM-3.2 Try It relay
    (``apiome-ui/lib/tryit/relay.ts``). 6to4 (``2002::/16``) is refused outright by
    the flags below.
    """
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    elif isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64_PREFIX:
        ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    # ``is_global`` is False for private, loopback, link-local, shared (CGNAT),
    # and unspecified ranges; the extra flags make the intent explicit and guard
    # against any edge the single property misses.
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_disallowed_address(address: str) -> bool:
    """Whether a textual IP address is off-limits under the SSRF policy.

    The public face of the address rule, for callers that resolve hosts themselves and
    connect to the checked address (AGX-2.3's agent upstream guard in ``apiome-mcp``).
    Unparseable input is disallowed (fail closed). This is the *address* rule only: it
    ignores ``APIOME_SSRF_ALLOW_PRIVATE``, which the caller applies with its own setting.

    Args:
        address: An IPv4 or IPv6 address (an IPv6 zone index ``%eth0`` is ignored).

    Returns:
        ``True`` when a connection to ``address`` must be refused.
    """
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return True
    return _ip_is_disallowed(ip)


def _resolve_host_ips(host: str) -> List[str]:
    """Resolve ``host`` to all of its A/AAAA records.

    A bare IP literal resolves to itself. Raises :class:`HostUnresolvedError` when the
    host cannot be resolved (an unresolvable host is treated as unsafe rather than
    silently allowed).
    """
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:  # UnicodeError: a label too long to encode
        raise HostUnresolvedError(f"could not resolve host '{host}'") from exc
    ips: List[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            ips.append(sockaddr[0])
    if not ips:
        raise HostUnresolvedError(f"could not resolve host '{host}'")
    return ips


def _private_allowed(allow_private: Optional[bool]) -> bool:
    """Whether the address rule is off: the caller's choice, or the deployment setting for ``None``."""
    return bool(settings.ssrf_allow_private) if allow_private is None else allow_private


def _public_addresses(host: str, *, verb: str) -> List[str]:
    """Resolve ``host`` once and return its addresses, refusing it when any is non-public.

    Args:
        host: The already-extracted hostname (or IP literal) to vet.
        verb: The action word used in the rejection message (``"fetch"``/``"connect to"``),
            so the error reads naturally for the call site.

    Returns:
        The distinct checked addresses, in the resolver's order.

    Raises:
        SSRFError: if ``host`` does not resolve, or resolves to any non-public address (or an
            unparseable one).
    """
    addresses = list(dict.fromkeys(_resolve_host_ips(host)))
    for ip in addresses:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            raise SSRFError(f"host '{host}' resolved to an unparseable address")
        if _ip_is_disallowed(addr):
            raise SSRFError(
                f"host '{host}' resolves to non-public address {ip}; refusing to {verb}"
            )
    return addresses


def validate_url_policy(url: str) -> str:
    """Validate a URL's *shape* against the SSRF policy, without resolving its host.

    The half of :func:`validate_url` that needs no DNS: the URL must parse, use an allowed
    scheme, carry no credentials, and name a host. Split out (MFI-29.4) so a caller that
    fetches through :func:`build_guarded_client` — whose request hook runs the *full* check
    on every hop, including redirects — can still reject a structurally-disallowed URL
    (``file:``, ``data:``, ``user:pass@``) up front with a precise reason, and without paying
    for a resolution the client is about to do anyway.

    Args:
        url: The URL to vet.

    Returns:
        The URL's hostname, for a caller that wants to continue with :func:`validate_host`.

    Raises:
        SSRFError: if the URL is malformed, uses a disallowed scheme, embeds credentials,
            or has no host.
    """
    try:
        parsed = httpx.URL(url)
    except Exception as exc:  # malformed URL
        raise SSRFError(f"malformed URL: {url}") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise SSRFError(f"URL scheme '{scheme or '(none)'}' is not allowed; use http or https")

    # Credentials in the authority (user:pass@host) are a common SSRF/redirect
    # smuggling trick and never legitimate for these fetches.
    if parsed.username or parsed.password:
        raise SSRFError("credentials in URL are not allowed")

    host = parsed.host
    if not host:
        raise SSRFError("URL is missing a host")
    return host


def validate_url(url: str) -> None:
    """Validate a single URL against the SSRF policy.

    Always enforces the scheme and credential rules (:func:`validate_url_policy`). When IP
    filtering is enabled (the default), resolves the host and rejects the URL if *any*
    resolved address is non-public.

    Raises:
        SSRFError: if the URL is malformed, uses a disallowed scheme, embeds
            credentials, or resolves to a non-public address.
    """
    host = validate_url_policy(url)
    if not _private_allowed(None):
        _public_addresses(host, verb="fetch")


def validate_host(host: str) -> None:
    """Validate a bare host (no URL scheme) against the SSRF IP policy.

    The companion to :func:`validate_url` for outbound connections that are **not** HTTP
    fetches — notably a gRPC reflection channel (MFI-9.3), whose target is a bare
    ``host[:port]`` rather than a URL, so the scheme/credential checks do not apply. The
    host is always required to be non-empty; when IP filtering is enabled (the default) it
    is resolved and rejected if *any* resolved address is non-public, using the same policy
    as the HTTP path. Unlike :func:`validate_url`, this is a host-only check: split the port
    off (and any ``user:pass@``) before calling.

    Args:
        host: The bare hostname or IP literal to vet (no scheme, no port).

    Raises:
        SSRFError: if ``host`` is empty or resolves to a non-public/unparseable address.
    """
    host = (host or "").strip()
    if not host:
        raise SSRFError("target host is missing")
    if not _private_allowed(None):
        _public_addresses(host, verb="connect to")


class _PinnedBackend(httpcore.NetworkBackend):
    """An httpcore network backend that connects only to addresses the SSRF rule has checked."""

    def __init__(self, inner: httpcore.NetworkBackend, allow_private: Optional[bool]) -> None:
        """Wrap ``inner``, the backend that opens the sockets.

        Args:
            inner: The transport's own backend.
            allow_private: As for :func:`build_guarded_client`.
        """
        self._inner = inner
        self._allow_private = allow_private

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Optional[Iterable[httpcore.SOCKET_OPTION]] = None,
    ) -> httpcore.NetworkStream:
        """Resolve ``host`` once, check every address, and connect to the first that accepts.

        Raises:
            SSRFError: The host does not resolve, or an address is non-public.
            httpcore.ConnectError: No address accepted the connection.
            httpcore.ConnectTimeout: Connecting timed out.
        """
        options = {"local_address": local_address, "socket_options": socket_options}
        if _private_allowed(self._allow_private):
            return self._inner.connect_tcp(host, port, timeout=timeout, **options)
        failure: Optional[Exception] = None
        for address in _public_addresses(host, verb="fetch"):
            try:
                return self._inner.connect_tcp(address, port, timeout=timeout, **options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or httpcore.ConnectError(f"could not connect to host '{host}'")

    def connect_unix_socket(self, path: str, *args: Any, **kwargs: Any) -> httpcore.NetworkStream:
        """Refused: a user-supplied URL never names a local socket."""
        raise SSRFError("connecting to a local socket is not allowed")

    def sleep(self, seconds: float) -> None:
        """Delegate to the inner backend."""
        self._inner.sleep(seconds)


class _AsyncPinnedBackend(httpcore.AsyncNetworkBackend):
    """The async twin of :class:`_PinnedBackend`; hosts are resolved off the event loop."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend, allow_private: Optional[bool]) -> None:
        """Wrap ``inner``; see :class:`_PinnedBackend`."""
        self._inner = inner
        self._allow_private = allow_private

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Optional[Iterable[httpcore.SOCKET_OPTION]] = None,
    ) -> httpcore.AsyncNetworkStream:
        """Resolve ``host`` once, check every address, and connect to the first that accepts.

        ``timeout`` covers the lookup and every connection attempt together; each address gets an
        equal share of what is left, so one that never answers cannot use up the others' time.

        Raises:
            SSRFError: The host does not resolve, or an address is non-public.
            httpcore.ConnectError: No address accepted the connection.
            httpcore.ConnectTimeout: Resolving or connecting timed out.
        """
        options = {"local_address": local_address, "socket_options": socket_options}
        if _private_allowed(self._allow_private):
            return await self._inner.connect_tcp(host, port, timeout=timeout, **options)
        deadline = None if timeout is None else time.monotonic() + timeout
        try:
            addresses = await asyncio.wait_for(_public_addresses_off_loop(host), timeout)
        except asyncio.TimeoutError as exc:
            raise httpcore.ConnectTimeout(f"resolving host '{host}' timed out") from exc
        failure: Optional[Exception] = None
        for index, address in enumerate(addresses):
            share = None
            if deadline is not None:
                share = max(deadline - time.monotonic(), 0.0) / (len(addresses) - index)
            try:
                return await self._inner.connect_tcp(address, port, timeout=share, **options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        raise failure or httpcore.ConnectError(f"could not connect to host '{host}'")

    async def connect_unix_socket(self, path: str, *args: Any, **kwargs: Any) -> httpcore.AsyncNetworkStream:
        """Refused: a user-supplied URL never names a local socket."""
        raise SSRFError("connecting to a local socket is not allowed")

    async def sleep(self, seconds: float) -> None:
        """Delegate to the inner backend."""
        await self._inner.sleep(seconds)


async def _public_addresses_off_loop(host: str) -> List[str]:
    """:func:`_public_addresses` on the guard's own threads, so DNS never blocks the event loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_DNS_THREADS, lambda: _public_addresses(host, verb="fetch"))


def _pin_connections(transport: Any, allow_private: Optional[bool]) -> bool:
    """Make ``transport`` connect only to checked addresses, when it opens its own connections.

    httpx has no public way to give httpcore a network backend, so it is set on the transport's
    pool. If those internals ever change this raises, rather than serving unguarded.

    Args:
        transport: The client's transport.
        allow_private: As for :func:`build_guarded_client`.

    Returns:
        ``True`` when pinned; ``False`` for a proxy (which resolves hosts itself) or a transport
        that is not httpx's own, such as ``httpx.MockTransport``.
    """
    if not isinstance(transport, (httpx.HTTPTransport, httpx.AsyncHTTPTransport)):
        return False
    pool = getattr(transport, "_pool", None)
    proxies = (
        httpcore.HTTPProxy,
        httpcore.SOCKSProxy,
        httpcore.AsyncHTTPProxy,
        httpcore.AsyncSOCKSProxy,
    )
    if isinstance(pool, proxies):
        return False
    inner = getattr(pool, "_network_backend", None)
    if isinstance(inner, httpcore.AsyncNetworkBackend):
        pool._network_backend = _AsyncPinnedBackend(inner, allow_private)
    elif isinstance(inner, httpcore.NetworkBackend):
        pool._network_backend = _PinnedBackend(inner, allow_private)
    else:
        raise RuntimeError("httpx/httpcore internals changed: cannot install the SSRF guard")
    return True


def _is_pinned(client: Any, pinned: bool, url: httpx.URL) -> bool:
    """Whether a request to ``url`` goes through the client's pinned transport (not a proxy)."""
    return pinned and client._transport_for_url(url) is client._transport


def build_guarded_async_client(
    *, allow_private: Optional[bool] = None, **kwargs: Any
) -> httpx.AsyncClient:
    """Build an :class:`httpx.AsyncClient` whose every request is SSRF-validated.

    The async counterpart of :func:`build_guarded_client`, used by outbound work that runs on the
    event loop — notably mock callback/webhook delivery (PMR-2.3, #4746). Any caller-supplied
    ``request`` event hooks are preserved and the guard is appended so it runs last.

    Args:
        allow_private: As for :func:`build_guarded_client`.
        **kwargs: Forwarded to ``httpx.AsyncClient``.
    """
    client = httpx.AsyncClient(**kwargs)
    pinned = _pin_connections(client._transport, allow_private)

    async def _guard(request: httpx.Request) -> None:
        """Check the URL; resolve the host here only when the connection cannot be pinned."""
        validate_url_policy(str(request.url))
        if not _private_allowed(allow_private) and not _is_pinned(client, pinned, request.url):
            await _public_addresses_off_loop(request.url.host)

    hooks = client.event_hooks
    client.event_hooks = {**hooks, "request": [*hooks["request"], _guard]}
    return client


def build_guarded_client(*, allow_private: Optional[bool] = None, **kwargs: Any) -> httpx.Client:
    """Build an :class:`httpx.Client` whose every request is SSRF-validated.

    Drop-in replacement for ``httpx.Client(...)`` at the user-URL fetch sites.
    Any caller-supplied ``request`` event hooks are preserved and the guard is
    appended so it runs last.

    Args:
        allow_private: ``True`` leaves only the scheme and credential rules on each hop (no
            public-IP filter), for approved private-network targets (ECA-1.2 / ECA-2.1).
            ``False`` always filters. ``None``, the default, filters unless
            ``APIOME_SSRF_ALLOW_PRIVATE`` is set.
        **kwargs: Forwarded to ``httpx.Client``.
    """
    client = httpx.Client(**kwargs)
    pinned = _pin_connections(client._transport, allow_private)

    def _guard(request: httpx.Request) -> None:
        """Check the URL; resolve the host here only when the connection cannot be pinned."""
        validate_url_policy(str(request.url))
        if not _private_allowed(allow_private) and not _is_pinned(client, pinned, request.url):
            _public_addresses(request.url.host, verb="fetch")

    hooks = client.event_hooks
    client.event_hooks = {**hooks, "request": [*hooks["request"], _guard]}
    return client
