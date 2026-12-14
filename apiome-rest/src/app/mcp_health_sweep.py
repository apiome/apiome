"""Periodic MCP endpoint reachability / latency probe (V2-MCP-27.3 / MCAT-13.3, #3713; JOB-1.19).

The discovery sweep (:mod:`app.mcp_discovery_sweep`) re-handshakes *and* re-lists an endpoint's whole
surface about once an hour — too heavy and too infrequent to tell whether a server is up. This is its
lightweight counterpart: the scheduled job ``sweep.mcp_health`` finds the endpoints whose health
cadence has elapsed and queues one ``mcp.health_check`` job for each (JOB-1.19, #8002); a worker runs
:func:`run_mcp_health_check_job`, which probes the endpoint with the MCP ``initialize`` handshake
**only** — no ``*/list`` pagination, no surface diff, no version — and records one
``mcp_endpoint_health_checks`` row: ``up`` or ``down``, the wall-clock latency, and for a failure the
stable discovery error code (:class:`app.mcp_client.errors.DiscoveryErrorCode`). :mod:`app.mcp_health`
folds those rows into the uptime summary and the health badge.

Design rules:

* **Cheap and bounded.** Each probe is capped by ``mcp_health_timeout_seconds``, at most
  ``mcp_health_max_concurrency`` run at once in one worker, and a tick queues at most
  ``mcp_health_max_per_tick`` endpoints (least recently probed first, so a backlog drains fairly).
* **Once per slot.** A check's job is keyed by its endpoint and cadence slot, so ticks that run
  while it is still queued do not queue it again; and the handler records nothing when the endpoint
  was already checked after the job was queued, so a retried job never writes a second row.
* **Never disruptive.** A probe failure is a ``down`` row, never an exception; the probe never
  touches discovery state (failure counters, backoff, quarantine) so monitoring cannot change how
  discovery treats an endpoint.
* **Same safety guards as discovery.** The probe goes through
  :func:`app.mcp_client.connect.open_session`, so the SSRF guard, the plaintext-HTTP refusal and the
  legacy-SSE fallback all apply, and it sends the endpoint's stored credentials exactly as discovery
  does (:func:`app.mcp_credentials.load_endpoint_auth_headers`).
* **Kill switch.** ``mcp_health_enabled = False`` halts the sweep: nothing is selected or queued, and
  a check already queued records nothing.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from .job_contract import PRIORITY_BACKGROUND, JobKind
from .job_handlers import ON_LIMIT_FAIL, JobContext, JobHandler, NonRetryableJobError
from .mcp_client import classify_exception, open_session
from .mcp_client.errors import DiscoveryErrorCode
from .mcp_credentials import load_endpoint_auth_headers
from .mcp_health import CHECK_DOWN, CHECK_UP

_logger = logging.getLogger(__name__)

#: How long probe rows are kept. At the default 5-minute cadence that is ~8,600 rows per endpoint;
#: older rows are pruned at the start of each tick.
HEALTH_CHECK_RETENTION_DAYS = 30

#: One endpoint's reachability check. Two attempts; the handler records at most one row per job.
MCP_HEALTH_CHECK = JobKind("mcp.health_check", max_attempts=2, lease_seconds=30, priority=PRIORITY_BACKGROUND)

#: Seconds the job's time limit leaves above the probe's own timeout.
TIME_LIMIT_MARGIN_SECONDS = 30


@dataclass(frozen=True)
class ProbeResult:
    """The outcome of one reachability probe.

    Attributes:
        status: ``up`` when the initialize handshake completed, else ``down``.
        latency_ms: Wall-clock milliseconds from starting the connect to the end of the handshake
            (or to the failure).
        error_code: The stable discovery error code for a ``down`` probe; ``None`` when ``up``.
    """

    status: str
    latency_ms: int
    error_code: Optional[str] = None


# Test seam: monkeypatch to an async callable(endpoint_row, headers, timeout_seconds) -> ProbeResult
# to bypass the network. When None, :func:`_probe_with_mcp_client` performs the live probe.
_probe_runner: Optional[
    Callable[[Dict[str, Any], Dict[str, str], float], Awaitable[ProbeResult]]
] = None


def _elapsed_ms(started: float) -> int:
    """Milliseconds since ``started`` (a :func:`time.perf_counter` reading), never negative."""
    return max(0, int(round((time.perf_counter() - started) * 1000)))


async def _probe_with_mcp_client(
    endpoint: Dict[str, Any], headers: Dict[str, str], timeout_seconds: float
) -> ProbeResult:
    """Run the ``initialize`` handshake against the endpoint and time it.

    Args:
        endpoint: The ``mcp_endpoints`` row (``endpoint_url`` and ``transport`` are used).
        headers: Auth headers to send (empty when the endpoint has no credentials).
        timeout_seconds: Wall-clock ceiling for the whole probe.

    Returns:
        ``up`` with the handshake latency, or ``down`` with the classified error code — a failure
        is a result, never an exception.
    """
    started = time.perf_counter()
    try:
        transport, _initialize = await asyncio.wait_for(
            open_session(
                str(endpoint["endpoint_url"]),
                transport=endpoint.get("transport"),
                headers=headers,
                timeout=timeout_seconds,
            ),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        return ProbeResult(CHECK_DOWN, _elapsed_ms(started), DiscoveryErrorCode.TIMEOUT.value)
    except Exception as exc:  # noqa: BLE001 - every failure is mapped to the stable taxonomy
        return ProbeResult(CHECK_DOWN, _elapsed_ms(started), classify_exception(exc).code.value)
    latency_ms = _elapsed_ms(started)
    try:
        await transport.aclose()
    except Exception:  # noqa: BLE001 - the server answered; a messy close does not make it down
        _logger.debug("health probe: closing the session for %s failed", endpoint.get("id"))
    return ProbeResult(CHECK_UP, latency_ms)


async def probe_endpoint(endpoint: Dict[str, Any], timeout_seconds: float) -> ProbeResult:
    """Probe one endpoint's reachability with its stored credentials.

    Args:
        endpoint: The ``mcp_endpoints`` row to probe.
        timeout_seconds: Wall-clock ceiling for the probe.

    Returns:
        The probe result. Never raises: an unexpected error (including in the credential read)
        becomes a ``down`` result with the ``unknown`` code.
    """
    started = time.perf_counter()
    try:
        headers = await asyncio.to_thread(load_endpoint_auth_headers, str(endpoint["id"]))
        if _probe_runner is not None:
            return await _probe_runner(endpoint, headers, timeout_seconds)
        return await _probe_with_mcp_client(endpoint, headers, timeout_seconds)
    except Exception:  # noqa: BLE001 - a probe must never fail the tick
        _logger.exception("health probe for endpoint %s raised", endpoint.get("id"))
        return ProbeResult(CHECK_DOWN, _elapsed_ms(started), DiscoveryErrorCode.UNKNOWN.value)


def health_check_payload(endpoint: Mapping[str, Any], *, queued_at: datetime) -> Dict[str, Any]:
    """The job payload for one endpoint's check.

    Args:
        endpoint: The ``mcp_endpoints`` row.
        queued_at: When the sweep queued it (a check recorded after this one makes it redundant).

    Returns:
        ``{"tenant_id", "endpoint_id", "queued_at"}``.
    """
    return {
        "tenant_id": str(endpoint["tenant_id"]),
        "endpoint_id": str(endpoint["id"]),
        "queued_at": queued_at.isoformat(),
    }


def health_check_key(endpoint_id: str, *, cadence_seconds: int, now: datetime) -> str:
    """The idempotency key of an endpoint's check: the endpoint and its cadence slot.

    Args:
        endpoint_id: The endpoint.
        cadence_seconds: The health cadence (values below 1 are treated as 1).
        now: The current time.

    Returns:
        ``"<endpoint_id>:<slot>"``; every tick within one cadence slot gives the same key.
    """
    slot = int(now.timestamp()) // max(1, int(cadence_seconds))
    return f"{endpoint_id}:{slot}"


def process_mcp_health_sweep(db: Any, *, now: Optional[datetime] = None) -> int:
    """Run one health-sweep tick: queue a check for every due endpoint.

    Prunes probe rows older than :data:`HEALTH_CHECK_RETENTION_DAYS`, selects the due endpoints
    (:meth:`Database.list_due_mcp_health_endpoints`) and submits one ``mcp.health_check`` job each.
    One endpoint failing to queue never stops the others.

    Args:
        db: The database handle the tick reads and writes through.
        now: The current time (tests pin it).

    Returns:
        How many checks were queued (0 when halted by the kill switch or nothing was due). A check
        already queued in this cadence slot counts once, when it was first queued.
    """
    from .config import settings
    from .job_submit import submit_job

    if not settings.mcp_health_enabled:
        return 0

    try:
        db.prune_mcp_health_checks(retention_days=HEALTH_CHECK_RETENTION_DAYS)
    except Exception:  # noqa: BLE001 - pruning is housekeeping; never stop probing for it
        _logger.exception("health sweep: pruning old probes failed")

    cadence = int(settings.mcp_health_cadence_seconds)
    due: List[Dict[str, Any]] = db.list_due_mcp_health_endpoints(
        cadence_seconds=cadence,
        limit=max(1, int(settings.mcp_health_max_per_tick)),
    )
    moment = now or datetime.now(timezone.utc)
    queued = 0
    for endpoint in due:
        try:
            job = submit_job(
                MCP_HEALTH_CHECK,
                health_check_payload(endpoint, queued_at=moment),
                tenant_id=str(endpoint["tenant_id"]),
                key=health_check_key(str(endpoint["id"]), cadence_seconds=cadence, now=moment),
            )
        except Exception:  # noqa: BLE001 - one endpoint never stops the others
            _logger.exception("health sweep: queuing the check of %s failed", endpoint.get("id"))
            continue
        if _same_moment(job.payload, moment):
            queued += 1
    if due:
        _logger.info("mcp health sweep: due=%d queued=%d", len(due), queued)
    return queued


def _same_moment(payload: Optional[Mapping[str, Any]], moment: datetime) -> bool:
    """Whether a job's payload was written by this tick (so it is a new job, not an earlier one)."""
    return str((payload or {}).get("queued_at") or "") == moment.isoformat()


