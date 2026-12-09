"""The worker's queue drains: each loop calls its drain and outlives a failing pass (JOB-1.4, #7902)."""

from __future__ import annotations

import asyncio
from typing import Any, List

import pytest

from app import worker_loops
from app.process_role import WORKER_SWEEPS


class Handle:
    """A database handle that only counts releases."""

    def __init__(self) -> None:
        self.released = 0

    def release_connections(self, this_thread_only: bool = False) -> int:
        self.released += 1
        return 0


@pytest.fixture
def fast(monkeypatch):
    """Loops that pause for a moment instead of seconds, on fake handles."""
    handles: List[Handle] = []

    def factory() -> Handle:
        handles.append(Handle())
        return handles[-1]

    monkeypatch.setattr(worker_loops, "sweep_database", factory)
    monkeypatch.setattr(worker_loops, "WEBHOOK_DELIVERY_PAUSE_SECONDS", 0.01)
    monkeypatch.setattr(worker_loops, "REPOSITORY_FILE_SCAN_PAUSE_SECONDS", 0.01)
    real_sleep = asyncio.sleep

    async def short_sleep(seconds: float, *a: Any, **k: Any) -> None:
        await real_sleep(min(float(seconds), 0.01))

    monkeypatch.setattr(worker_loops.asyncio, "sleep", short_sleep)
    return handles


def _run_for(loop_factory, seconds: float = 0.15) -> None:
    """Run a loop for a moment, then cancel it."""

    async def run() -> None:
        task = asyncio.create_task(loop_factory())
        for _ in range(int(seconds / 0.01)):
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())


def test_the_loops_are_the_five_drains_the_worker_owns():
    assert set(worker_loops.WORKER_LOOPS) == WORKER_SWEEPS
    assert set(worker_loops.worker_loop_factories("1.2.3")) == WORKER_SWEEPS


def test_webhook_delivery_drains_both_queues_and_survives_a_fault(fast, monkeypatch):
    calls: List[str] = []

    def push(db: Any) -> int:
        calls.append("push")
        return 1

    def export(db: Any) -> int:
        calls.append("export")
        raise RuntimeError("export queue fault")

    monkeypatch.setattr("app.push_webhook_delivery.process_due_push_webhook_deliveries", push)
    monkeypatch.setattr("app.export_webhook_delivery_pipeline.process_due_export_webhook_deliveries", export)
    _run_for(worker_loops.webhook_delivery_loop)
    assert calls[:4] == ["push", "export", "push", "export"]  # a fault in one never stops the loop
    assert fast[0].released >= 2


def test_repository_file_scan_claims_on_every_pass(fast, monkeypatch):
    calls: List[Any] = []

    def scan(db: Any) -> int:
        calls.append(db)
        if len(calls) == 1:
            raise RuntimeError("provider timeout")
        return 1

    monkeypatch.setattr("app.repository_file_scan.process_next_repository_file_scan_job", scan)
    _run_for(worker_loops.repository_file_scan_loop)
    assert len(calls) >= 2
    assert all(db is fast[0] for db in calls)  # one handle for every pass


def test_mcp_discovery_runs_on_the_event_loop(fast, monkeypatch):
    calls: List[Any] = []

    async def discover(db: Any) -> None:
        calls.append(db)

    monkeypatch.setattr("app.mcp_discovery_sweep.process_mcp_discovery_sweep", discover)
    _run_for(worker_loops.mcp_discovery_loop)
    assert len(calls) >= 2


def test_sdk_regen_passes_the_application_version(fast, monkeypatch):
    seen: List[str] = []

    def regen(db: Any, *, apiome_version: str) -> int:
        seen.append(apiome_version)
        return 0

    monkeypatch.setattr("app.sdk_regen_worker.process_sdk_regen_sweep", regen)
    _run_for(worker_loops.worker_loop_factories("9.8.7")["sdk_regen"])
    assert seen and set(seen) == {"9.8.7"}


def test_export_auto_uses_the_shared_handle(fast, monkeypatch):
    from app.database import db as shared

    seen: List[Any] = []

    async def auto(db: Any) -> None:
        seen.append(db)
        if len(seen) == 1:
            raise RuntimeError("engine busy")

    monkeypatch.setattr("app.export_auto_worker.process_auto_export_sweep", auto)
    _run_for(worker_loops.export_auto_loop)
    assert len(seen) >= 2 and all(db is shared for db in seen)
