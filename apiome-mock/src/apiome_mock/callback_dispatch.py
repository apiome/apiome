"""Outbound callback/webhook delivery for the mock runtime (#4746, PMR-2.3).

:mod:`apiome_mock.callbacks` parses *what* a version promises to send; this module actually sends
it, and is where the acceptance boundary of PMR-2.3 is enforced. One delivery runs four gates, in
this order, and stops at the first one that fails:

1. **Render.** The payload and header values are rendered with the same bounded template engine
   scenario responses use (:mod:`app.mock_template`), so an event body can be driven by fixture
   packs (``{{fixture.<name>}}``) and by the triggering request, deterministically for a seed.
2. **Validate.** The rendered payload is checked against the definition's declared
   ``payloadSchema``. A payload that does not validate is *never* delivered — the runtime refuses
   to teach a consumer a shape the contract does not promise.
3. **Authorize.** The target must match the definition's destination allowlist, and it must
   satisfy the SSRF policy (:mod:`app.ssrf_guard`): public addresses only, no credentials in the
   URL, ``http``/``https`` only. The URL and a literal address are checked before anything is
   sent; a host name is resolved and checked by the connection itself
   (:mod:`apiome_mock.outbound`), which then uses the checked address. Deployments that
   legitimately deliver to a local receiver (a CI job's own listener) opt in explicitly with
   ``allow_private_destinations``.
4. **Deliver.** Attempts follow the definition's :class:`~apiome_mock.callbacks.RetryPolicy`,
   whose delays are a pure function of the stored knobs — no jitter, no clock input — so the same
   fixture-driven event always produces the same attempt timeline.

Delivery costs are bounded (#7734): one tenant has at most :data:`MAX_CONCURRENT_PER_TENANT`
deliveries open at once, and waiting for a turn, every attempt and every backoff share one deadline.
All callbacks one request fires share the same deadline, so a mocked response is held for at most
:data:`DELIVERY_DEADLINE_SECONDS`. A delivery the deadline ends has the outcome ``timeout``.

Every delivery, including one that never left the process, produces a :class:`DeliveryRecord`:
appended to a bounded in-memory :class:`DeliveryLog` (served by ``__mock__/callbacks/deliveries``)
and emitted as structured log lines, one per attempt plus one terminal line. Records and logs
carry the destination's origin and path but never its query string, never header values, and
never the payload — a webhook URL routinely carries a bearer token in its query, and a mock must
not be the thing that writes it to a CI log.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Mapping, Protocol
from urllib.parse import urlsplit, urlunsplit

import structlog
from app.mock_callbacks import MAX_TOTAL_DELIVERY_MS
from app.mock_match import MatchContext
from app.mock_template import RenderBudget, RenderEnv, TemplateLimitError, make_rng, render_text, render_value
from app.pact_capture import mock_session_digest
from app.ssrf_guard import SSRFError, is_disallowed_address, validate_url_policy

from apiome_mock.callbacks import CallbackDefinition
from apiome_mock.outbound import GuardedOutboundClient, OutboundError, OutboundRefusedError
from apiome_mock.schema_synthesizer import validate_value

__all__ = [
    "CALLBACK_ATTEMPT_HEADER",
    "CALLBACK_HEADER",
    "CALLBACK_URL_HEADER",
    "DEFAULT_DELIVERY_LOG_SIZE",
    "DELIVERY_DEADLINE_SECONDS",
    "MAX_CONCURRENT_PER_TENANT",
    "CallbackDispatcher",
    "CallbackTransport",
    "DeliveryAttempt",
    "DeliveryLog",
    "DeliveryRecord",
    "DestinationRefusedError",
    "HttpxCallbackTransport",
    "OutboundRequest",
    "TransportError",
    "build_dispatcher",
    "redact_destination",
]

_log = structlog.get_logger(__name__)

#: Two directions, one name. On the response to a triggering request it summarizes what fired
#: (``name=outcome`` pairs); on the outbound callback it names the definition that produced it.
CALLBACK_HEADER = "X-Mock-Callback"

#: Header stamped on every outbound callback carrying the 1-based attempt number, so a receiver
#: can tell a retry from a fresh event without diffing payloads.
CALLBACK_ATTEMPT_HEADER = "X-Mock-Callback-Attempt"

#: Request header a consumer sets to choose *its own* receiver for the callbacks a request fires.
#: The value still has to match the definition's allowlist — naming a destination is a choice
#: among authorized ones, never a way to add one.
CALLBACK_URL_HEADER = "X-Mock-Callback-Url"

#: Delivery records held per runtime before the oldest is dropped.
DEFAULT_DELIVERY_LOG_SIZE = 100

#: Bytes of a receiver's answer that are read. Only its status is used; reading a short body to its
#: end lets the connection be reused.
MAX_RECEIVER_BODY_BYTES = 65_536

#: Deliveries one tenant may have open at once in this process; further ones wait for their turn.
MAX_CONCURRENT_PER_TENANT = 10

#: Longest a delivery may take, the wait for its turn included. It equals the largest schedule a
#: definition may be saved with, so no saved schedule is cut short on its own.
DELIVERY_DEADLINE_SECONDS = MAX_TOTAL_DELIVERY_MS / 1000

#: Versions whose delivery logs are kept at once; the least recently used one is dropped first.
MAX_LOGGED_SCOPES = 256

#: The ``(tenant, project, version)`` a delivery belongs to.
Scope = tuple[str, str, str]

#: Terminal outcomes of one delivery.
Outcome = Literal["delivered", "failed", "rejected", "invalid-payload", "render-failed", "timeout", "error"]


class TransportError(RuntimeError):
    """One delivery attempt never produced a response (timeout, DNS, connection refused)."""


class DestinationRefusedError(TransportError):
    """The outbound network policy refused the destination, so nothing was sent and no retry helps."""


@dataclass(frozen=True)
class OutboundRequest:
    """One outbound callback request, fully rendered and authorized.

    Attributes:
        method: HTTP method.
        url: Absolute destination URL (already allowlisted; its host name is checked on connect).
        headers: Header pairs to send, the runtime's own markers included.
        body: Serialized request body, or ``None`` when the definition declares none.
        timeout_seconds: Ceiling on the whole attempt.
    """

    method: str
    url: str
    headers: tuple[tuple[str, str], ...]
    body: str | None
    timeout_seconds: float


class CallbackTransport(Protocol):
    """How the dispatcher puts one request on the wire.

    Extracted as a protocol so tests can assert the full retry timeline without a socket, and so
    a deployment can substitute a transport with its own connection policy.
    """

    async def send(self, request: OutboundRequest) -> int:
        """Send one request and return the response status.

        Args:
            request: The rendered, authorized outbound request.

        Returns:
            The destination's HTTP response status.

        Raises:
            DestinationRefusedError: The network policy refused the destination.
            TransportError: The attempt produced no response at all.
        """
        ...  # pragma: no cover - protocol declaration


@dataclass(frozen=True)
class DeliveryAttempt:
    """One attempt within a delivery.

    Attributes:
        attempt: 1-based attempt number.
        delay_ms: Delay waited *before* this attempt (0 for the first).
        status: Response status, or ``None`` when the attempt produced no response.
        error: Transport error message when ``status`` is ``None``.
        duration_ms: Wall-clock duration of the attempt itself, excluding the delay.
    """

    attempt: int
    delay_ms: int
    status: int | None = None
    error: str | None = None
    duration_ms: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Render the attempt for JSON output and structured logs."""
        return {
            "attempt": self.attempt,
            "delayMs": self.delay_ms,
            "status": self.status,
            "error": self.error,
            "durationMs": round(self.duration_ms, 3),
        }


