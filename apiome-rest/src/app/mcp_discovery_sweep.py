"""Periodic MCP endpoint re-discovery sweep — cadence-driven, enqueue only (MCAT-5.1/5.2, JOB-1.19).

The MCP catalog's manual discovery (MCAT-3.2) re-handshakes a single endpoint on demand. This module
is the *periodic* counterpart: the scheduled job ``sweep.mcp_discovery`` (:mod:`app.scheduled_jobs`)
that, on every tick, asks the database for the endpoints whose discovery cadence has elapsed and
queues a fresh discovery for each.

Due-selection (:meth:`Database.list_due_mcp_endpoints`) does all the policy work: it returns
only live (``deleted_at IS NULL``), enabled endpoints whose ``last_discovered_at`` is older than
their effective cadence — the per-endpoint ``discovery_cadence_seconds`` override, or the global
``mcp_discovery_default_cadence_seconds`` when the endpoint has none. Endpoints are returned
oldest-first so attention is spread fairly and a never-discovered endpoint is picked up promptly.

Each due endpoint goes through the *same* path the manual route uses: the tick calls
:func:`app.mcp_discovery_jobs.submit_discovery` with ``trigger='sweep'``, which writes the
``mcp_discovery_jobs`` row and submits its ``mcp.discovery`` job; a worker runs the discovery →
diff → version pipeline. A re-discovery whose surface fingerprint is unchanged creates no new
version, and a changed surface produces exactly one. Enqueue de-duplication (per-endpoint advisory
lock + active-state check, and the job keyed by the row id) keeps a still-queued or running
discovery from being started twice.

**Bounds (MCAT-5.2).** Until JOB-1.19 (#8002) a tick ran its discoveries itself and awaited them.
It now only queues them, so the bounds moved to the job kind: at most
``mcp_discovery_max_concurrency`` discoveries run at once in one worker, and each is bounded by
``mcp_discovery_endpoint_timeout_seconds`` (an overrun is recorded as a ``budget_exceeded``
failure). A tick also queues at most ``mcp_discovery_max_per_tick`` endpoints.

The global ``mcp_discovery_enabled`` kill switch short-circuits the whole tick: when disabled the
sweep selects nothing and queues nothing, so operators can halt all auto-discovery for incident
response without touching per-endpoint state. Manual discovery (MCAT-3.2) does not run through this
sweep and is unaffected.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from .mcp_discovery_jobs import submit_discovery

_logger = logging.getLogger(__name__)

#: How long sweep run rows are kept (#3676). At the default 60s tick this is about 43,000 rows;
#: older runs are pruned as each new one is recorded. Their jobs are kept (the link is SET NULL).
SWEEP_RUN_RETENTION_DAYS = 30


def process_mcp_discovery_sweep(db: Any) -> int:
    """Run one re-discovery sweep tick: queue a discovery for every due endpoint (MCAT-5.1).

    Selects the endpoints due for re-discovery (cadence elapsed; disabled/deleted excluded) and
    submits a ``trigger='sweep'`` discovery for each, coalescing onto an already-active one where it
    exists. A worker runs each queued ``mcp.discovery`` job. One endpoint failing to queue never
    aborts the rest of the tick.

    The global ``mcp_discovery_enabled`` kill switch halts the tick entirely (returns 0 without
    selecting or queuing anything).

    **Observability (MCAT-5.4, #3676).** Every tick — including a halted one and one with nothing
    due — is recorded as an ``mcp_discovery_sweep_runs`` row with its timing, bounds and tick
    counters (due, dispatched, coalesced, enqueue failures), and each row it creates is linked to
    that run, so the run's outcome counts (changed / unchanged / failed / in flight) are read from
    the discovery rows themselves (:meth:`Database.list_mcp_discovery_sweep_runs`). Recording is
    best-effort: a failure to write the run row is logged and never stops discovery. A tick that
    raises is recorded as ``failed`` before the error propagates.

    Args:
        db: Database handle for this tick (due-selection and the run row).

    Returns:
        The number of endpoints for which a *new* discovery was queued this tick (0 when the kill
        switch is disabled or nothing was due). De-duplicated endpoints are excluded.
    """
    from .config import settings

    if not settings.mcp_discovery_enabled:
        # Global kill switch (MCAT-5.1): halt all periodic discovery for this tick.
        _logger.info(
            "mcp discovery sweep halted: APIOME_MCP_DISCOVERY_ENABLED is disabled"
        )
        run_id = _start_run(db, max_concurrency=None, timeout_seconds=None)
        _finish_run(db, run_id, status="halted")
        return 0

    max_concurrency = max(1, int(settings.mcp_discovery_max_concurrency))
    timeout_seconds = int(settings.mcp_discovery_endpoint_timeout_seconds)
    run_id = _start_run(db, max_concurrency=max_concurrency, timeout_seconds=timeout_seconds)
    tally = _TickTally()
    try:
        _run_tick(db, run_id, tally, settings)
    except BaseException:
        _finish_run(db, run_id, status="failed", tally=tally)
        raise
    _finish_run(db, run_id, status="completed", tally=tally)
    return tally.dispatched


class _TickTally:
    """The counters one tick accumulates and records on its run row."""

    def __init__(self) -> None:
        self.due = 0
        self.dispatched = 0
        self.deduplicated = 0
        self.enqueue_failed = 0


def _run_tick(db: Any, run_id: Optional[str], tally: _TickTally, settings: Any) -> None:
    """Select and queue one tick's due endpoints, counting into ``tally``.

    Args:
        db: Database handle for the due-selection read.
        run_id: The tick's run row, linked onto every discovery row it creates (``None`` when the
            run row could not be written; the rows are then simply unlinked).
        tally: Receives the tick counters.
        settings: The application settings.
    """
    due = db.list_due_mcp_endpoints(
        default_cadence_seconds=int(settings.mcp_discovery_default_cadence_seconds),
        limit=max(1, int(settings.mcp_discovery_max_per_tick)),
    )
    tally.due = len(due)
    for endpoint in due:
        endpoint_id = str(endpoint["id"])
        try:
            submission = submit_discovery(
                str(endpoint["tenant_id"]), endpoint, trigger="sweep", sweep_run_id=run_id
            )
        except Exception:
            # A single endpoint's enqueue failure (e.g. transient DB error) must not abort the
            # sweep for the remaining due endpoints.
            tally.enqueue_failed += 1
            _logger.exception("mcp discovery sweep enqueue failed endpoint_id=%s", endpoint_id)
            continue
        if submission.deduplicated:
            tally.deduplicated += 1
        else:
            tally.dispatched += 1
    if tally.dispatched:
        _logger.info(
            "mcp discovery sweep queued %d discovery job(s) over %d due endpoint(s)",
            tally.dispatched,
            tally.due,
        )


def _start_run(
    db: Any, *, max_concurrency: Optional[int], timeout_seconds: Optional[int]
) -> Optional[str]:
    """Record a tick's start (best-effort) and return its run id, or ``None`` if it failed.

    Args:
        db: Database handle for the write.
        max_concurrency: The per-worker discovery cap in force (``None`` when halted).
        timeout_seconds: The per-endpoint timeout in force (``None`` when halted).

    Returns:
        The new run's id, or ``None`` when the row could not be written.
    """
    try:
        row = db.start_mcp_discovery_sweep_run(
            max_concurrency=max_concurrency,
            endpoint_timeout_seconds=timeout_seconds,
            retention_days=SWEEP_RUN_RETENTION_DAYS,
        )
        return str(row["id"])
    except Exception:
        _logger.exception("mcp discovery sweep could not record its run")
        return None


def _finish_run(
    db: Any,
    run_id: Optional[str],
    *,
    status: str,
    tally: Optional[_TickTally] = None,
) -> None:
    """Record how a tick ended (best-effort; a no-op when its start was not recorded).

    Args:
        db: Database handle for the write.
        run_id: The run from :func:`_start_run`, or ``None``.
        status: ``completed``, ``halted`` or ``failed``.
        tally: The tick counters; ``None`` records zeros (a halted tick).
    """
    if run_id is None:
        return
    tally = tally or _TickTally()
    try:
        db.finish_mcp_discovery_sweep_run(
            run_id,
            status=status,
            due_count=tally.due,
            dispatched_count=tally.dispatched,
            deduplicated_count=tally.deduplicated,
            enqueue_failed_count=tally.enqueue_failed,
        )
    except Exception:
        _logger.exception("mcp discovery sweep could not record the end of run %s", run_id)
