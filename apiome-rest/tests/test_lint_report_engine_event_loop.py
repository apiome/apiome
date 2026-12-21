"""RCH-40 (#7563): the lint report engine never blocks the event loop.

``build_lint_report`` is an ``async def`` shared by the ``lint.revision`` job handler and the API
check suite's lint component. Its heavy body — the stored-report read, the OpenAPI rebuild, the
canonical re-lint, the compatibility run, the guided lint, the guide-revision pin and the report's
persistence — is synchronous. Each of those must run in a worker thread, never on the thread that
runs the event loop; only the two ``await capture_*_evidence`` calls stay on the loop.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple
from unittest.mock import patch

from app.lint_report_engine import build_lint_report

VERSION: Dict[str, Any] = {"id": "rev-head", "project_id": "proj-1", "version_id": "2.0.0"}
BASE: Dict[str, Any] = {"id": "rev-base", "project_id": "proj-1", "version_id": "1.0.0"}
HEAD_SPEC: Dict[str, Any] = {"openapi": "3.1.0", "info": {"title": "Head", "version": "2.0.0"}, "paths": {}}
BASE_SPEC: Dict[str, Any] = {"openapi": "3.1.0", "info": {"title": "Base", "version": "1.0.0"}, "paths": {}}


class _ThreadLog:
    """Records the thread each patched blocking call ran on."""

    def __init__(self) -> None:
        self.calls: List[Tuple[str, int]] = []

    def record(self, name: str, value: Any = None):
        """A side effect that logs ``name`` with the current thread and returns ``value``."""

        def _side_effect(*_args: Any, **_kwargs: Any) -> Any:
            self.calls.append((name, threading.get_ident()))
            return value

        return _side_effect

    def names(self) -> List[str]:
        """The recorded call names, in order."""
        return [name for name, _ in self.calls]

    def on_thread(self, ident: int) -> List[str]:
        """The recorded calls that ran on thread ``ident``."""
        return [name for name, thread in self.calls if thread == ident]


def _lint_result() -> SimpleNamespace:
    """A minimal guided-lint result with the attributes the report shaping reads."""
    return SimpleNamespace(
        score=88,
        grade="B",
        findings=[],
        rule_hits={},
        severity_counts={},
        categories=[],
        report_fingerprint="fp-fresh",
        report_dict=lambda: {"score": 88, "grade": "B", "findings": [], "report_fingerprint": "fp-fresh"},
    )


def _guide() -> SimpleNamespace:
    """A resolved style guide stand-in."""
    return SimpleNamespace(guide_id="guide-1", name="Default", source="default")


async def _run_and_loop_thread(coro_factory) -> Tuple[Any, int]:
    """Run ``coro_factory()`` and return its result with the event loop's thread id."""
    return await coro_factory(), threading.get_ident()


def _run(coro_factory) -> Tuple[Any, int]:
    """Run one engine call on a fresh event loop, returning ``(result, loop_thread_id)``."""
    return asyncio.run(_run_and_loop_thread(coro_factory))


