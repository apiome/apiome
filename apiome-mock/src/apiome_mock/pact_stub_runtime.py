"""Serve pacts as a mock — the hosted stub, PFX-9.7 (#7325).

``/{tenant}/~pacts/{provider}/{name}/…`` answers with what the selected pacts of a provider promise
(the stub is saved through apiome-rest's ``PUT /v1/tenants/{t}/pact-stubs/{provider}/{name}``):

1. The caller presents a workspace API key of the tenant (``X-Api-Key``), as for a private draft
   mock: pacts are private to the workspace. Another tenant's key is refused like no key.
2. The stub is **compiled once** — its row, the provider's publications, the selection
   (:func:`app.pact_stub.select_stub_pacts`) and the chosen pacts' content — and kept in memory by
   :class:`PactStubCache`. Serving a request reads nothing from the database.
3. The request is matched (:func:`app.pact_stub.match_request`); ``X-Mock-Scenario`` names the
   provider state to answer in. A match is answered with the interaction's status, headers and body
   exactly, marked ``X-Mock-Stub: pact`` and ``X-Mock-Stub-Interaction``.
4. No match: with ``fallback: spec`` the spec mock of the stub's fallback version answers, marked
   ``X-Mock-Stub: fallback-spec``; otherwise a 501 problem, marked ``X-Mock-Stub: no-match``. Both
   carry the reason in ``X-Mock-Stub-Reason``.

**Rebuilt when the selected pacts change.** apiome-db V464's triggers ``NOTIFY`` the channel
``apiome_pact_stub_changed`` with the tenant id whenever a stub, a publication, a branch, a
deployment or a release of that tenant changes; :func:`run_stub_notify_listener` drops the tenant's
compiled stubs and the next request compiles them again. A (re)connected listener drops every stub,
since a notification sent while it was away was lost; a compiled stub is also recompiled after
``ttl_seconds`` as a backstop.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import structlog
from app.pact_candidate_sql import CANDIDATE_SELECT, PACT_CONTENT_SELECT, candidates_from_rows
from app.pact_stub import (
    FALLBACK_SPEC,
    NOTIFY_CHANNEL,
    STUB_HEADER,
    STUB_INTERACTION_HEADER,
    STUB_REASON_HEADER,
    STUB_SCENARIOS_HEADER,
    STUB_URL_SEGMENT,
    CompiledStub,
    StubPact,
    compile_stub,
    match_request,
    parse_source,
    select_stub_pacts,
)
from fastapi import Request
from fastapi.responses import Response
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from apiome_mock.problems import not_found, problem_response, unauthorized

_log = structlog.get_logger(__name__)

__all__ = [
    "LoadedStub",
    "PactStubCache",
    "load_stub",
    "run_stub_notify_listener",
    "serve_pact_stub",
]

#: The stub of a URL, with its fallback spec mock (``NULL`` when the version is gone).
_STUB_LOOKUP = """
    SELECT s.id::text AS id, s.tenant_id::text AS tenant_id, s.provider_id::text AS provider_id,
           s.sources, s.fallback, fp.slug AS fallback_project, fv.version_id AS fallback_version
    FROM apiome.pact_stub s
    INNER JOIN apiome.tenants t ON t.id = s.tenant_id AND t.slug = %s AND t.deleted_at IS NULL
    INNER JOIN apiome.pacticipant p
        ON p.id = s.provider_id AND p.tenant_id = s.tenant_id AND p.slug = %s AND p.deleted_at IS NULL
    LEFT JOIN apiome.versions fv ON fv.id = s.fallback_version_id AND fv.deleted_at IS NULL
    LEFT JOIN apiome.projects fp ON fp.id = fv.project_id AND fp.deleted_at IS NULL AND fp.tenant_id = s.tenant_id
    WHERE s.name = %s