@dataclass(frozen=True)
class DeliveryRecord:
    """The observable outcome of one callback delivery.

    Attributes:
        id: Monotonic per-runtime identifier (``"delivery-1"``), stable across replays.
        callback: The definition's name.
        digest: The definition's content digest.
        outcome: Terminal outcome (see :data:`Outcome`).
        detail: One human-readable sentence explaining the outcome.
        destination: The delivery target, with its query string redacted.
        method: Outbound HTTP method.
        trigger: What fired the delivery — an operation key, or ``"manual"``.
        status: Status of the final attempt, when there was one.
        attempts: Every attempt made, in order.
        session: A short digest of the triggering request's ``X-Mock-Session`` token, when present.
            The raw token is the only thing protecting that caller's stateful session, so it is
            never stored or served.
        scope: The ``(tenant, project, version)`` the delivery belongs to; never rendered.
    """

    id: str
    callback: str
    digest: str
    outcome: Outcome
    detail: str
    destination: str
    method: str
    trigger: str
    status: int | None = None
    attempts: tuple[DeliveryAttempt, ...] = ()
    session: str | None = None
    scope: Scope = ("", "", "")

    @property
    def delivered(self) -> bool:
        """Whether the destination accepted the callback."""
        return self.outcome == "delivered"

    def as_dict(self) -> dict[str, Any]:
        """Render the record for the deliveries endpoint and structured logs."""
        return {
            "id": self.id,
            "callback": self.callback,
            "digest": self.digest,
            "outcome": self.outcome,
            "detail": self.detail,
            "destination": self.destination,
            "method": self.method,
            "trigger": self.trigger,
            "status": self.status,
            "session": self.session,
            "attempts": [attempt.as_dict() for attempt in self.attempts],
        }


