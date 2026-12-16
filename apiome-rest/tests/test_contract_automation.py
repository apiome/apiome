"""Contracts that re-run when the spec changes, without a database — SCT-3.4 (#7388).

The rules that need no Postgres: the policy target a run answers for, the publish hook (wired into the
publish route as an after-commit task, never raising, honouring the kill switch), the sweep's isolation
of a failing queue row, schedule validation, and ``execute_run`` raising the verdict change after it
stores the run (and surviving a failure there). The SQL itself is exercised by
``test_contract_automation_db``.
"""

from __future__ import annotations

import inspect
from typing import Any, Dict, List

import pytest

from app import contract_automation as automation
from app import contract_run_service, versions_routes
from app.contract_check_policy import CheckPolicy
from app.contract_check_service import CheckSpec
from app.contract_schedule import CODE_SCHEDULE_INVALID, ContractScheduleError, put_schedule
from app.contract_run_service import RunPlan, execute_run

VERSION = "0b6a3f9e-4f0e-4c41-9a2e-5f1f0b7c2d11"


# ------------------------------------------------------------------------------------ policy target


@pytest.mark.parametrize(
    ("policy", "follows", "expected"),
    [
        ("latest-published", True, "latest-published"),
        ("pinned:1.2.0", True, "pinned:1.2.0"),
        ("every-version", True, f"version:{VERSION}"),
        ("latest-published", False, f"version:{VERSION}"),
        ("pinned:1.2.0", False, f"version:{VERSION}"),
    ],
)
def test_the_policy_target_of_a_run(policy: str, follows: bool, expected: str) -> None:
    assert automation.policy_target_key(policy, VERSION, follows_policy=follows) == expected


def test_a_run_without_a_version_has_no_version_target() -> None:
    assert automation.policy_target_key("every-version", None, follows_policy=True) is None
    assert automation.policy_target_key("latest-published", None, follows_policy=True) == "latest-published"


# ------------------------------------------------------------------------------------ publish hook


def test_the_publish_route_queues_contract_runs_after_commit() -> None:
    """JOB-1.20 (#8003): the contract runs are a ``notify.follow_up`` step of the publish."""
    from app import notification_jobs

    assert notification_jobs.STEPS["publish.contract_runs"].function == "app.contract_automation:run_on_publish"
    assert "publish.contract_runs" in inspect.getsource(notification_jobs.submit_publish_follow_ups)
    assert "submit_publish_follow_ups(" in inspect.getsource(versions_routes.publish_version)


class _Db:
    """A database double: records statements, answers from a script, or raises."""

    def __init__(self, answers: Any = None, error: Exception | None = None) -> None:
        self.calls: List[tuple] = []
        self.answers = list(answers or [])
        self.error = error

    def execute_query(self, query: str, params: Any = None) -> List[Dict[str, Any]]:
        self.calls.append((query, params))
        if self.error is not None:
            raise self.error
        return self.answers.pop(0) if self.answers else []


def test_run_on_publish_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = _Db(error=RuntimeError("database down"))
    monkeypatch.setattr("app.database.db", broken)
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)
    automation.run_on_publish(tenant_id="t", project_id="p", version_record_id=VERSION)
    assert len(broken.calls) == 1


def test_run_on_publish_honours_the_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    database = _Db()
    monkeypatch.setattr("app.database.db", database)
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", False)
    automation.run_on_publish(tenant_id="t", project_id="p", version_record_id=VERSION)
    assert database.calls == []


def test_enqueue_on_publish_is_one_statement_scoped_to_the_tenant() -> None:
    database = _Db(answers=[[{"id": "a"}, {"id": "b"}]])
    assert automation.enqueue_on_publish(database, "tenant", "project", VERSION) == 2
    (query, params), = database.calls
    assert params == (VERSION, "tenant", "project")
    assert "c.tenant_id = %s::uuid" in query and "v.published IS TRUE" in query
    assert "('latest-published', 'every-version')" in query and "ON CONFLICT" in query


# ------------------------------------------------------------------------------------ the sweep


