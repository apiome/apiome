"""Run one job in a child process of its own (JOB-1.5, #7903).

CPU-heavy job kinds (parse, convert, lint, export) run in a child process, not a thread: the work
does not hold the worker's interpreter, and the runner can stop it — at the kind's time limit, over
its memory limit, on a cancel request or when the lease is lost.

One job, one child. The child is started with ``spawn`` (a fresh interpreter: no inherited
connections, locks or threads), imports the handler by its ``"package.module:function"`` name,
calls it with ``(payload, info)`` and sends back one message: the small JSON result or the error.
It opens its own database connections if the handler needs any; they are not part of the worker's
connection budget. A child whose worker disappears exits by itself.

The runner uses :class:`ChildJob`:

* :meth:`ChildJob.run` blocks until the child ends, so call it on a worker thread;
* :meth:`ChildJob.kill` (any thread) asks the child to stop — ``SIGTERM``, then ``SIGKILL`` after
  the kill grace;
* :meth:`ChildJob.rss_mb` reads the child's resident memory for the memory guard.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from .job_contract import truncate_error
from .job_handlers import NonRetryableJobError, job_result, resolve_handler

__all__ = [
    "CHILD_CRASHED",
    "CHILD_ERROR",
    "CHILD_KILLED",
    "CHILD_OK",
    "ChildJob",
    "ChildResult",
    "child_main",
    "child_rss_mb",
]

log = logging.getLogger(__name__)

#: The handler returned.
CHILD_OK = "ok"
#: The handler raised.
CHILD_ERROR = "error"
#: The child ended without an answer (a crash, or the operating system killed it).
CHILD_CRASHED = "crashed"
#: The runner killed the child.
CHILD_KILLED = "killed"

_MIB = 1024 * 1024
#: How often a child checks that its worker is still there, in seconds.
_PARENT_CHECK_SECONDS = 2.0


@dataclass(frozen=True)
class ChildResult:
    """How a child ended.

    Attributes:
        status: :data:`CHILD_OK`, :data:`CHILD_ERROR`, :data:`CHILD_CRASHED` or :data:`CHILD_KILLED`.
        value: The job's small JSON result when the handler returned one.
        error: The handler's error, or what happened to the child.
        retryable: False when the handler raised :class:`~app.job_handlers.NonRetryableJobError`.
        exit_code: The child's exit code (negative: the signal that ended it).
    """

    status: str
    value: Optional[Dict[str, Any]] = None
    error: str = ""
    retryable: bool = True
    exit_code: Optional[int] = None


def child_rss_mb(pid: int) -> Optional[float]:
    """The resident memory of process ``pid`` in MiB.

    Reads ``/proc/<pid>/statm`` where there is one (Linux) and asks ``ps`` elsewhere. It may run a
    command, so call it on a worker thread.

    Args:
        pid: The process id.

    Returns:
        MiB, or ``None`` when it cannot be read (the process is gone, or the platform has neither).
    """
    try:
        with open(f"/proc/{int(pid)}/statm", encoding="ascii") as statm:
            pages = int(statm.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / _MIB
    except (OSError, ValueError, IndexError):
        pass
    try:
        out = subprocess.run(  # noqa: S603 - fixed command, numeric argument
            ["ps", "-o", "rss=", "-p", str(int(pid))],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return int(out.stdout.strip()) / 1024.0
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _exit_when_parent_is_gone(parent_pid: int) -> None:
    """Child side: end the process once its worker is no longer its parent.

    A worker that is killed cannot stop its children; without this a child would finish work whose
    lease another worker has already taken over.
    """
    while True:
        time.sleep(_PARENT_CHECK_SECONDS)
        if os.getppid() != parent_pid:
            os._exit(1)


def _setup_child_logging(info: Mapping[str, Any], options: Mapping[str, Any]) -> None:
    """Child side: log like the worker does, with the job's fields on every line."""
    from .logging_config import bind_contextvars, configure_logging

    configure_logging(
        log_level=int(options.get("log_level", logging.INFO)),
        json_output=bool(options.get("log_json", True)),
    )
    bind_contextvars(
        job_id=info.get("job_id"),
        kind=info.get("kind"),
        tenant_id=info.get("tenant_id"),
        attempt=info.get("attempt"),
    )


