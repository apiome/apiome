"""The handler registry: modes, limits, versions and the scheduled-job adapter (JOB-1.5, #7903)."""

from __future__ import annotations

import asyncio

import pytest

from app.job_contract import JobKind
from app.job_handlers import (
    MODE_ASYNC,
    MODE_PROCESS,
    MODE_THREAD,
    ON_LIMIT_RETRY,
    HandlerRegistry,
    JobContext,
    JobHandler,
    default_registry,
    resolve_handler,
    scheduled_handlers,
    split_result_ref,
)
from app.scheduled_jobs import SCHEDULED_JOBS, ScheduledJob

KIND = JobKind("test.kind")


def _plain(context: JobContext) -> int:
    return 1


async def _coroutine(context: JobContext) -> int:
    return 1


def test_the_mode_is_worked_out_from_the_handler():
    assert JobHandler(KIND, _plain).mode == MODE_THREAD
    assert JobHandler(KIND, _coroutine).mode == MODE_ASYNC
    assert JobHandler(KIND, "tests.job_child_handlers:double").mode == MODE_PROCESS
    assert JobHandler(KIND, _plain).on_limit == ON_LIMIT_RETRY


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"handler": _plain, "mode": "fiber"}, "unknown mode"),
        ({"handler": _plain, "mode": MODE_PROCESS}, "package.module:function"),
        ({"handler": "no-colon-here"}, "package.module:function"),
        ({"handler": "os:system; rm"}, "package.module:function"),
        ({"handler": "tests.job_child_handlers:double", "mode": MODE_THREAD}, "must be callable"),
        ({"handler": _plain, "mode": MODE_ASYNC}, "coroutine function"),
        ({"handler": _plain, "on_limit": "ignore"}, "on_limit"),
        ({"handler": _plain, "time_limit_seconds": 0}, "time_limit_seconds"),
        ({"handler": _plain, "memory_limit_mb": 256}, "needs process mode"),
        ({"handler": "tests.job_child_handlers:double", "memory_limit_mb": 0}, "memory_limit_mb"),
        ({"handler": _plain, "max_running": 0}, "max_running"),
    ],
)
def test_bad_handler_settings_are_refused(kwargs, message):
    with pytest.raises(ValueError, match=message):
        JobHandler(KIND, **kwargs)


def test_a_kind_has_one_handler():
    registry = HandlerRegistry([JobHandler(KIND, _plain)])
    with pytest.raises(ValueError, match="already has a handler"):
        registry.register(JobHandler(KIND, _coroutine))
    assert "test.kind" in registry and len(registry) == 1
    assert registry.get("test.kind").handler is _plain
    assert registry.get("test.other") is None
    assert registry.kinds() == [KIND]


def test_resolve_handler_imports_the_named_function():
    assert resolve_handler("tests.job_child_handlers:double")({"n": 2}, {"kind": "k", "attempt": 1})["doubled"] == 4
    with pytest.raises(ValueError, match="no such function"):
        resolve_handler("tests.job_child_handlers:missing")
    with pytest.raises(ValueError, match="not a handler name"):
        resolve_handler("tests.job_child_handlers")
    with pytest.raises(ImportError):
        resolve_handler("tests.no_such_module:double")


def test_the_context_carries_a_cancel_flag_and_plain_identity():
    context = JobContext("j-1", "test.kind", None, 2, {"a": 1}, payload_version=3)
    assert context.cancel_requested is False
    context.request_cancel()
    assert context.cancel_requested is True
    assert context.info() == {
        "job_id": "j-1",
        "kind": "test.kind",
        "tenant_id": None,
        "attempt": 2,
        "payload_version": 3,
    }


def test_scheduled_jobs_become_handlers_that_pass_the_database_handle():
    seen = []

    async def probe(db):
        seen.append(("async", db))
        return 3

    jobs = [
        ScheduledJob("purge_a", "test.purge_a", lambda db: seen.append(("plain", db)) or 2, lambda _s: 60, "a"),
        ScheduledJob("probe", "test.probe", probe, lambda _s: 60, "b", lane="shared"),
    ]
    plain, coroutine = scheduled_handlers(jobs)
    assert (plain.mode, plain.lane, plain.time_limit_seconds) == (MODE_THREAD, "purge_a", None)
    assert (coroutine.mode, coroutine.lane) == (MODE_ASYNC, "shared")
    assert plain.kind.max_attempts == 1  # the next slot is the retry
    context = JobContext("j", "test.purge_a", None, 1, {}, db="handle")
    assert plain.handler(context) == 2
    assert asyncio.run(coroutine.handler(context)) == 3
    assert seen == [("plain", "handle"), ("async", "handle")]