def test_one_failing_row_never_stops_the_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)
    monkeypatch.setattr(automation, "enqueue_due_schedules", lambda db, limit: {"ticked": 0, "queued": 0})
    rows = [{"id": "1", "tenant_id": "t"}, {"id": "2", "tenant_id": "t"}, {"id": "3", "tenant_id": "t"}]
    monkeypatch.setattr(automation, "claim_queued", lambda db, limit: rows)
    closed: List[tuple] = []
    monkeypatch.setattr(automation, "_close", lambda db, row, state, **kw: closed.append((row["id"], state)))

    def process(db: Any, row: Dict[str, Any]) -> str:
        if row["id"] == "2":
            raise RuntimeError("boom")
        return automation.OUTCOME_DONE

    monkeypatch.setattr(automation, "process_queue_item", process)
    counts = automation.process_contract_automation_sweep(object())
    assert (counts["done"], counts["error"]) == (2, 1)
    assert closed == [("2", "error")]


def test_the_sweep_honours_the_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", False)
    monkeypatch.setattr(automation, "claim_queued", lambda db, limit: pytest.fail("claimed while disabled"))
    assert automation.process_contract_automation_sweep(object())["done"] == 0


def test_a_failing_selection_still_drains_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("selection failed")

    monkeypatch.setattr(automation, "enqueue_due_schedules", broken)
    monkeypatch.setattr(automation, "claim_queued", lambda db, limit: [{"id": "1", "tenant_id": "t"}])
    monkeypatch.setattr(automation, "process_queue_item", lambda db, row: automation.OUTCOME_SKIPPED)
    assert automation.process_contract_automation_sweep(object())["skipped"] == 1


class _Recorder:
    """A database handle that records each statement and answers with ``rows``."""

    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self.calls: List[tuple] = []
        self.rows = rows

    def execute_query(self, query: str, params: Any = None) -> List[Dict[str, Any]]:
        self.calls.append((query, params))
        return self.rows


def test_the_queue_drain_never_selects_drafts(monkeypatch: pytest.MonkeyPatch) -> None:
    """#7572: the 10-second drain no longer runs the draft selection; its own job does."""
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)
    monkeypatch.setattr(automation, "enqueue_due_schedules", lambda db, limit: {"ticked": 0, "queued": 0})
    monkeypatch.setattr(automation, "claim_queued", lambda db, limit: [])
    monkeypatch.setattr(
        automation, "enqueue_draft_changes", lambda *a, **k: pytest.fail("the drain selected drafts")
    )
    counts = automation.process_contract_automation_sweep(object())
    assert "drafts" not in counts and "baselines" not in counts


def test_the_draft_selection_is_change_driven() -> None:
    """#7572: candidates come from changed drafts and edited contracts since a watermark."""
    sql = " ".join(automation._ENQUEUE_DRAFT_SQL.split())
    assert "JOIN apiome.version_content_changes ch ON ch.changed_at >= b.since" in sql
    assert "c.updated_at >= b.since" in sql
    assert "FROM apiome.contract_draft_sweep s" in sql
    # The pair probe and the debounce read only the candidates, never contract × every draft.
    assert "FROM candidates k" in sql
    assert sql.count("LEFT JOIN LATERAL") == 1


def test_enqueue_draft_changes_passes_the_window_and_the_limit_twice() -> None:
    db = _Recorder([{"due": 3, "queued": 2, "baselines": 1, "moved": 1}])
    assert automation.enqueue_draft_changes(db, debounce_seconds=300, limit=50, lookback_seconds=900) == {
        "queued": 2,
        "baselines": 1,
    }
    # (look-back window, debounce, limit for the pairs, limit for the watermark's "not cut short").
    assert db.calls[0][1] == (1200, 300, 50, 50)


def test_enqueue_draft_changes_clamps_its_arguments() -> None:
    db = _Recorder([])
    assert automation.enqueue_draft_changes(db, debounce_seconds=-5, limit=0, lookback_seconds=-1) == {
        "queued": 0,
        "baselines": 0,
    }
    assert db.calls[0][1] == (0, 0, 1, 1)


