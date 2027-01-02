"""Per-tenant rate limiting middleware (#3612; hardened by RCH-5, #7528).

Public and authenticated endpoints are rate limited so a single tenant (or a
single unauthenticated client) cannot exhaust the service for everyone. The
limiter is an in-process fixed-window counter. The middleware runs before the
authentication dependencies, so it only trusts what it can check without the
database:

* **Authenticated tier** — a session JWT that verifies against the signing
  secret (bucketed by the tenant slug in the path, else by the JWT's user), or
  an API key that the database verified recently (bucketed by the key's hash;
  :meth:`Database.validate_api_key` and the MCP key lookup call
  :func:`note_verified_credential`). A key's first request, before it has been
  verified, is charged as public traffic.
* **Public tier** — everything else: no credential, a made-up key, a junk or
  expired ``Authorization``. It is bucketed by **client address** (plus the
  tenant slug in the path), so it never spends a tenant's shared bucket and a
  fresh made-up key per request does not buy a fresh bucket.
* **Client address** — the direct peer, or, when the peer is one of
  ``APIOME_TRUSTED_PROXIES``, the right-most untrusted ``X-Forwarded-For`` hop.
* **Bounds** — the window table is pruned at most once a second and capped at
  :data:`_MAX_WINDOWS` (oldest evicted), so a flood of distinct keys costs
  constant work per request and bounded memory.
* **Response** — over-limit requests get ``429`` with ``Retry-After``; every
  response carries ``X-RateLimit-{Limit,Remaining,Reset}``.

Limits and the on/off switch are configuration-driven (see ``app/config.py``).

Scope/limitation: the counter lives in process memory, so limits are enforced
per replica. A single replica (the current deployment) enforces the configured
limit exactly; horizontal scaling would multiply the effective limit by the
replica count and needs a shared store (Redis) — tracked as a follow-up.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import List, Optional, Tuple, Union

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .config import settings

# Paths never rate limited: liveness/readiness/health probes, the root banner, and the
# interactive API docs / schema. The browser timings have a limit of their own, so that they do not use up
# what the app servers that pass them on share (app.browser_timings_routes, #8188).
_EXEMPT_PATHS = frozenset(
    {"/", "/health", "/livez", "/readyz", "/docs", "/redoc", "/openapi.json", "/v1/internal/browser-timings"}
)

# Top-level ``/v1`` areas whose second path segment is NOT a tenant slug, so we
# do not mis-key their requests onto a bogus "tenant" bucket. Everything else
# under ``/v1`` is assumed tenant-scoped (``/v1/<area>/<tenant_slug>/...``).
# ``repositories`` is here for the REPO-4.3 webhook ingress (/v1/repositories/webhook/{provider}):
# its second segment is the literal "webhook", so without this entry every provider delivery
# for every tenant would share one bogus ``tenant:webhook`` bucket and one busy repository
# could throttle everybody else's pushes. Falling through to the per-IP bucket keys deliveries
# by the provider address that sent them, which is the right granularity for an endpoint that
# carries no tenant credential.
_NON_TENANT_AREAS = frozenset({"browse", "tenants", "platform", "repositories"})

# Sweep stale buckets once the table grows past this many keys — at most once per
# :data:`_PRUNE_INTERVAL_SECONDS`, never on every request (RCH-5).
_PRUNE_THRESHOLD = 10_000
_PRUNE_INTERVAL_SECONDS = 1.0
# Hard cap on the window table. A flood of distinct keys inside one window has nothing
# expired to prune; past the cap the oldest windows are evicted, so memory stays bounded.
_MAX_WINDOWS = 50_000

# The verified-credential set (RCH-5): sha256 digests of API keys the database verified,
# each for :data:`_VERIFIED_TTL_SECONDS`, at most :data:`_VERIFIED_MAX` of them.
_VERIFIED_TTL_SECONDS = 300.0
_VERIFIED_MAX = 10_000
_verified_lock = threading.Lock()
_verified: "OrderedDict[str, float]" = OrderedDict()


@dataclass
class _Window:
    """A single fixed window: how many requests so far and when it resets."""

    count: int
    reset_at: float
    #: The limit the last :meth:`FixedWindowRateLimiter.check` applied, for :meth:`~FixedWindowRateLimiter.exhausted`.
    limit: Optional[int] = None


class FixedWindowRateLimiter:
    """Thread-safe in-process fixed-window rate limiter.

    Each key gets a window of ``window_seconds``; the first request in a window
    starts the clock and subsequent requests increment the count until the
    window rolls over.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Insertion-ordered: the first entry is the oldest window (a reset moves a key to the end).
        self._windows: "OrderedDict[str, _Window]" = OrderedDict()
        self._last_prune = float("-inf")

    def __len__(self) -> int:
        """How many windows the table holds."""
        with self._lock:
            return len(self._windows)

    def check(
        self, key: str, limit: int, window_seconds: int, now: float
    ) -> Tuple[bool, int, int, int]:
        """Record a hit for ``key`` and report whether it is within ``limit``.

        Args:
            key: Bucket identifier.
            limit: Max requests allowed per window.
            window_seconds: Window length in seconds.
            now: Monotonic timestamp (``time.monotonic()``).

        Returns:
            ``(allowed, remaining, reset_after_seconds, retry_after_seconds)``.
            ``remaining`` is requests left in the current window;
            ``reset_after_seconds`` is seconds until the window rolls over;
            ``retry_after_seconds`` equals it and is ``0`` when allowed.
        """
        with self._lock:
            window = self._windows.get(key)
            if window is None or now >= window.reset_at:
                window = _Window(count=0, reset_at=now + window_seconds)
                self._windows[key] = window
                self._windows.move_to_end(key)
                self._bound(now)
            window.count += 1
            window.limit = limit
            count = window.count
            reset_after = max(0, int(round(window.reset_at - now)))

        allowed = count <= limit
        remaining = max(0, limit - count)
        retry_after = reset_after if not allowed else 0
        return allowed, remaining, reset_after, retry_after

    def exhausted(self, key: str, now: float) -> Optional[Tuple[int, int]]:
        """Whether ``key``'s live window has already used up the limit last applied to it.

        Answers from the key alone, without knowing the limit, so a caller can refuse a throttled
        request before doing any work to look the limit up (RCH-42, #7565). A refused hit is
        counted, as :meth:`check` counts one.

        Args:
            key: Bucket identifier.
            now: Monotonic timestamp (``time.monotonic()``).

        Returns:
            ``(limit, retry_after_seconds)`` when the next hit would be refused, else ``None``
            (no window yet, the window has reset, or it still has room).
        """
        with self._lock:
            window = self._windows.get(key)
            if window is None or window.limit is None or now >= window.reset_at:
                return None
            if window.count < window.limit:
                return None
            window.count += 1
            return window.limit, max(0, int(round(window.reset_at - now)))

    def _bound(self, now: float) -> None:
        """Keep the table small after a new window was added. Caller must hold the lock.

        Past :data:`_PRUNE_THRESHOLD` keys the expired windows are swept — at most once per
        :data:`_PRUNE_INTERVAL_SECONDS`, so a flood cannot make every request scan the table.
        Past :data:`_MAX_WINDOWS` the oldest windows are evicted, one per new key (O(1) each).
        """
        if len(self._windows) > _PRUNE_THRESHOLD and now - self._last_prune >= _PRUNE_INTERVAL_SECONDS:
            self._last_prune = now
            self._prune(now)
        while len(self._windows) > _MAX_WINDOWS:
            self._windows.popitem(last=False)

    def _prune(self, now: float) -> None:
        """Drop windows that have already reset. Caller must hold the lock."""
        expired = [k for k, w in self._windows.items() if now >= w.reset_at]
        for k in expired:
            del self._windows[k]


