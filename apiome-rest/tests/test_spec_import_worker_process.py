"""The importer subprocess is always ended and reaped (RCH-26, #7549).

:func:`app.spec_import_engine._run_subprocess_worker` is run against a small Python stand-in for
the ``tsx`` importer, named through ``SPEC_IMPORT_WORKER_ARGV``. Nothing here needs a database.
"""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from app import spec_import_engine as sie
from app.database import db
from app.models import SpecImportJobStatus

_JOB_ID = "job-7549"

#: Longest a test waits for the engine before calling it hung, in seconds.
_HANG_SECONDS = 15.0

#: How long the stand-in's grandchild waits before its "database write", in seconds.
_WRITE_AFTER_SECONDS = 3.0


def _use_importer(monkeypatch, script: str, *args: str) -> None:
    """Make ``script`` the importer the engine spawns."""
    argv = [sys.executable, "-c", textwrap.dedent(script), *args]
    monkeypatch.setenv("SPEC_IMPORT_WORKER_ARGV", json.dumps(argv))


def _run() -> dict:
    """Run the importer once, failing (not hanging) if the engine never returns."""

    async def _bounded() -> dict:
        return await asyncio.wait_for(
            sie._run_subprocess_worker({"rest_job_id": _JOB_ID}), timeout=_HANG_SECONDS
        )

    return asyncio.run(_bounded())


def _record(**fields) -> sie._JobRecord:
    return sie._JobRecord(
        tenant_slug="acme",
        job_id=_JOB_ID,
        state="running",
        status=SpecImportJobStatus(job_id=_JOB_ID, state="running", percent=10),
        **fields,
    )


@pytest.fixture(autouse=True)
def _no_job_left_behind():
    yield
    sie._jobs.pop(_JOB_ID, None)


# -- stdout the engine cannot use --------------------------------------------------------------


def test_a_line_that_is_not_json_does_not_deadlock_the_reap(monkeypatch):
    """The importer goes on to write more than the pipe and the reader's buffer hold.

    The reader buffers twice its line limit before it pauses the pipe, so the limit is lowered
    here: at the default 256 MiB it takes over 512 MiB of further output to block the importer.
    """
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "65536")
    _use_importer(
        monkeypatch,
        """
        import sys
        sys.stdin.read()
        print("yarn: something went wrong", flush=True)
        for _ in range(64):
            sys.stdout.write("x" * 65536 + "\\n")
        """,
    )

    result = _run()

    assert result["ok"] is False
    assert "not JSON" in result["error"] and "yarn: something went wrong" in result["error"]


def test_a_line_over_the_stream_limit_fails_instead_of_hanging(monkeypatch):
    monkeypatch.setenv("SPEC_IMPORT_WORKER_STREAM_LIMIT", "65536")
    _use_importer(
        monkeypatch,
        """
        import sys
        sys.stdin.read()
        sys.stdout.write("x" * (4 * 1024 * 1024) + "\\n")
        """,
    )

    with pytest.raises(ValueError, match="chunk"):
        _run()


def test_an_importer_that_finishes_is_read_to_the_end(monkeypatch):
    _use_importer(
        monkeypatch,
        """
        import json, sys
        sys.stdin.read()
        print(json.dumps({"ok": True, "status": {}}))
        """,
    )

    assert _run() == {"ok": True, "status": {}}


# -- cancel reaches the whole process tree -----------------------------------------------------

#: An importer shaped like ``yarn`` → ``tsx``: the launcher waits while its child does the work.
#: ``argv[1]`` is written when the child has started, ``argv[2]`` is the child's "database write".
_LAUNCHER = f"""
    import subprocess, sys
    sys.stdin.read()
    writer = (
        "import pathlib, sys, time; pathlib.Path(sys.argv[1]).touch(); "
        "time.sleep({_WRITE_AFTER_SECONDS}); pathlib.Path(sys.argv[2]).touch()"
    )
    subprocess.run([sys.executable, "-c", writer, sys.argv[1], sys.argv[2]])
"""


def _assert_never_written(written: Path, started_at: float) -> None:
    """Wait past the moment the grandchild would have written, then check it did not."""
    time.sleep(max(0.0, started_at + _WRITE_AFTER_SECONDS + 1.0 - time.monotonic()))
    assert not written.exists(), "the importer's child process survived the cancel"


def test_killing_the_importer_also_kills_what_it_started(monkeypatch, tmp_path):
    started, written = tmp_path / "started", tmp_path / "written"
    _use_importer(monkeypatch, _LAUNCHER, str(started), str(written))
    sie._jobs[_JOB_ID] = _record()

    def _cancel_once_running() -> None:
        deadline = time.monotonic() + _HANG_SECONDS
        while not started.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        sie.kill_import_subprocesses()

    canceller = threading.Thread(target=_cancel_once_running, daemon=True)
    canceller.start()
    began = time.monotonic()

    _run()

    canceller.join(timeout=_HANG_SECONDS)
    _assert_never_written(written, began)
    assert sie._jobs[_JOB_ID].proc is None


def test_a_cancel_seen_before_the_importer_started_still_stops_it(monkeypatch, tmp_path):
    """The cancel watcher kills once; it can do so before there is a process to kill."""
    started, written = tmp_path / "started", tmp_path / "written"
    _use_importer(monkeypatch, _LAUNCHER, str(started), str(written))
    sie._jobs[_JOB_ID] = _record(cancel_requested=True)
    began = time.monotonic()

    _run()

    _assert_never_written(written, began)


def test_a_cancel_read_between_status_lines_kills_the_importer(monkeypatch):
    killed: list = []
    monkeypatch.setattr(sie, "kill_import_subprocesses", lambda: killed.append(True))
    monkeypatch.setattr(db, "async_job_cancel_requested", lambda job_id: True)
    sie._jobs[_JOB_ID] = _record()

    asyncio.run(sie._sync_cancel_flag(_JOB_ID))

    assert sie._jobs[_JOB_ID].cancel_requested
    assert killed == [True]
