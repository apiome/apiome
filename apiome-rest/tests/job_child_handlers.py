"""Handlers the child-process tests run by name (``tests.job_child_handlers:<function>``).

A ``process`` handler takes ``(payload, info)`` and returns the job's small JSON result. These are
imported inside a spawned child, so they must stay importable without the test session.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict

from app.job_handlers import NonRetryableJobError


def double(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Return twice the payload's ``n``, with the job's identity and the child's pid."""
    return {"doubled": int(payload["n"]) * 2, "kind": info["kind"], "attempt": info["attempt"], "pid": os.getpid()}


def explode(payload: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Raise an ordinary error."""
    raise RuntimeError("the document would not parse")


def refuse(payload: Dict[str, Any], info: Dict[str, Any]) -> None:
    """Raise an error another attempt cannot fix."""
    raise NonRetryableJobError("the payload names no document")


def crash(payload: Dict[str, Any], info: Dict[str, Any]) -> None:
    """End the process without an answer, as a segfault or the OOM killer would."""
    os._exit(int(payload.get("code", 3)))


def sleep(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Sleep ``seconds`` (default 60): work that must be stopped from outside."""
    time.sleep(float(payload.get("seconds", 60)))
    return {"slept": True}


def import_spec(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Run the real ``import.spec`` handler, with the importer and the stores it reads faked.

    ``payload["ends"]`` says how the importer ends: ``clean``, ``warned``, ``refused`` or ``crash``.
    ``payload["row"]`` is the poll payload an earlier run left, if any.
    """
    from app import job_submit, spec_import_engine
    from app.database import db
    from app.spec_import_jobs import run_spec_import_job

    async def importer(job: Dict[str, Any]) -> Dict[str, Any]:
        ends = payload["ends"]
        if ends == "crash":
            os._exit(3)
        if ends == "refused":
            return {"ok": False, "error": "document does not parse"}
        status = {"job_id": job["rest_job_id"], "state": "completed", "percent": 100}
        return {"ok": True, "status": {**status, "warnings": ["No servers."] if ends == "warned" else []}}

    row = payload.get("row")
    db.get_async_job = lambda *_a, **_k: row and {"state": row["state"], "status": row}
    db.upsert_async_job = lambda **_k: None
    db.async_job_cancel_requested = lambda *_a: False
    job_submit.load_job_document = lambda *_a, **_k: b""
    spec_import_engine._worker_runner = importer
    return run_spec_import_job(payload, info)


def log_fields(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Return the log fields bound in the child."""
    from structlog.contextvars import get_contextvars

    return dict(get_contextvars())