# ─────────────────────────────── verified credentials ───────────────────────────────


def _digest(credential: str) -> str:
    """The bucket-safe hash of a raw credential (never stored or logged in the clear)."""
    return hashlib.sha256(credential.encode("utf-8")).hexdigest()[:32]


def note_verified_credential(credential: str, *, now: Optional[float] = None) -> None:
    """Remember that the database verified ``credential`` (RCH-5, #7528).

    Called by :meth:`Database.validate_api_key` and :meth:`Database.resolve_mcp_api_key_tenant_id`
    on success. Later requests presenting the same key get the authenticated tier and their own
    bucket; until then the key is charged as public traffic, so a made-up key never gets either.

    Args:
        credential: The raw key the caller presented.
        now: Monotonic time (tests); defaults to ``time.monotonic()``.
    """
    if not credential:
        return
    now = time.monotonic() if now is None else now
    digest = _digest(credential)
    with _verified_lock:
        _verified[digest] = now + _VERIFIED_TTL_SECONDS
        _verified.move_to_end(digest)
        while len(_verified) > _VERIFIED_MAX:
            _verified.popitem(last=False)


def _is_verified(credential: str, now: float) -> bool:
    """True when ``credential`` was verified within :data:`_VERIFIED_TTL_SECONDS`."""
    digest = _digest(credential)
    with _verified_lock:
        expires = _verified.get(digest)
        if expires is None:
            return False
        if now >= expires:
            del _verified[digest]
            return False
        return True