def _parse_time(value: Any) -> Optional[datetime]:
    """An ISO-8601 time (naive taken as UTC), or ``None`` when it is not one."""
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _checked_since(db: Any, endpoint_id: str, since: Optional[datetime]) -> bool:
    """Whether the endpoint has a check recorded at or after ``since``.

    Args:
        db: The database.
        endpoint_id: The endpoint.
        since: The job's ``queued_at``; ``None`` never counts as checked.

    Returns:
        True when a newer check exists (an earlier attempt of this job, or another job, recorded it).
    """
    if since is None:
        return False
    rows = db.list_mcp_health_checks(endpoint_id, window_hours=1, limit=1)
    if not rows:
        return False
    newest = _parse_time(rows[0].get("checked_at"))
    return newest is not None and newest >= since


async def run_mcp_health_check_job(context: JobContext) -> Dict[str, Any]:
    """Probe one endpoint and record the result (an ``async`` handler).

    Args:
        context: The job; ``context.payload`` is :func:`health_check_payload`'s.

    Returns:
        ``{"endpoint_id", "status", "latency_ms", "error_code"}`` when a check was recorded;
        ``{"endpoint_id", "skipped": <why>}`` when none was (the kill switch is off, the endpoint
        is gone or turned off, or it was already checked after this job was queued).

    Raises:
        NonRetryableJobError: The payload has no tenant or endpoint.
    """
    from .config import settings
    from .database import db as default_db

    payload = context.payload or {}
    tenant_id = str(payload.get("tenant_id") or "")
    endpoint_id = str(payload.get("endpoint_id") or "")
    if not tenant_id or not endpoint_id:
        raise NonRetryableJobError("mcp.health_check payload is missing tenant_id or endpoint_id")
    db = context.db or default_db
    if not settings.mcp_health_enabled:
        return {"endpoint_id": endpoint_id, "skipped": "disabled"}
    endpoint = await asyncio.to_thread(db.get_mcp_endpoint, tenant_id, endpoint_id)
    if endpoint is None or not endpoint.get("enabled", True):
        return {"endpoint_id": endpoint_id, "skipped": "endpoint_gone"}
    if await asyncio.to_thread(_checked_since, db, endpoint_id, _parse_time(payload.get("queued_at"))):
        return {"endpoint_id": endpoint_id, "skipped": "already_checked"}

    timeout_seconds = float(max(1, int(settings.mcp_health_timeout_seconds)))
    result = await probe_endpoint(endpoint, timeout_seconds)
    await asyncio.to_thread(
        db.record_mcp_health_check,
        endpoint_id,
        status=result.status,
        latency_ms=result.latency_ms,
        error_code=result.error_code,
    )
    return {
        "endpoint_id": endpoint_id,
        "status": result.status,
        "latency_ms": result.latency_ms,
        "error_code": result.error_code,
    }