def redact_destination_path(url: str) -> str:
    """Return a destination safe to serve to a reader: origin only, path hidden.

    Webhook URLs often keep their secret in the path (``/hooks/T000/B000/xxxx``), so on top of
    the query and fragment the path is replaced by a ``/…`` marker.

    Args:
        url: The delivery target.

    Returns:
        ``scheme://host[:port]`` plus ``/…`` when a path was present, or the input unchanged when
        it cannot be parsed.
    """
    try:
        parts = urlsplit(url)
    except ValueError:  # pragma: no cover - urlsplit is extremely permissive
        return url
    if not parts.scheme or not parts.netloc:
        return url
    return urlunsplit((parts.scheme, parts.netloc, "/…" if parts.path.strip("/") else "", "", ""))


def redact_destination(url: str) -> str:
    """Return a destination safe to log: origin and path only.

    A webhook URL routinely carries a token in its query string (``?key=...``). Delivery records
    and log lines are read in CI output and bug reports, so the query and fragment are dropped
    rather than trusted to be boring.

    Args:
        url: The delivery target.

    Returns:
        ``scheme://host[:port]/path``, or the input unchanged when it cannot be parsed.
    """
    try:
        parts = urlsplit(url)
    except ValueError:  # pragma: no cover - urlsplit is extremely permissive
        return url
    if not parts.scheme or not parts.netloc:
        return url
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


class DeliveryLog:
    """Bounded, in-order records of the runtime's most recent callback deliveries, per version.

    The log is what makes delivery outcomes *assertable* rather than merely printed: a test drives
    the triggering request, then reads ``__mock__/callbacks/deliveries`` and checks the exact
    attempt timeline. It is deliberately in-memory and bounded — a mock's observability should
    never become a place data accumulates.

    One bounded deque is kept per ``(tenant, project, version)`` scope, and the scopes themselves
    sit in an LRU. A reader sees only its own version's records, and a busy tenant can neither read
    nor evict anybody else's.
    """

    def __init__(self, max_records: int = DEFAULT_DELIVERY_LOG_SIZE, max_scopes: int = MAX_LOGGED_SCOPES) -> None:
        """Create a log.

        Args:
            max_records: Records kept per scope before the oldest is discarded (at least 1).
            max_scopes: Scopes kept before the least recently used is dropped (at least 1).
        """
        self._max_records = max(1, max_records)
        self._max_scopes = max(1, max_scopes)
        self._scopes: OrderedDict[Scope, deque[DeliveryRecord]] = OrderedDict()
        self._sequence = 0

    def next_id(self) -> str:
        """Allocate the next delivery identifier.

        Identifiers are a monotonic counter rather than a random or time-based value, so two runs
        of the same test produce byte-identical delivery records.

        Returns:
            ``"delivery-<n>"``.
        """
        self._sequence += 1
        return f"delivery-{self._sequence}"

    def record(self, record: DeliveryRecord) -> DeliveryRecord:
        """Append one record to its scope's log and return it unchanged (for call-site chaining)."""
        records = self._scopes.get(record.scope)
        if records is None:
            records = self._scopes[record.scope] = deque(maxlen=self._max_records)
            while len(self._scopes) > self._max_scopes:
                self._scopes.popitem(last=False)
        else:
            self._scopes.move_to_end(record.scope)
        records.append(record)
        return record

    def recent(
        self,
        limit: int | None = None,
        *,
        callback: str | None = None,
        scope: Scope | None = None,
    ) -> tuple[DeliveryRecord, ...]:
        """Return recorded deliveries, newest last.

        Args:
            limit: Maximum records to return (the most recent ones); ``None`` for all.
            callback: Return only records for this definition name when given.
            scope: Return only this version's records. ``None`` spans every scope (in-process
                inspection only; no served route does that).

        Returns:
            The selected records in delivery order.
        """
        if scope is not None:
            pool: list[DeliveryRecord] = list(self._scopes.get(scope, ()))
        else:
            pool = sorted(
                (r for records in self._scopes.values() for r in records),
                key=lambda r: int(r.id.rsplit("-", 1)[-1]),
            )
        records = [record for record in pool if callback is None or record.callback == callback]
        if limit is not None:
            records = records[-limit:] if limit > 0 else []
        return tuple(records)

    def clear(self) -> None:
        """Drop every recorded delivery (the identifier counter keeps advancing)."""
        self._scopes.clear()