def test_fresh_lint_with_base_runs_every_blocking_step_off_the_event_loop():
    """Rebuild, compatibility, lint, pin and the captured-score read all run in a worker thread."""
    log = _ThreadLog()
    compat = SimpleNamespace(overall="compatible", findings=[])

    def _rebuild(version, *_args, **_kwargs):
        log.calls.append(("openapi_for_revision", threading.get_ident()))
        return BASE_SPEC if version["id"] == BASE["id"] else HEAD_SPEC

    evidence_threads: List[int] = []

    async def _evidence(*_args: Any, **_kwargs: Any) -> None:
        evidence_threads.append(threading.get_ident())

    with patch(
        "app.lint_report_engine.db.get_version_quality_score",
        side_effect=log.record("get_version_quality_score", {}),
    ), patch("app.lint_report_engine.openapi_for_revision", side_effect=_rebuild), patch(
        "app.lint_report_engine.CompatibilityCheckEngine.run", side_effect=log.record("compatibility", compat)
    ), patch(
        "app.lint_report_engine.guided_lint_openapi_spec",
        side_effect=log.record("guided_lint", (_lint_result(), _guide())),
    ), patch(
        "app.lint_report_engine.pin_guide_revision_id", side_effect=log.record("pin_guide_revision_id", "gr-1")
    ), patch(
        "app.lint_report_engine.persist_version_lint_report", side_effect=log.record("persist", True)
    ) as m_persist, patch(
        "app.openapi_validation_evidence.capture_openapi_external_validation_evidence", side_effect=_evidence
    ), patch(
        "app.openapi_compatibility_evidence.capture_oasdiff_compatibility_evidence", side_effect=_evidence
    ):
        report, loop_thread = _run(
            lambda: build_lint_report(
                dict(VERSION), "proj-1", "acme", "tenant-1", base_version=dict(BASE), resolved_base_id=BASE["id"]
            )
        )

    assert report.score == 88
    assert report.base_revision_id == BASE["id"]
    assert report.compatibility_overall == "compatible"
    assert report.guide_revision_id == "gr-1"
    m_persist.assert_not_called()  # a base comparison is never stored
    assert set(log.names()) >= {
        "get_version_quality_score",
        "openapi_for_revision",
        "compatibility",
        "guided_lint",
        "pin_guide_revision_id",
    }
    assert log.on_thread(loop_thread) == []
    # The evidence captures are coroutines: they stay on the loop.
    assert evidence_threads == [loop_thread, loop_thread]


def test_fresh_baseless_lint_persists_off_the_event_loop():
    """The stale-report freshness rebuild, the lint and the report's persistence run in a worker thread."""
    log = _ThreadLog()
    captured = {
        "quality_score": 50,
        "quality_grade": "D",
        "quality_report_fingerprint": "fp-old",
        "quality_report": {"report_fingerprint": "fp-old", "source_fingerprint": "stale"},
    }

    async def _evidence(*_args: Any, **_kwargs: Any) -> None:
        return None

    with patch(
        "app.lint_report_engine.db.get_version_quality_score",
        side_effect=log.record("get_version_quality_score", captured),
    ), patch(
        "app.lint_report_engine.openapi_for_revision", side_effect=log.record("openapi_for_revision", HEAD_SPEC)
    ) as m_rebuild, patch(
        "app.lint_report_engine.stored_report_is_current", side_effect=log.record("stored_report_is_current", False)
    ), patch(
        "app.lint_report_engine._try_relint_canonical_source", side_effect=log.record("canonical_relint", None)
    ), patch(
        "app.lint_report_engine.guided_lint_openapi_spec",
        side_effect=log.record("guided_lint", (_lint_result(), _guide())),
    ), patch(
        "app.lint_report_engine.pin_guide_revision_id", side_effect=log.record("pin_guide_revision_id", None)
    ), patch(
        "app.lint_report_engine.persist_version_lint_report", side_effect=log.record("persist", True)
    ), patch(
        "app.openapi_validation_evidence.capture_openapi_external_validation_evidence", side_effect=_evidence
    ):
        report, loop_thread = _run(lambda: build_lint_report(dict(VERSION), "proj-1", "acme", "tenant-1"))

    assert report.score == 88
    assert report.captured_report_fingerprint == "fp-fresh"
    assert report.score_is_stale is False
    # The freshness check's rebuilt document is reused by the lint: one rebuild only.
    assert m_rebuild.call_count == 1
    assert log.names() == [
        "get_version_quality_score",
        "openapi_for_revision",
        "stored_report_is_current",
        "canonical_relint",
        "guided_lint",
        "pin_guide_revision_id",
        "persist",
    ]
    assert log.on_thread(loop_thread) == []