def test_the_default_registry_has_every_scheduled_job_and_the_on_demand_kinds():
    registry = default_registry()
    scheduled = {job.kind_name for job in SCHEDULED_JOBS}
    # JOB-1.6 (#7904), JOB-1.13 (#7996), JOB-1.14 (#7997), JOB-1.15 (#7998), JOB-1.16 (#7999),
    # JOB-1.17 (#8000): the on-demand kinds on the queue.
    assert {handler.name for handler in registry} == scheduled | {
        "import.spec",
        "import.catalog",
        "sdk.publish",
        "export.run",
        "lint.revision",
        # QOT-1.1 (#7923).
        "lint.capture",
        "convert.preview",
        "convert.commit",
        "convert.roundtrip",
        "pact.commit_status",
        "contract.run",
        # JOB-1.19 (#8002).
        "mcp.discovery",
        "mcp.health_check",
        "mcp.probe",
        # JOB-1.20 (#8003).
        "notify.follow_up",
    }
    assert all(handler.lane for handler in registry if handler.name in scheduled)


@pytest.mark.parametrize(
    "result, expected",
    [
        (None, (None, None)),
        ({"count": 1}, ({"count": 1}, None)),
        ({"count": 1, "result_ref": "document:t/abc"}, ({"count": 1}, "document:t/abc")),
        ({"result_ref": "document:t/abc"}, ({}, "document:t/abc")),
        ({"count": 1, "result_ref": ""}, ({"count": 1, "result_ref": ""}, None)),
        ({"count": 1, "result_ref": 7}, ({"count": 1, "result_ref": 7}, None)),
    ],
)
def test_split_result_ref_takes_the_reference_out_of_the_result(result, expected):
    """JOB-1.15: a handler's own ``result_ref`` is taken out of the small result."""
    assert split_result_ref(result) == expected


# ── Results over the row's limit (JOB-1.17, #8000) ──────────────────────────────────────────


def test_a_result_that_fits_stays_in_the_row():
    from app.job_handlers import job_outcome

    assert job_outcome({"n": 1}, "t-1", stash=lambda *_a: "never") == ({"n": 1}, None)
    assert job_outcome(5, None) == ({"count": 5}, None)
    assert job_outcome(None, "t-1") == (None, None)
    assert job_outcome("not a result", "t-1") == (None, None)


def test_a_result_over_the_limit_goes_to_object_storage():
    from app.job_contract import MAX_RESULT_BYTES
    from app.job_handlers import job_outcome

    stored = []

    def stash(tenant_id, result):
        stored.append((tenant_id, result))
        return f"{tenant_id}/abc"

    big = {"log": "x" * (MAX_RESULT_BYTES + 1)}
    assert job_outcome(big, "t-1", stash=stash) == (None, "t-1/abc")
    assert stored == [("t-1", big)]


def test_an_oversized_result_with_no_owner_or_no_store_is_dropped_not_fatal():
    from app.job_contract import MAX_RESULT_BYTES
    from app.job_handlers import job_outcome

    big = {"log": "x" * (MAX_RESULT_BYTES + 1)}
    assert job_outcome(big, None, stash=lambda *_a: "never") == (None, None)

    def broken(*_a):
        raise OSError("store down")

    assert job_outcome(big, "t-1", stash=broken) == (None, None)


def test_a_result_ref_the_handler_stored_is_kept_as_it_is():
    """JOB-1.13 (#7996): a handler that stored its own result hands the runner the reference."""
    from app.job_handlers import job_outcome

    ref = "platform/" + "a" * 64
    assert job_outcome({"state": "completed", "result_ref": ref}, None, stash=lambda *_a: "never") == (
        {"state": "completed"},
        ref,
    )