async def run_queued_health_checks(db: Any = None) -> int:
    """Test hook: claim the queued ``mcp.health_check`` jobs and run each here, as a worker would.

    Args:
        db: The handle put on each :class:`JobContext`.

    Returns:
        How many checks were recorded.
    """
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    claimed_jobs = await asyncio.to_thread(
        queue.claim, "inline-mcp-health", [MCP_HEALTH_CHECK], limit=1000, per_tenant=1000
    )
    recorded = 0
    for claimed in claimed_jobs:
        context = JobContext(
            job_id=claimed.id,
            kind=MCP_HEALTH_CHECK.name,
            tenant_id=claimed.job.tenant_id,
            attempt=claimed.attempt,
            payload=dict(claimed.job.payload or {}),
            db=db,
        )
        try:
            result = await run_mcp_health_check_job(context)
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            queue.fail(claimed, truncate_error(exc), retryable=False)
            continue
        queue.complete(claimed, result)
        recorded += 1 if "status" in result else 0
    return recorded


def health_check_handlers() -> List[JobHandler]:
    """The health-check family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``mcp.health_check`` on the worker's event loop, at most ``APIOME_MCP_HEALTH_MAX_CONCURRENCY``
        per worker, stopped and failed at ``APIOME_MCP_HEALTH_TIMEOUT`` plus
        :data:`TIME_LIMIT_MARGIN_SECONDS`.
    """
    from .config import settings

    timeout = max(1, int(settings.mcp_health_timeout_seconds))
    return [
        JobHandler(
            MCP_HEALTH_CHECK,
            run_mcp_health_check_job,
            time_limit_seconds=float(timeout + TIME_LIMIT_MARGIN_SECONDS),
            on_limit=ON_LIMIT_FAIL,
            max_running=max(1, int(settings.mcp_health_max_concurrency)),
        )
    ]