def test_canonical_relint_and_its_persistence_run_off_the_event_loop():
    """A native import's canonical re-lint and its write-back run in a worker thread."""
    log = _ThreadLog()
    canonical = {"score": 77, "grade": "C", "report_fingerprint": "fp-native", "findings": []}

    with patch(
        "app.lint_report_engine.db.get_version_quality_score",
        side_effect=log.record("get_version_quality_score", {}),
    ), patch(
        "app.lint_report_engine._try_relint_canonical_source", side_effect=log.record("canonical_relint", canonical)
    ), patch(
        "app.lint_report_engine.db.set_version_quality_score", side_effect=log.record("set_version_quality_score", 1)
    ), patch("app.lint_report_engine.guided_lint_openapi_spec") as m_lint:
        report, loop_thread = _run(
            lambda: build_lint_report(
                dict(VERSION), "proj-1", "acme", "tenant-1", catalog_item={"source_format": "capnproto"}
            )
        )

    assert report.score == 77
    m_lint.assert_not_called()
    assert log.names() == ["get_version_quality_score", "canonical_relint", "set_version_quality_score"]
    assert log.on_thread(loop_thread) == []


def test_stored_report_read_runs_off_the_event_loop():
    """A current stored report is read (DB + freshness rebuild) in a worker thread."""
    log = _ThreadLog()
    captured = {
        "quality_score": 91,
        "quality_grade": "A",
        "quality_report_fingerprint": "fp-stored",
        "quality_report": {"score": 91, "grade": "A", "report_fingerprint": "fp-stored", "source_fingerprint": "x"},
    }
    with patch(
        "app.lint_report_engine.db.get_version_quality_score",
        side_effect=log.record("get_version_quality_score", captured),
    ), patch(
        "app.lint_report_engine.openapi_for_revision", side_effect=log.record("openapi_for_revision", HEAD_SPEC)
    ), patch(
        "app.lint_report_engine.stored_report_is_current", side_effect=log.record("stored_report_is_current", True)
    ), patch("app.lint_report_engine.guided_lint_openapi_spec") as m_lint:
        report, loop_thread = _run(lambda: build_lint_report(dict(VERSION), "proj-1", "acme", "tenant-1"))

    assert report.score == 91
    m_lint.assert_not_called()
    assert log.names() == ["get_version_quality_score", "openapi_for_revision", "stored_report_is_current"]
    assert log.on_thread(loop_thread) == []


def test_a_slow_lint_does_not_stall_other_coroutines():
    """While a lint takes 300 ms, another coroutine on the same loop keeps running."""

    def _slow_lint(*_args: Any, **_kwargs: Any):
        time.sleep(0.3)
        return _lint_result(), _guide()

    async def _evidence(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _scenario() -> int:
        ticks = 0
        done = asyncio.Event()

        async def _ticker() -> None:
            nonlocal ticks
            while not done.is_set():
                ticks += 1
                await asyncio.sleep(0.01)

        ticker = asyncio.create_task(_ticker())
        try:
            await build_lint_report(dict(VERSION), "proj-1", "acme", "tenant-1")
        finally:
            done.set()
            await ticker
        return ticks

    with patch("app.lint_report_engine.db.get_version_quality_score", return_value={}), patch(
        "app.lint_report_engine.openapi_for_revision", return_value=HEAD_SPEC
    ), patch("app.lint_report_engine._try_relint_canonical_source", return_value=None), patch(
        "app.lint_report_engine.guided_lint_openapi_spec", side_effect=_slow_lint
    ), patch("app.lint_report_engine.pin_guide_revision_id", return_value=None), patch(
        "app.lint_report_engine.persist_version_lint_report", return_value=False
    ), patch(
        "app.openapi_validation_evidence.capture_openapi_external_validation_evidence", side_effect=_evidence
    ):
        ticks = asyncio.run(_scenario())

    # Blocking the loop for the whole lint would leave the ticker at one tick.
    assert ticks >= 5