class HttpxCallbackTransport:
    """The default transport: one :class:`~apiome_mock.outbound.GuardedOutboundClient` per dispatcher.

    Redirects are never followed. A webhook receiver that answers 302 is answering; chasing the
    redirect would deliver the payload to a URL no allowlist entry ever authorized.
    """

    def __init__(self, *, allow_private_destinations: bool = False) -> None:
        """Create the transport.

        Args:
            allow_private_destinations: Relax the SSRF guard to shape checks only, for a
                deployment that delivers to a local receiver on purpose.
        """
        self._client = GuardedOutboundClient(allow_private=allow_private_destinations)

    async def send(self, request: OutboundRequest) -> int:
        """Send one request through the guarded client and return its status."""
        try:
            response = await self._client.send(
                request.method,
                request.url,
                headers=request.headers,
                content=request.body,
                timeout_seconds=request.timeout_seconds,
                max_body_bytes=MAX_RECEIVER_BODY_BYTES,
            )
        except OutboundRefusedError as exc:
            raise DestinationRefusedError(str(exc)) from exc
        except OutboundError as exc:
            raise TransportError(str(exc)) from exc
        return response.status

    async def aclose(self) -> None:
        """Close the underlying client."""
        await self._client.aclose()


@dataclass
class DispatchRequest:
    """Everything one delivery needs beyond the definition itself.

    Attributes:
        ctx: Template/predicate view of the triggering request (``None`` for a manual trigger
            with no request context, which renders against an empty context).
        seed: Seed for the template engine's randomness, so payloads are reproducible.
        fixtures: Fixture data readable as ``{{fixture.<name>}}``.
        schema_root: The OpenAPI document ``payloadSchema`` ``$ref``s resolve against.
        destination: The caller's requested target, or ``None`` for the definition's default.
        trigger: What fired this delivery (an operation key, or ``"manual"``).
        session: The triggering request's ``X-Mock-Session`` token, when present.
        payload_override: A payload supplied by an explicit trigger, replacing the template.
        scope: The ``(tenant, project, version)`` being served; stamped on the delivery record.
            Its tenant is whose share of concurrent deliveries this one uses.
        deadline: Event-loop time the delivery must end by (:meth:`CallbackDispatcher.new_deadline`),
            shared by all callbacks of one request; ``None`` gives this delivery its own.
    """

    ctx: MatchContext | None = None
    seed: int = 0
    fixtures: Mapping[str, Any] = field(default_factory=dict)
    schema_root: dict[str, Any] | None = None
    destination: str | None = None
    trigger: str = "manual"
    session: str | None = None
    payload_override: Any = None
    has_payload_override: bool = False
    scope: Scope = ("", "", "")
    deadline: float | None = None


def _is_ip_literal(host: str) -> bool:
    """Whether a URL's host is an IP address rather than a name."""
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def _refusal_detail(reason: object) -> str:
    """The delivery record's sentence for a destination the network policy refused."""
    return f"Destination failed the outbound network policy: {reason}"


_EMPTY_CTX = MatchContext(method="", path_params={}, query={}, headers={}, body=None, body_present=False)


class _TenantSlots:
    """Caps how many deliveries each tenant has open at once.

    A tenant's semaphore exists only while it has deliveries open or waiting, so the number of
    tenants ever seen costs nothing.
    """

    def __init__(self, limit: int) -> None:
        """Create the slots.

        Args:
            limit: Deliveries one tenant may have open at once (at least 1).
        """
        self._limit = max(1, limit)
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._users: dict[str, int] = {}

    def __len__(self) -> int:
        """How many tenants have a delivery open or waiting."""
        return len(self._semaphores)

    @asynccontextmanager
    async def hold(self, tenant: str) -> AsyncIterator[None]:
        """Wait for one of ``tenant``'s slots and hold it for the ``async with`` block."""
        semaphore = self._semaphores.setdefault(tenant, asyncio.Semaphore(self._limit))
        self._users[tenant] = self._users.get(tenant, 0) + 1
        try:
            async with semaphore:
                yield
        finally:
            self._users[tenant] -= 1
            if self._users[tenant] == 0:
                del self._users[tenant], self._semaphores[tenant]


