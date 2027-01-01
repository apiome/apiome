"""The ``import.spec`` job kind: a specification import, run by the worker (JOB-1.6, #7904).

``POST /v1/tenants/{tenant}/imports`` (and the bulk import, conversion and URL-refresh callers of
:func:`app.spec_import_engine.schedule_spec_import`) no longer run the import in the API process.
They stash the document, enqueue one ``import.spec`` job and answer 202; the worker runs
:func:`run_spec_import_job` in a child process of its own, so:

* parsing, external tools, remote ``$ref`` fetches and database reads never run on the API's
  event loop (#7567) — nor on the worker's, which keeps heartbeating;
* a worker runs at most ``SPEC_IMPORT_MAX_CONCURRENT_WORKERS`` imports at once, and the pool's
  per-tenant share applies, so a bulk import of 50 documents queues instead of starting 50 node
  processes (#7548);
* the API keeps no import record in memory (#7547): the poll payload lives in
  ``apiome.async_job`` and the work in ``apiome.job``.

**The payload** (version 1) — ids and options only, the document by reference::

    {"tenant_slug", "tenant_id", "user_id", "metadata", "document": {"tenant_id", "sha256",
     "size_bytes"}, "filename", "content_type", "correlation_id", "bytes_in"}

**Running twice.** The import job id *is* the queue job id, and the poll payload is the record of
what happened:

* a second run of an import that already ended (the worker died after the work was done, before
  the outcome was recorded) does nothing and reports the recorded state;
* a second run of an import that had started (the worker was stopped mid-import and the job was
  handed back) is not repeated — an import writes projects and versions as it goes, and writing
  them twice is worse than asking again. It ends ``failed`` with a message that says so.

That is why the kind has one attempt: a crash fails the import, visibly, and the caller submits
it again.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
from typing import Any, Dict, Mapping

from .config import settings
from .job_contract import JobKind
from .job_handlers import ON_LIMIT_FAIL, JobHandler
from .outcome_metrics import IMPORT_JOB_KIND, count_import_job

__all__ = ["IMPORT_SPEC", "import_handlers", "run_spec_import_job"]

log = logging.getLogger(__name__)

#: A specification import. One attempt: see *Running twice* above.
IMPORT_SPEC = JobKind(IMPORT_JOB_KIND, max_attempts=1)

#: Exit code of a child stopped by ``SIGTERM`` (128 + 15).
_EXIT_TERMINATED = 143


def _stop_on_sigterm() -> None:
    """Child side: on ``SIGTERM`` stop the import's own subprocess, remove its document, then exit.

    The runner stops a child with ``SIGTERM`` (cancel request, time limit, lost lease, shutdown).
    Python's default would end this process and leave the ``tsx`` importer it started running.
    Only the main thread may install a signal handler; anywhere else this does nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        return

    def _terminate(_signum: int, _frame: Any) -> None:
        from .spec_import_engine import kill_import_subprocesses, remove_document_tempfiles

        kill_import_subprocesses()
        # ``os._exit`` skips the ``finally`` that removes the import's document tempfile.
        remove_document_tempfiles()
        os._exit(_EXIT_TERMINATED)

    signal.signal(signal.SIGTERM, _terminate)


def run_spec_import_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run one specification import to its end (a ``process`` handler).

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity; ``info["job_id"]`` is the import job id callers poll.

    Returns:
        ``{"state": <the import's final state>, "outcome": <how it ended, for the worker to count;
        ``None`` when cancelled>}`` — plus ``"replayed": True`` when the import had
        already ended and nothing was run, or ``"interrupted": True`` when an earlier run was cut
        short and this one recorded the failure instead of repeating it. An import that fails
        (a document that does not parse, a refused target) is a job that *succeeded* in finding
        that out: the failure is in the poll payload, for the caller.
    """
    from .spec_import_engine import run_import_job

    _stop_on_sigterm()
    return asyncio.run(run_import_job(str(info["job_id"]), dict(payload), watch_cancel=True))


def import_handlers() -> list[JobHandler]:
    """The import family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``import.spec`` in a child process, at most ``SPEC_IMPORT_MAX_CONCURRENT_WORKERS`` at once
        per worker, stopped and failed at ``SPEC_IMPORT_TIME_LIMIT_SECONDS`` (``0``: no limit).
    """
    limit = float(settings.spec_import_time_limit_seconds)
    return [
        JobHandler(
            IMPORT_SPEC,
            "app.spec_import_jobs:run_spec_import_job",
            time_limit_seconds=limit if limit > 0 else None,
            on_limit=ON_LIMIT_FAIL,
            max_running=int(settings.spec_import_max_concurrent_workers),
            on_end=count_import_job,
        )
    ]
