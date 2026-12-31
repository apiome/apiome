"""Run apiome-rest as a ``worker`` or ``scheduler``: background work plus a health port (JOB-1.3).

A background role serves no REST application. It starts the sweeps its role owns (see
:mod:`app.process_role`) by running the same startup as the API — database, key checks, toolchain
self-check, document store — and serves only a small health and metrics app on
``APIOME_ROLE_HEALTH_PORT`` (default ``8001``), which is never published:

* ``GET /livez`` — the process is up (no database call).
* ``GET /readyz`` and ``GET /health`` — the database answers (``503`` otherwise); the same probes
  the API serves.
* ``GET /metrics`` — the process's metrics in the Prometheus format, which the private metrics
  database reads (OPS-1.2, #8173; :mod:`app.prometheus_metrics`): database pool, import and export,
  a worker's jobs and slots by pool, a scheduler's passes and, from the active scheduler, the job
  queue.
* ``GET /status`` — the same state as JSON for a person: the role, uptime, the background tasks it
  started and the ticks at work now; a scheduler adds whether it is the active one
  (``scheduler.leader``) and what it enqueued, a worker the jobs it is running and has finished,
  its pools and whether its wake-up connection is listening (``runner``). It was ``/metrics``
  before OPS-1.2.

The health app's lifespan wraps :func:`app.main.startup_event` and :func:`app.main.shutdown_event`,
so on ``SIGTERM`` uvicorn stops the health port, the sweep loops are cancelled, ticks already at
work get ``APIOME_SHUTDOWN_GRACE_SECONDS`` to finish, and the connections close.

Workers and the scheduler talk only to PostgreSQL and object storage. Nothing calls them over REST.
"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response

from .config import settings
from .process_role import BACKGROUND_ROLES, current_role, started_tasks
from .sweep_runtime import running_ticks

__all__ = ["build_role_app", "metrics_payload", "run_background_role"]


def metrics_payload(role: str, started_at: float) -> Dict[str, Any]:
    """What ``GET /status`` reports for a background role.

    Args:
        role: The role this process runs as.
        started_at: ``time.monotonic()`` when the process started.

    Returns:
        ``role``, ``uptime_seconds``, ``background_tasks`` (names, start order),
        ``background_task_count``, ``running_ticks`` and ``db_pool_max_in_use``; plus
        ``scheduler`` (:func:`app.job_scheduler.scheduler_status`) when the process runs the
        scheduler and ``runner`` (:func:`app.job_runner.runner_status`) when it runs jobs.
    """
    tasks = started_tasks()
    extra: Dict[str, Any] = {}
    if "job_scheduler" in tasks:
        from .job_scheduler import scheduler_status

        extra["scheduler"] = scheduler_status()
    if "job_runner" in tasks:
        from .job_runner import runner_status

        extra["runner"] = runner_status()
    return {
        **extra,
        "role": role,
        "uptime_seconds": round(max(0.0, time.monotonic() - started_at), 3),
        "background_tasks": tasks,
        "background_task_count": len(tasks),
        "running_ticks": running_ticks(),
        "db_pool_max_in_use": int(settings.db_pool_max_in_use),
    }


def build_role_app(role: str, *, run_lifespan: bool = True) -> FastAPI:
    """The health and metrics app a ``worker`` or ``scheduler`` serves.

    Args:
        role: ``worker`` or ``scheduler``.
        run_lifespan: Start and stop the background work with the app (``False`` in tests that
            only call the endpoints).

    Returns:
        A FastAPI app with ``/livez``, ``/readyz``, ``/health``, ``/metrics`` and ``/status`` and no
        other route.

    Raises:
        ValueError: ``role`` is not a background role.
    """
    if role not in BACKGROUND_ROLES:
        raise ValueError(f"not a background role: {role!r} (expected worker or scheduler)")
    started_at = time.monotonic()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not run_lifespan:
            yield
            return
        # Imported here: building app.main is the API's whole import graph, which the endpoint
        # tests do not need. The REST app object is built but never served.
        from . import main

        await main.startup_event()
        try:
            yield
        finally:
            await main.shutdown_event()

    from .ops_routes import health_router

    role_app = FastAPI(
        title=f"apiome-rest {role}",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    # /livez, /readyz and /health: the API's own probes, so orchestration checks every role alike.
    role_app.include_router(health_router)

    @role_app.get("/metrics")
    def role_metrics() -> Response:
        """The process's metrics in the Prometheus format, for the metrics database (no tenants)."""
        from .prometheus_metrics import CONTENT_TYPE, render, role_registry

        return Response(content=render(role_registry), media_type=CONTENT_TYPE)

    @role_app.get("/status")
    def role_status() -> JSONResponse:
        """The role, uptime, started background tasks and ticks at work (no secrets, no tenants)."""
        return JSONResponse(content=metrics_payload(role, started_at))

    return role_app


def run_background_role(role: str) -> None:
    """Serve a background role until the process is told to stop (blocks).

    Args:
        role: ``worker`` or ``scheduler``.
    """
    import uvicorn

    settings.role = role  # type: ignore[assignment]
    uvicorn.run(
        build_role_app(role),
        host=settings.host,
        port=int(settings.role_health_port),
        # The lifespan's shutdown waits up to shutdown_grace_seconds for running ticks.
        timeout_graceful_shutdown=max(1, int(settings.shutdown_grace_seconds)),
        access_log=False,
    )


if __name__ == "__main__":  # pragma: no cover - `python -m app.role_runner`
    run_background_role(current_role())