"""

#: Header values must be Latin-1; a reason quoting a path or a state is kept readable in ASCII.
_MAX_HEADER_CHARS = 500

#: Recorded response headers the server sets itself from the body it sends.
_FRAMING_HEADERS = frozenset({"content-length", "transfer-encoding", "connection"})

#: Calls the spec mock for ``(project, version)`` with the current request; supplied by the server.
SpecFallback = Callable[[str, str], Awaitable[Response]]


@dataclass(frozen=True)
class LoadedStub:
    """A compiled stub and what answers when it does not.

    Attributes:
        tenant_id: The owning tenant (what a notification names).
        compiled: The interactions it answers and what it skipped.
        fallback: ``spec`` or ``not-implemented``.
        fallback_project: The fallback spec mock's project slug (``None`` when gone or not set).
        fallback_version: Its version label.
        loaded_at: ``time.monotonic()`` when it was compiled.
    """

    tenant_id: str
    compiled: CompiledStub
    fallback: str
    fallback_project: str | None
    fallback_version: str | None
    loaded_at: float


async def load_stub(pool: AsyncConnectionPool, tenant: str, provider: str, name: str) -> LoadedStub | None:
    """Compile one stub from the database (three reads), or ``None`` when there is no such stub.

    Args:
        pool: The database pool.
        tenant: The tenant slug in the URL.
        provider: The provider's handle in the URL.
        name: The stub's name.

    Returns:
        The compiled stub.
    """
    async with pool.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(_STUB_LOOKUP, (tenant, provider, name))
            row = await cur.fetchone()
            if row is None:
                return None
            raw = row["sources"]
            sources = [parse_source(item) for item in (json.loads(raw) if isinstance(raw, str) else raw)]
            await cur.execute(CANDIDATE_SELECT, (row["provider_id"],))
            candidates = candidates_from_rows(await cur.fetchall())
            selected, skipped = select_stub_pacts(sources, candidates)
            contents: dict[tuple[str, str], Any] = {}
            if selected:
                await cur.execute(
                    PACT_CONTENT_SELECT, (row["provider_id"], sorted({p.candidate.sha for p in selected}))
                )
                for item in await cur.fetchall():
                    contents[(str(item["consumer_id"]), str(item["sha"]).strip())] = item["content"]
    pacts = []
    for pact in selected:
        document = contents.get((pact.candidate.consumer_id, pact.candidate.sha))
        if isinstance(document, str):
            document = json.loads(document)
        if isinstance(document, dict):
            pacts.append(
                StubPact(pact.candidate.consumer_name, pact.candidate.version_number, pact.candidate.sha, document)
            )
    compiled = await asyncio.to_thread(compile_stub, pacts)
    compiled.skipped[:0] = skipped
    _log.info(
        "pact_stub_compiled",
        tenant=tenant,
        provider=provider,
        name=name,
        interactions=len(compiled.interactions),
        skipped=len(compiled.skipped),
    )
    return LoadedStub(
        tenant_id=row["tenant_id"],
        compiled=compiled,
        fallback=row["fallback"],
        fallback_project=row.get("fallback_project"),
        fallback_version=row.get("fallback_version"),
        loaded_at=time.monotonic(),
    )


Loader = Callable[[AsyncConnectionPool, str, str, str], Awaitable[LoadedStub | None]]


class PactStubCache:
    """Compiled stubs by URL, compiled once per change.

    An unknown stub is remembered too (for ``negative_ttl_seconds``) so probing a URL that serves
    nothing does not read the database on every request. Concurrent first requests for one stub
    share a single compilation.

    Args:
        ttl_seconds: How long a compiled stub is served before it is compiled again (a backstop:
            notifications rebuild it sooner).
        negative_ttl_seconds: How long "no such stub" is remembered.
        max_entries: How many stubs are kept; the least recently used goes first.
        loader: How a stub is compiled (tests inject one).
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = 300.0,
        negative_ttl_seconds: float = 10.0,
        max_entries: int = 256,
        loader: Loader = load_stub,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.negative_ttl_seconds = negative_ttl_seconds
        self.max_entries = max_entries
        self._loader = loader
        self._entries: OrderedDict[tuple[str, str, str], tuple[LoadedStub | None, float]] = OrderedDict()
        self._loading: dict[tuple[str, str, str], asyncio.Future[LoadedStub | None]] = {}

    def __len__(self) -> int:
        return len(self._entries)

    async def get(self, pool: AsyncConnectionPool, tenant: str, provider: str, name: str) -> LoadedStub | None:
        """The compiled stub of a URL, compiling it when it is not held (or has expired)."""
        key = (tenant, provider, name)
        held = self._entries.get(key)
        now = time.monotonic()
        if held is not None:
            stub, stamp = held
            ttl = self.ttl_seconds if stub is not None else self.negative_ttl_seconds
            if now - stamp < ttl:
                self._entries.move_to_end(key)
                return stub
            del self._entries[key]
        pending = self._loading.get(key)
        if pending is not None:
            return await asyncio.shield(pending)
        future: asyncio.Future[LoadedStub | None] = asyncio.get_running_loop().create_future()
        self._loading[key] = future
        try:
            stub = await self._loader(pool, tenant, provider, name)
        except BaseException as exc:
            future.set_exception(exc)
            future.exception()  # retrieved: a waiter that went away does not log it as unhandled
            raise
        finally:
            self._loading.pop(key, None)
        self._entries[key] = (stub, time.monotonic())
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)
        future.set_result(stub)
        return stub

    def invalidate_tenant(self, tenant_id: str) -> None:
        """Drop the tenant's compiled stubs, and every remembered "no such stub" (it may exist now)."""
        for key, (stub, _) in list(self._entries.items()):
            if stub is None or stub.tenant_id == tenant_id:
                del self._entries[key]

    def clear(self) -> None:
        """Drop everything."""
        self._entries.clear()


async def _default_connect(database_url: str) -> Any:
    import psycopg

    return await psycopg.AsyncConnection.connect(database_url, autocommit=True)


