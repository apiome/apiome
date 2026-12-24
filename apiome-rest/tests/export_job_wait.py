"""Waits for an export job to be finished *and saved*, for the tests that run the engine in-process.

The engine marks its in-memory record finished a moment before it mirrors that snapshot to the shared
``async_job`` row, which is what a download reads. In production only the worker's child holds the
record, so every caller reads the row. A test holds both, and on a loaded runner it could see
"completed" and then be refused the download with 409, "in state 'running'" (REL-2, #8082).
"""

import asyncio
import time
from typing import Any

from app.export_job_engine import _fetch_shared_job, get_export_job_status
from tests.time_budget import budget

TERMINAL_STATES = ("completed", "failed", "canceled")


async def wait_until_saved(tenant_slug: str, job_id: str) -> Any:
    """Poll until the job is terminal and its shared row says so too.

    Bounded by time, not by a number of polls. A test that replaces the shared store has no row, or
    one that never settles; the job's own status is then returned after a short wait.

    Args:
        tenant_slug: The job's tenant.
        job_id: The job.

    Returns:
        The job's terminal ``ExportJobStatus``.

    Raises:
        AssertionError: The job didn't reach a terminal state in time.
    """
    deadline = time.monotonic() + budget(30.0)
    while time.monotonic() < deadline:
        status = await get_export_job_status(tenant_slug, job_id)
        if status.state in TERMINAL_STATES:
            break
        await asyncio.sleep(0.01)
    else:
        raise AssertionError("export job did not reach a terminal state")

    deadline = time.monotonic() + budget(5.0)
    while time.monotonic() < deadline:
        row = await _fetch_shared_job(tenant_slug, job_id)
        if row is None or row["status"].get("state") == status.state:
            break
        await asyncio.sleep(0.01)
    return status
