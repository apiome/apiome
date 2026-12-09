"""The worker's queue drains (JOB-1.4, #7902).

Five of the old startup sweeps never decided what was due — they claimed rows from a queue table
that already existed and did the work. Those are not scheduled jobs: each is a **worker loop** that
wakes on a short pause and drains its own queue. They moved here from ``app.main`` unchanged; the
``worker`` role (and ``all``) starts them (:mod:`app.background_tasks`).

* ``webhook_delivery`` — ``push_webhook_delivery_events`` and ``export_webhook_delivery_runs``,
  every 15 s;
* ``repository_file_scan`` — ``tenant_repository_file_scan_jobs``, every 5 s;
* ``mcp_discovery`` — ``mcp_discovery_jobs`` and the endpoints due for a discovery, every
  ``APIOME_MCP_DISCOVERY_MIN_INTERVAL``;
* ``sdk_regen`` — ``sdk_regen_jobs``, every ``APIOME_SDK_REGEN_INTERVAL``;
* ``export_auto`` — ``export_auto_runs``, every ``APIOME_EXPORT_AUTO_INTERVAL``.

Every queue is claimed with ``FOR UPDATE SKIP LOCKED``, so any number of workers share it. Each
queue's rows become jobs of the shared job table when its engine moves (JOB-1.6, #7904).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Coroutine, Dict

from .config import settings
from .sweep_runtime import async_sweep_tick, sweep_database, sweep_tick

__all__ = [
    "WORKER_LOOPS",
    "export_auto_loop",
    "mcp_discovery_loop",
    "repository_file_scan_loop",
    "sdk_regen_loop",
    "webhook_delivery_loop",
    "worker_loop_factories",
]

log = logging.getLogger(__name__)

#: Pause between webhook delivery drains.
WEBHOOK_DELIVERY_PAUSE_SECONDS = 15
#: Pause between repository file scan claims.
REPOSITORY_FILE_SCAN_PAUSE_SECONDS = 5


async def webhook_delivery_loop() -> None:
    """Deliver due push webhooks and export webhooks.

    Each queue is claimed in batches and delivered on a bounded worker pool until it is empty or
    ``APIOME_WEBHOOK_DELIVERY_TICK_SECONDS`` pass (DBP-1.18, #7201); the loop then pauses 15 s.
    Export webhook deliveries (MFX-38.2) retry on the same pass and back-off; a fault in one queue
    never starves the other.
    """
    # One handle for every pass: its connection is reused, not reopened (DBP-1.2).
    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(WEBHOOK_DELIVERY_PAUSE_SECONDS)
        try:

            def _run() -> int:
                from .export_webhook_delivery_pipeline import process_due_export_webhook_deliveries
                from .push_webhook_delivery import process_due_push_webhook_deliveries

                with sweep_tick(sweep_db) as thread_db:
                    made = process_due_push_webhook_deliveries(thread_db)
                    try:
                        made += process_due_export_webhook_deliveries(thread_db)
                    except Exception:
                        log.exception("export webhook delivery sweep")
                    return made

            await asyncio.to_thread(_run)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("push webhook delivery sweep")


async def repository_file_scan_loop() -> None:
    """Claim and run the next repository file scan job, every 5 s."""
    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(REPOSITORY_FILE_SCAN_PAUSE_SECONDS)
        try:

            def _run() -> int:
                from .repository_file_scan import process_next_repository_file_scan_job

                with sweep_tick(sweep_db) as thread_db:
                    return process_next_repository_file_scan_job(thread_db)

            await asyncio.to_thread(_run)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("repository file scan sweep")


async def mcp_discovery_loop() -> None:
    """Re-discover MCP catalog endpoints on their cadence (MCAT-5.1/5.2).

    Wakes on ``APIOME_MCP_DISCOVERY_MIN_INTERVAL`` (default 60 s); due-selection in
    ``list_due_mcp_endpoints`` decides which endpoints run, so an endpoint is never re-discovered
    more often than its own cadence allows. The discovery pipeline is natively async, so the pass
    runs on the event loop and pushes only its blocking database writes to worker threads. A pass
    runs the due endpoints under a concurrency cap and a per-endpoint timeout and awaits them, so
    it can outlast the pause; the next pass starts after it drains (enqueue dedup prevents a
    double run).
    """
    tick_seconds = max(1, int(settings.mcp_discovery_min_interval_seconds))
    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(tick_seconds)
        try:
            from .mcp_discovery_sweep import process_mcp_discovery_sweep

            # The due-selection read runs on a dedicated connection so it never contends with
            # anything else; the dispatched discovery runs use the engine's own handle.
            async with async_sweep_tick(sweep_db) as thread_db:
                await process_mcp_discovery_sweep(thread_db)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("mcp discovery sweep")


async def sdk_regen_loop(apiome_version: str = "") -> None:
    """Regenerate and deliver subscribed SDKs after each publish (SDK-4.3, #4497).

    Wakes on ``APIOME_SDK_REGEN_INTERVAL`` (default 30 s). Each pass dead-letters jobs whose worker
    outlived ``APIOME_SDK_REGEN_LEASE_SECONDS``, then claims and runs at most
    ``APIOME_SDK_REGEN_BATCH_SIZE`` due jobs — each a registry publish and/or a pull request.
    ``APIOME_SDK_REGEN_ENABLED=false`` halts it.

    Args:
        apiome_version: The REST application's version, stamped on what the SDKs record.
    """
    tick_seconds = max(1, int(settings.sdk_regen_interval_seconds))
    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(tick_seconds)
        try:

            def _run() -> int:
                from .sdk_regen_worker import process_sdk_regen_sweep

                with sweep_tick(sweep_db) as thread_db:
                    return process_sdk_regen_sweep(thread_db, apiome_version=apiome_version)

            await asyncio.to_thread(_run)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("sdk regen sweep")


async def export_auto_loop() -> None:
    """Run the auto-exports that version publishes queue (MFX-39.4, #4336).

    Wakes on ``APIOME_EXPORT_AUTO_INTERVAL`` (default 30 s). It runs on the event loop: each run
    schedules an export job on this process's export engine and awaits it, then halts or delivers;
    database calls go through ``asyncio.to_thread``. ``APIOME_EXPORT_AUTO_ENABLED=false`` halts it.
    """
    from .database import db

    tick_seconds = max(1, int(settings.export_auto_interval_seconds))
    while True:
        await asyncio.sleep(tick_seconds)
        try:
            from .export_auto_worker import process_auto_export_sweep

            await process_auto_export_sweep(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("export auto sweep")


def worker_loop_factories(apiome_version: str = "") -> Dict[str, Callable[[], Coroutine[Any, Any, None]]]:
    """The worker loops by task name, as coroutine factories.

    Args:
        apiome_version: Passed to :func:`sdk_regen_loop`.

    Returns:
        ``{name: factory}`` for the five loops, in start order.
    """
    return {
        "webhook_delivery": webhook_delivery_loop,
        "repository_file_scan": repository_file_scan_loop,
        "mcp_discovery": mcp_discovery_loop,
        "sdk_regen": lambda: sdk_regen_loop(apiome_version),
        "export_auto": export_auto_loop,
    }


#: Names of the worker loops, in start order.
WORKER_LOOPS = tuple(worker_loop_factories())