def forget_verified_credentials() -> None:
    """Empty the verified-credential set (tests, and a process-wide key revocation)."""
    with _verified_lock:
        _verified.clear()


def verified_credential_count() -> int:
    """How many credentials are currently remembered as verified."""
    with _verified_lock:
        return len(_verified)


# ─────────────────────────────── client address ───────────────────────────────

_Network = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


@lru_cache(maxsize=8)
def _trusted_networks(raw: str) -> Tuple[_Network, ...]:
    """Parse ``APIOME_TRUSTED_PROXIES`` (comma-separated IPs / CIDRs); bad entries are skipped."""
    networks: List[_Network] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _is_trusted(address: str, networks: Tuple[_Network, ...]) -> bool:
    """True when ``address`` is a valid IP inside one of ``networks``."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(ip in network for network in networks)


def _client_ip(request: Request) -> str:
    """The client's address for per-address budgets and the access log.

    The direct peer, unless the peer is one of ``APIOME_TRUSTED_PROXIES`` (RCH-5, #7528): then
    ``X-Forwarded-For`` is read from the right, skipping trusted hops, and the first untrusted
    address is the client. Values left of it were written by the client and are not believed. A
    malformed hop ends the walk at the last address known good. With no trusted proxies configured
    (the default) forwarded headers are ignored, so the key cannot be spoofed.

    Args:
        request: The incoming request.

    Returns:
        An IP address, or ``"unknown"`` when the server did not report a peer.
    """
    client = request.client
    peer = client.host if client and client.host else "unknown"
    networks = _trusted_networks(settings.trusted_proxies or "")
    if not networks or not _is_trusted(peer, networks):
        return peer
    forwarded = request.headers.get("x-forwarded-for") or ""
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    candidate = peer
    for hop in reversed(hops):
        try:
            ipaddress.ip_address(hop)
        except ValueError:
            break
        candidate = hop
        if not _is_trusted(hop, networks):
            break
    return candidate


def _tenant_from_path(path: str) -> str | None:
    """Extract the tenant slug from a ``/v1/<area>/<tenant_slug>/...`` path.

    Returns ``None`` for non-versioned paths and for the areas whose second
    segment is not a tenant slug (see :data:`_NON_TENANT_AREAS`).
    """
    segments = [s for s in path.split("/") if s]
    if len(segments) < 3 or segments[0] != "v1":
        return None
    if segments[1] in _NON_TENANT_AREAS:
        return None
    return segments[2]


def _presented_credentials(request: Request) -> Tuple[Optional[str], List[str]]:
    """Split a request's credentials into a bearer token and candidate API keys.

    Returns:
        ``(bearer, keys)``: the ``Authorization: Bearer`` token (``None`` without one), and the
        raw keys the request carries — ``X-API-Key``, the password of basic auth (Pact clients,
        the schema registry) and the bearer token itself (MCP keys travel as bearer tokens).
    """
    keys: List[str] = []
    x_api_key = (request.headers.get("x-api-key") or "").strip()
    if x_api_key:
        keys.append(x_api_key)
    authorization = (request.headers.get("authorization") or "").strip()
    scheme, _, value = authorization.partition(" ")
    value = value.strip()
    bearer: Optional[str] = None
    if scheme.lower() == "bearer" and value:
        bearer = value
        keys.append(value)
    elif scheme.lower() == "basic" and value:
        try:
            _, sep, password = base64.b64decode(value, validate=True).decode("utf-8").partition(":")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            sep, password = "", ""
        if sep and password:
            keys.append(password)
    return bearer, keys


def _verified_jwt_subject(token: str) -> Optional[str]:
    """The user of a session JWT that verifies against the signing secret, else ``None``.

    A local signature check (no database), so the middleware can afford it on every request.
    """
    from .auth import decode_jwt  # local import: auth → database → this module would be a cycle

    if token.count(".") != 2:
        return None
    payload = decode_jwt(token)
    if not payload:
        return None
    subject = payload.get("user_id") or payload.get("sub")
    return str(subject) if subject else None


def resolve_identity(request: Request) -> Tuple[str, bool]:
    """Resolve the rate-limit bucket key and authenticated tier for a request.

    Only a credential the middleware can trust earns the authenticated tier (RCH-5, #7528): a
    session JWT that verifies locally, or an API key the database verified recently (see
    :func:`note_verified_credential`). Everything else is public traffic, bucketed by client
    address (and the tenant slug in the path), so it can neither escape the public limit with a
    made-up credential nor spend the bucket a tenant's signed-in users share.

    Returns ``(key, is_authenticated)``. The key is prefixed by its source (``key:`` /
    ``tenant:`` / ``user:`` / ``ip:``) so the namespaces never collide.
    """
    tenant = _tenant_from_path(request.url.path)
    bearer, keys = _presented_credentials(request)

    if bearer:
        subject = _verified_jwt_subject(bearer)
        if subject:
            return (f"tenant:{tenant}", True) if tenant else (f"user:{subject}", True)

    now = time.monotonic()
    for key in keys:
        if _is_verified(key, now):
            return f"key:{_digest(key)}", True

    address = _client_ip(request)
    if tenant:
        return f"ip:{address}:tenant:{tenant}", False
    return f"ip:{address}", False


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Starlette middleware enforcing the per-tenant fixed-window limits."""

    def __init__(self, app, limiter: FixedWindowRateLimiter | None = None) -> None:
        super().__init__(app)
        self._limiter = limiter or FixedWindowRateLimiter()

    async def dispatch(self, request: Request, call_next):
        if not settings.rate_limit_enabled or request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        key, is_authenticated = resolve_identity(request)
        limit = (
            settings.rate_limit_authenticated_per_minute
            if is_authenticated
            else settings.rate_limit_public_per_minute
        )
        window_seconds = max(1, settings.rate_limit_window_seconds)
        tier = "auth" if is_authenticated else "pub"

        allowed, remaining, reset_after, retry_after = self._limiter.check(
            f"{tier}:{key}", limit, window_seconds, time.monotonic()
        )

        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset_after),
        }

        if not allowed:
            headers["Retry-After"] = str(retry_after)
            # Use the consistent error envelope (#3617) so a throttled caller gets the same shape as
            # every other REST error, including the request id for correlation. ``detail`` is kept
            # for backward compatibility.
            from .observability import build_error_envelope  # local import avoids a cycle

            detail_message = "Rate limit exceeded. Slow down and retry later."
            return JSONResponse(
                status_code=429,
                content=build_error_envelope(
                    status_code=429,
                    message=detail_message,
                    detail=detail_message,
                    error_type="rate_limited",
                    request_id=getattr(request.state, "request_id", None),
                ),
                headers=headers,
            )

        response: Response = await call_next(request)
        for name, value in headers.items():
            response.headers[name] = value
        return response