def child_main(
    conn: Any,
    handler_path: str,
    payload: Dict[str, Any],
    info: Dict[str, Any],
    options: Dict[str, Any],
) -> None:
    """The child's entry point: run the handler and send one message back.

    Args:
        conn: The pipe's sending end.
        handler_path: ``"package.module:function"``.
        payload: The job's payload.
        info: The job's identity (:meth:`app.job_handlers.JobContext.info`).
        options: ``parent_pid``, ``log_level`` and ``log_json``.

    The message is ``("ok", result)`` or ``("error", text, retryable)``.
    """
    parent_pid = int(options.get("parent_pid") or 0)
    if parent_pid:
        threading.Thread(target=_exit_when_parent_is_gone, args=(parent_pid,), daemon=True).start()
    try:
        _setup_child_logging(info, options)
    except Exception:  # noqa: BLE001 - logging must never cost the job
        pass
    try:
        value = resolve_handler(handler_path)(payload, info)
        message: Any = (CHILD_OK, job_result(value))
    except NonRetryableJobError as exc:
        message = (CHILD_ERROR, truncate_error(exc), False)
    except BaseException as exc:  # noqa: BLE001 - every failure is the job's failure
        log.exception("job handler failed")
        message = (CHILD_ERROR, truncate_error(f"{type(exc).__name__}: {exc}"), True)
    try:
        conn.send(message)
    finally:
        conn.close()


class ChildJob:
    """One job's child process.

    Args:
        handler_path: ``"package.module:function"``.
        payload: The job's payload.
        info: The job's identity (:meth:`app.job_handlers.JobContext.info`).
        kill_grace_seconds: Seconds between ``SIGTERM`` and ``SIGKILL`` when the child is killed.
        log_level: The child's log level (the worker's).
        log_json: Whether the child logs JSON lines (as the worker does).
    """

    def __init__(
        self,
        handler_path: str,
        payload: Mapping[str, Any],
        info: Mapping[str, Any],
        *,
        kill_grace_seconds: float = 5.0,
        log_level: int = logging.INFO,
        log_json: bool = True,
    ) -> None:
        self._handler_path = handler_path
        self._payload = dict(payload)
        self._info = dict(info)
        self._grace = max(0.0, float(kill_grace_seconds))
        self._options = {"parent_pid": os.getpid(), "log_level": int(log_level), "log_json": bool(log_json)}
        self._lock = threading.Lock()
        self._process: Any = None
        self._killed = False

    @property
    def pid(self) -> Optional[int]:
        """The child's process id, once it has started."""
        process = self._process
        return None if process is None else process.pid

    @property
    def killed(self) -> bool:
        """Whether :meth:`kill` was called."""
        return self._killed

    def rss_mb(self) -> Optional[float]:
        """The child's resident memory in MiB, or ``None`` when it is not running or unreadable."""
        process = self._process
        if process is None or process.pid is None or not process.is_alive():
            return None
        return child_rss_mb(process.pid)

    def kill(self) -> None:
        """Stop the child: ``SIGTERM`` now, ``SIGKILL`` after the kill grace. Safe from any thread."""
        with self._lock:
            self._killed = True
            process = self._process
        if process is None or not process.is_alive():
            return
        try:
            process.terminate()
        except OSError:
            return
        timer = threading.Timer(self._grace, self._kill_hard, args=(process,))
        timer.daemon = True
        timer.start()

    @staticmethod
    def _kill_hard(process: Any) -> None:
        """``SIGKILL`` a child that ignored ``SIGTERM``."""
        try:
            if process.is_alive():
                process.kill()
        except (OSError, ValueError):
            pass

    def run(self) -> ChildResult:
        """Start the child and wait for it to end. Blocks; call it on a worker thread.

        Returns:
            How the child ended. A child killed with :meth:`kill` is :data:`CHILD_KILLED` even if
            its answer arrived first.
        """
        context = multiprocessing.get_context("spawn")
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(
            target=child_main,
            args=(sender, self._handler_path, self._payload, self._info, self._options),
            name=f"apiome-job:{self._info.get('kind', '')}",
            daemon=True,
        )
        with self._lock:
            if self._killed:
                receiver.close()
                sender.close()
                return ChildResult(CHILD_KILLED, error="stopped before it started")
            process.start()
            self._process = process
        sender.close()
        message: Any = None
        try:
            message = receiver.recv()
        except (EOFError, OSError):
            message = None
        finally:
            receiver.close()
        process.join(self._grace + 1.0)
        if process.is_alive():
            self._kill_hard(process)
            process.join(5.0)
        exit_code = process.exitcode
        if self._killed:
            return ChildResult(CHILD_KILLED, error="stopped by the worker", exit_code=exit_code)
        if isinstance(message, tuple) and message and message[0] == CHILD_OK:
            return ChildResult(CHILD_OK, value=message[1], exit_code=exit_code)
        if isinstance(message, tuple) and len(message) == 3 and message[0] == CHILD_ERROR:
            return ChildResult(CHILD_ERROR, error=str(message[1]), retryable=bool(message[2]), exit_code=exit_code)
        return ChildResult(
            CHILD_CRASHED,
            error=f"the job's process ended without a result (exit code {exit_code})",
            exit_code=exit_code,
        )