@pytest.mark.parametrize(("interval", "expected"), [(1, 900), (60, 900), (450, 900), (600, 1200), (0, 900)])
def test_the_look_back_covers_two_passes(interval: int, expected: int) -> None:
    assert automation.draft_lookback_seconds(interval) == expected


def test_the_draft_sweep_reads_its_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)
    monkeypatch.setattr("app.config.settings.contracts_automation_batch_size", 7)
    monkeypatch.setattr("app.config.settings.contracts_draft_debounce_seconds", 120)
    monkeypatch.setattr("app.config.settings.contracts_draft_sweep_interval_seconds", 600)
    seen: List[Dict[str, Any]] = []

    def enqueue(db: Any, **kwargs: Any) -> Dict[str, int]:
        seen.append(kwargs)
        return {"queued": 4, "baselines": 5}

    monkeypatch.setattr(automation, "enqueue_draft_changes", enqueue)
    assert automation.process_contract_draft_sweep(object()) == {"drafts": 4, "baselines": 5}
    assert seen == [{"debounce_seconds": 120, "limit": 70, "lookback_seconds": 1200}]


def test_the_draft_sweep_honours_the_kill_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", False)
    monkeypatch.setattr(automation, "enqueue_draft_changes", lambda *a, **k: pytest.fail("selected while disabled"))
    assert automation.process_contract_draft_sweep(object()) == {"drafts": 0, "baselines": 0}


# ------------------------------------------------------------------------------------ schedules


def test_a_pinned_contract_takes_no_schedule() -> None:
    contract = {"id": VERSION, "slug": "pets", "version_policy": "pinned:1.0.0"}
    with pytest.raises(ContractScheduleError) as caught:
        put_schedule(object(), "t", contract, cadence="daily")
    assert caught.value.code == CODE_SCHEDULE_INVALID and caught.value.location == "version_policy"


@pytest.mark.parametrize("cadence", [60, "every-minute", 3_000_000, True])
def test_a_cadence_outside_v253s_bounds_is_refused(cadence: Any) -> None:
    contract = {"id": VERSION, "slug": "pets", "version_policy": "latest-published"}
    with pytest.raises(ContractScheduleError) as caught:
        put_schedule(object(), "t", contract, cadence=cadence)
    assert caught.value.detail()["location"] == "cadence"


# ------------------------------------------------------------------------------------ verdict change


def _plan() -> RunPlan:
    spec = CheckSpec(ref="project/p/1", document={"openapi": "3.0.3", "paths": {}}, coordinates={})
    return RunPlan(
        spec=spec,
        target={"spec_ref": "project/p/1", "spec_sha256": "0" * 64},
        policy=CheckPolicy(),
        policy_out={"profile": "balanced", "mode": "provider", "ignore": []},
        cases=(),
        disabled=0,
    )


def test_execute_run_raises_the_verdict_change_after_the_run_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    order: List[str] = []
    monkeypatch.setattr(contract_run_service, "finish_run", lambda *a, **k: order.append("finish"))
    monkeypatch.setattr(contract_run_service, "record_verdict_change", lambda *a, **k: order.append("event"))
    execute_run(object(), "t", "run", _plan())
    assert order == ["finish", "event"]


def test_a_failing_verdict_change_never_undoes_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    failed: List[str] = []
    monkeypatch.setattr(contract_run_service, "finish_run", lambda *a, **k: None)
    monkeypatch.setattr(contract_run_service, "fail_run", lambda *a, **k: failed.append("fail"))

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("outbox down")

    monkeypatch.setattr(contract_run_service, "record_verdict_change", broken)
    execute_run(object(), "t", "run", _plan())
    assert failed == []


def test_a_run_that_fails_raises_no_verdict_change(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("store down")

    monkeypatch.setattr(contract_run_service, "finish_run", broken)
    monkeypatch.setattr(contract_run_service, "fail_run", lambda *a, **k: None)
    monkeypatch.setattr(contract_run_service, "record_verdict_change", lambda *a, **k: pytest.fail("raised"))
    execute_run(object(), "t", "run", _plan())
