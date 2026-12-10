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


def log_fields(payload: Dict[str, Any], info: Dict[str, Any]) -> Dict[str, Any]:
    """Return the log fields bound in the child."""
    from structlog.contextvars import get_contextvars

    return dict(get_contextvars())