class CallbackDispatcher:
    """Renders, validates, authorizes, and delivers one callback at a time.

    A dispatcher owns the deployment-level policy (are outbound callbacks enabled at all, may they
    reach private addresses, how long may one attempt take) and the runtime's
    :class:`DeliveryLog`. The per-callback policy — payload, schema, allowlist, retries — comes
    from the definition.
    """

    def __init__(
        self,
        *,
        transport: CallbackTransport | None = None,
        allow_private_destinations: bool = False,
        timeout_seconds: float = 5.0,
        log: DeliveryLog | None = None,
        sleeper: Callable[[float], Awaitable[None]] | None = None,
        max_concurrent_per_tenant: int = MAX_CONCURRENT_PER_TENANT,
        delivery_deadline_seconds: float = DELIVERY_DEADLINE_SECONDS,
    ) -> None:
        """Create a dispatcher.

        Args:
            transport: How requests reach the wire; defaults to :class:`HttpxCallbackTransport`.
            allow_private_destinations: Permit loopback/RFC1918 targets. Off by default: a mock
                must not become a confused deputy for internal services just because a tenant
                allowlisted one.
            timeout_seconds: Deployment ceiling on one attempt; a definition's ``timeoutMs`` may
                lower it but never raise it.
            log: The delivery log to record into; a fresh bounded one by default.
            sleeper: Awaitable used for retry backoff, defaulting to :func:`asyncio.sleep`.
                Tests substitute a recorder so the deterministic schedule can be asserted without
                actually waiting.
            max_concurrent_per_tenant: Deliveries one tenant may have open at once.
            delivery_deadline_seconds: Longest a delivery may take, its wait for a turn included.
        """
        self._transport = (
            transport
            if transport is not None
            else HttpxCallbackTransport(allow_private_destinations=allow_private_destinations)
        )
        self._allow_private = allow_private_destinations
        self._timeout_seconds = timeout_seconds
        self.log = log if log is not None else DeliveryLog()
        self._sleep: Callable[[float], Awaitable[None]] = sleeper if sleeper is not None else asyncio.sleep
        self._slots = _TenantSlots(max_concurrent_per_tenant)
        self._delivery_deadline_seconds = delivery_deadline_seconds

    @property
    def allow_private_destinations(self) -> bool:
        """Whether this deployment permits non-public delivery targets."""
        return self._allow_private

    @property
    def tenants_delivering(self) -> int:
        """How many tenants have a delivery open or waiting for its turn."""
        return len(self._slots)

    def new_deadline(self) -> float:
        """The event-loop time by which deliveries starting now must end."""
        return asyncio.get_running_loop().time() + self._delivery_deadline_seconds

    async def aclose(self) -> None:
        """Release the transport's resources, if it holds any.

        Called from the runtime's shutdown path. Transports are free not to implement it (a test
        double usually holds nothing), so the capability is probed rather than required.
        """
        closer = getattr(self._transport, "aclose", None)
        if closer is not None:
            await closer()

    async def dispatch(self, definition: CallbackDefinition, request: DispatchRequest) -> DeliveryRecord:
        """Run one callback delivery end to end and return its record.

        The record is appended to the dispatcher's :class:`DeliveryLog` and logged before it is
        returned, so an outcome is observable even when the caller discards it.

        Args:
            definition: The callback to deliver.
            request: The delivery's context (see :class:`DispatchRequest`).

        Returns:
            The :class:`DeliveryRecord`, whose ``outcome`` names which gate the delivery reached.
        """
        record_id = self.log.next_id()
        target = definition.authorized_destination(request.destination)
        redacted = redact_destination_path(target if target is not None else (request.destination or ""))

        def _finish(
            outcome: Outcome,
            detail: str,
            *,
            status: int | None = None,
            attempts: tuple[DeliveryAttempt, ...] = (),
        ) -> DeliveryRecord:
            """Record, log, and return the delivery's terminal outcome."""
            record = DeliveryRecord(
                id=record_id,
                callback=definition.name,
                digest=definition.digest,
                outcome=outcome,
                detail=detail,
                destination=redacted,
                method=definition.method,
                trigger=request.trigger,
                session=mock_session_digest(request.session),
                scope=request.scope,
                status=status,
                attempts=attempts,
            )
            self.log.record(record)
            _log.info(
                "mock_callback_delivery",
                callback=record.callback,
                digest=record.digest,
                outcome=record.outcome,
                destination=record.destination,
                method=record.method,
                trigger=record.trigger,
                status=record.status,
                attempts=len(record.attempts),
                detail=record.detail,
            )
            return record

        if target is None:
            return _finish(
                "rejected",
                "Destination is not allowlisted for this callback.",
            )

        try:
            payload, headers, has_payload = self._render(definition, request)
        except TemplateLimitError as exc:
            return _finish("render-failed", f"Payload template exceeded its render limits: {exc}")

        if definition.payload_schema is not None:
            error = validate_value(payload, definition.payload_schema, request.schema_root)
            if error is not None:
                return _finish("invalid-payload", f"Rendered payload does not match the declared schema: {error}")

        authorization_error = self._authorize(target)
        if authorization_error is not None:
            return _finish("rejected", authorization_error)

        made: list[DeliveryAttempt] = []
        deadline = request.deadline if request.deadline is not None else self.new_deadline()
        if asyncio.get_running_loop().time() >= deadline:
            return _finish("timeout", "The delivery deadline passed before this callback was sent.")
        limit = asyncio.timeout_at(deadline)
        try:
            async with limit, self._slots.hold(request.scope[0]):
                status, refusal = await self._deliver(
                    definition,
                    target=target,
                    payload=payload,
                    has_payload=has_payload,
                    headers=headers,
                    attempts=made,
                )
        except Exception as exc:  # a transport that misbehaves is a callback problem, not a serving one
            # The mocked response itself is already correct and is about to be returned; letting a
            # delivery fault escape would turn a good 201 into a 500 for a reason the consumer did
            # not ask about. The fault becomes an observable outcome instead.
            if isinstance(exc, TimeoutError) and limit.expired():
                return _finish(
                    "timeout",
                    f"The delivery deadline passed after {len(made)} attempt(s).",
                    attempts=tuple(made),
                )
            _log.warning("mock_callback_dispatch_error", callback=definition.name, error=str(exc))
            return _finish("error", f"Callback delivery failed unexpectedly: {type(exc).__name__}: {exc}")
        attempts = tuple(made)
        if refusal is not None:
            return _finish("rejected", refusal, attempts=attempts)
        if status is not None and 200 <= status < 400:
            return _finish(
                "delivered",
                f"Destination accepted the callback with {status}.",
                status=status,
                attempts=attempts,
            )
        detail = (
            f"Destination answered {status} on the final attempt."
            if status is not None
            else f"No response on the final attempt: {attempts[-1].error}"
        )
        return _finish("failed", detail, status=status, attempts=attempts)

    def _render(
        self,
        definition: CallbackDefinition,
        request: DispatchRequest,
    ) -> tuple[Any, tuple[tuple[str, str], ...], bool]:
        """Render the outbound payload and headers.

        The RNG is scoped to ``(seed, "callback", name)`` — not to the destination — so the same
        event renders byte-identically no matter where it is delivered.

        Returns:
            ``(payload, headers, has_payload)``; ``has_payload`` is ``False`` when the definition
            declares no body and no trigger supplied one, in which case nothing is sent.

        Raises:
            app.mock_template.TemplateLimitError: The render budget was exhausted.
        """
        env = RenderEnv(
            ctx=request.ctx if request.ctx is not None else _EMPTY_CTX,
            rng=make_rng(request.seed, "callback", definition.name),
            fixtures=request.fixtures,
        )
        budget = RenderBudget()
        has_payload = request.has_payload_override or definition.has_body
        if request.has_payload_override:
            payload = request.payload_override
        elif definition.has_body:
            payload = render_value(definition.body, env, budget)
        else:
            payload = None

        headers: list[tuple[str, str]] = []
        for name, value in definition.headers:
            rendered = render_text(value, env, budget)
            if "\r" in rendered or "\n" in rendered:
                # A rendered header that gained CR/LF would enable request splitting downstream.
                continue
            headers.append((name, rendered))
        return payload, tuple(headers), has_payload

    def _authorize(self, target: str) -> str | None:
        """Apply the part of the SSRF policy that needs no DNS to an allowlisted target.

        The allowlist says which URLs an author *intended*; this says which of them the network
        policy permits. Both must hold. A host name is checked when the transport connects, so that
        the address checked is the address used; a refusal there is reported like one here.

        Args:
            target: The allowlisted delivery target.

        Returns:
            ``None`` when delivery may proceed, else the rejection detail.
        """
        try:
            host = validate_url_policy(target)
        except SSRFError as exc:
            return _refusal_detail(exc)
        if self._allow_private or not _is_ip_literal(host) or not is_disallowed_address(host):
            return None
        return _refusal_detail(f"{host} is a non-public address")

    async def _deliver(
        self,
        definition: CallbackDefinition,
        *,
        target: str,
        payload: Any,
        has_payload: bool,
        headers: tuple[tuple[str, str], ...],
        attempts: list[DeliveryAttempt],
    ) -> tuple[int | None, str | None]:
        """Run the definition's attempt schedule against ``target``.

        Every attempt made is appended to ``attempts`` as it ends, so the caller still has them when
        the deadline stops the schedule half way. An attempt the deadline cuts off is listed too: the
        receiver may have got it.

        Returns:
            ``(final_status, refusal)`` — the last status seen (``None`` when the final attempt
            produced no response), and why the network policy refused the destination (``None``
            when it did not). A refusal sends nothing, so it is not an attempt, and it ends the
            delivery.
        """
        body = json.dumps(payload) if has_payload else None
        timeout = min(definition.retry.timeout_ms / 1000.0, self._timeout_seconds)
        status: int | None = None

        for index in range(definition.retry.max_attempts):
            delay_ms = definition.retry.delays_ms[index - 1] if index > 0 else 0
            if delay_ms > 0:
                await self._sleep(delay_ms / 1000.0)

            outbound = OutboundRequest(
                method=definition.method,
                url=target,
                headers=(
                    *headers,
                    *((("Content-Type", "application/json"),) if body is not None else ()),
                    (CALLBACK_HEADER, definition.name),
                    (CALLBACK_ATTEMPT_HEADER, str(index + 1)),
                ),
                body=body,
                timeout_seconds=timeout,
            )
            started = time.perf_counter()
            error: str | None = None
            try:
                status = await self._transport.send(outbound)
            except DestinationRefusedError as exc:
                return None, _refusal_detail(exc)
            except asyncio.CancelledError:
                attempts.append(
                    DeliveryAttempt(
                        attempt=index + 1,
                        delay_ms=delay_ms,
                        error="stopped by the delivery deadline",
                        duration_ms=(time.perf_counter() - started) * 1000,
                    )
                )
                raise
            except TransportError as exc:
                status = None
                error = str(exc)
            duration_ms = (time.perf_counter() - started) * 1000

            attempt = DeliveryAttempt(
                attempt=index + 1,
                delay_ms=delay_ms,
                status=status,
                error=error,
                duration_ms=duration_ms,
            )
            attempts.append(attempt)
            _log.info(
                "mock_callback_attempt",
                callback=definition.name,
                destination=redact_destination(target),
                attempt=attempt.attempt,
                delay_ms=attempt.delay_ms,
                status=attempt.status,
                error=attempt.error,
                duration_ms=round(attempt.duration_ms, 3),
            )
            if not definition.retry.should_retry(status):
                break
        return status, None


def build_dispatcher(
    *,
    enabled: bool,
    allow_private_destinations: bool,
    timeout_seconds: float,
) -> CallbackDispatcher | None:
    """Build the runtime's dispatcher from resolved deployment settings.

    Both runtimes decide "outbound callbacks are off" the same way — by having no dispatcher at
    all — so a disabled deployment cannot deliver even if a definition, a bundle, or a control
    route asks it to.

    Args:
        enabled: Whether this deployment delivers callbacks at all.
        allow_private_destinations: Whether non-public destinations are permitted.
        timeout_seconds: Ceiling on one delivery attempt.

    Returns:
        The dispatcher, or ``None`` when callbacks are disabled.
    """
    if not enabled:
        return None
    return CallbackDispatcher(
        allow_private_destinations=allow_private_destinations,
        timeout_seconds=timeout_seconds,
    )