async def run_stub_notify_listener(
    database_url: str,
    cache: PactStubCache,
    *,
    stop_event: asyncio.Event,
    initial_backoff_seconds: float = 0.5,
    max_backoff_seconds: float = 30.0,
    connect: Callable[[str], Awaitable[Any]] = _default_connect,
) -> None:
    """Listen on ``apiome_pact_stub_changed`` and drop the named tenant's stubs, reconnecting forever.

    Every successful (re)connect clears the cache: a notification sent while disconnected was lost.

    Args:
        database_url: Connection URI for the dedicated listener connection.
        cache: The compiled stubs.
        stop_event: Set at shutdown.
        initial_backoff_seconds: First reconnect delay.
        max_backoff_seconds: Reconnect delay ceiling.
        connect: Connection factory (tests inject one).
    """
    backoff = initial_backoff_seconds
    try:
        while not stop_event.is_set():
            try:
                async with await connect(database_url) as conn:
                    await conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                    cache.clear()
                    backoff = initial_backoff_seconds
                    _log.info("pact_stub_listener_connected")
                    async for notify in conn.notifies():
                        if stop_event.is_set():
                            break
                        if notify.payload:
                            cache.invalidate_tenant(notify.payload.strip())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log.warning("pact_stub_listener_disconnected", error=str(exc), retry_in=backoff)
            if stop_event.is_set():
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(max_backoff_seconds, backoff * 2)
    finally:
        _log.info("pact_stub_listener_stopped")


def _header_text(text: str) -> str:
    """A header-safe (ASCII) rendering of a sentence, bounded."""
    return text.encode("ascii", "replace").decode("ascii")[:_MAX_HEADER_CHARS]


def _joined_headers(request: Request) -> dict[str, str]:
    """The request's headers, several values of one name joined with ``, ``."""
    joined: dict[str, str] = {}
    for name, value in request.headers.items():
        joined[name] = f"{joined[name]}, {value}" if name in joined else value
    return joined


def _marked(response: Response, mark: str, **extra: str) -> Response:
    response.headers[STUB_HEADER] = mark
    for name, value in extra.items():
        if value:
            response.headers[name] = _header_text(value)
    return response


async def serve_pact_stub(
    request: Request,
    *,
    tenant: str,
    provider: str,
    name: str,
    path: str,
    pool: AsyncConnectionPool,
    cache: PactStubCache,
    api_key_tenant: str | None,
    spec_fallback: SpecFallback,
) -> Response:
    """Answer one request to a stub.

    Args:
        request: The request.
        tenant: The tenant slug in the URL.
        provider: The provider handle in the URL.
        name: The stub name in the URL.
        path: The API path after the stub's base URL (without the leading ``/``).
        pool: The database pool (only for compiling a stub that is not held).
        cache: The compiled stubs.
        api_key_tenant: The tenant slug of the caller's validated workspace key, or ``None`` without
            one that may read pacts.
        spec_fallback: Serves the request from a spec mock (the server's REST path).

    Returns:
        The interaction's response, the spec mock's, or a problem (401, 404, 501).
    """
    instance = f"/{tenant}/{STUB_URL_SEGMENT}/{provider}/{name}"
    if api_key_tenant != tenant:
        return unauthorized(
            "A pact stub serves the workspace's pacts: send a workspace API key that may read pacts as X-Api-Key.",
            instance=instance,
        )
    stub = await cache.get(pool, tenant, provider, name)
    if stub is None:
        return not_found(f"No pact stub '{name}' serves the pacts of '{provider}'.", instance=instance)
    body = await request.body()
    api_path = "/" + path.lstrip("/")
    match = match_request(stub.compiled, request.method, api_path, request.url.query, _joined_headers(request), body)
    scenarios = "; ".join(match.scenarios)
    if match.interaction is not None:
        item = match.interaction
        response = Response(content=item.body, status_code=item.status)
        for header, value in item.headers:
            if header.lower() not in _FRAMING_HEADERS:
                response.headers.append(header, value)
        return _marked(
            response,
            "pact",
            **{STUB_INTERACTION_HEADER: item.label, STUB_SCENARIOS_HEADER: scenarios},
        )
    reason = match.reason or "No interaction matches."
    if stub.fallback == FALLBACK_SPEC and stub.fallback_project and stub.fallback_version:
        answered = await spec_fallback(stub.fallback_project, stub.fallback_version)
        return _marked(
            answered,
            "fallback-spec",
            **{STUB_REASON_HEADER: reason, STUB_SCENARIOS_HEADER: scenarios},
        )
    if stub.fallback == FALLBACK_SPEC:
        reason += " The spec mock this stub falls back to no longer exists."
    problem = problem_response(
        status=501,
        title="No interaction matches",
        detail=reason,
        problem_type="pact-stub-no-match",
        instance=instance + api_path,
        extra={"scenarios": list(match.scenarios), "interactions": len(stub.compiled.interactions)},
    )
    return _marked(problem, "no-match", **{STUB_REASON_HEADER: reason, STUB_SCENARIOS_HEADER: scenarios})
