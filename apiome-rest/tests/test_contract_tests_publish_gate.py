"""The Contracts publish gate and the publish flow it drives (SCT-7.1, #7412)."""

from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app import contract_tests_publish_gate as gate
from app.auth import validate_authentication
from app.contract_check_service import CheckError
from app.main import app
from app.permissions import Resource

client = TestClient(app)

_SPEC: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Pets", "version": "1.0.0"},
    "paths": {"/pets": {"get": {"summary": "List", "responses": {"200": {"description": "ok"}}}}},
    "components": {"schemas": {}},
}
_URL = "/v1/versions/acme/pid-1/vid-1/contract-tests-publish-gate"


@pytest.fixture(autouse=True)
def _auth():
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": "t1",
        "user_id": "user-a",
        "auth_method": "jwt",
    }
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def _row(slug: str, state: Optional[str] = "complete", verdict: str = "passed", **extra: Any) -> Dict[str, Any]:
    """A bound contract as the gate's query answers it."""
    return {
        "id": f"id-{slug}",
        "slug": slug,
        "name": slug.title(),
        "owner_name": "Mobile team",
        "owner_slug": "mobile",
        "run_id": f"run-{slug}" if state else None,
        "run_number": 7 if state else None,
        "run_state": state,
        "verdict": verdict if state == "complete" else None,
        "counts": {"unchecked": 0},
        "queue_open": False,
        "run_failed": False,
        "run_error": None,
        **extra,
    }


FAILING = _row("checkout", verdict="failed")
PASSING = _row("ledger")
PENDING = _row("refunds", state=None)


def _case(run: str = "run-checkout", findings: Any = None, **about: Any) -> Dict[str, Any]:
    ignored = {"severity": "error", "ignored": {"reason": "x"}, "code": "a", "message": "Ignored."}
    warning = {"severity": "warning", "code": "b", "message": "A warning."}
    error = {"severity": "error", "code": "response.body.schema", "message": "id is not a string."}
    entry = {"findings": [ignored, warning, error] if findings is None else findings, **about}
    return {"run_id": run, "name": "Create a payment", "entry": entry}


def _database(rows: List[Dict[str, Any]], policy: str = "block", cases: Any = None) -> MagicMock:
    """A database double answering the gate's reads; its queue inserts are recorded in ``queued``."""
    shared = MagicMock()
    shared.queued = []

    def query(sql: str, params: Any = None) -> Any:
        if "FROM apiome.contract_settings" in sql:
            return [
                {
                    "run_keep_count": 200,
                    "run_keep_days": 180,
                    "default_profile": "balanced",
                    "default_mode": "provider",
                    "ignore_rules": [],
                    "agent_run_start": False,
                    "gate_policy": policy,
                    "updated_at": None,
                }
            ]
        if sql == gate._BOUND_SQL:
            return [{"?column?": 1}] if rows else []
        if "FROM apiome.projects" in sql:
            return [{"slug": "pay"}]
        if sql == gate._CONTRACTS_SQL:
            return rows
        if sql == gate._FIRST_FAILED_SQL:
            return [_case()] if cases is None else cases
        if "INSERT INTO apiome.contract_run_queue" in sql:
            shared.queued.append(params[2])
            return [{"id": "q"}]
        return []

    shared.execute_query.side_effect = query
    return shared


def _assess(rows: List[Dict[str, Any]], policy: str = "block", **kw: Any) -> gate.ContractTestsAssessment:
    database = kw.pop("database", None) or _database(rows, policy, kw.pop("cases", None))
    kw.setdefault("permitted", True)
    kw.setdefault("loader", lambda *a, **k: SimpleNamespace(document=_SPEC))
    with patch.object(gate, "spec_stamp", return_value="a" * 64), patch.object(
        gate, "read_settings", wraps=lambda q, t: SimpleNamespace(gate_policy=policy, ignore=[])
    ):
        return gate.assess_contract_tests_gate(
            database=database,
            tenant_id="t1",
            project_id="pid-1",
            version={"id": "vid-1", "version_id": "1.1.0", "published": False, **kw.pop("version", {})},
            **kw,
        )


# ------------------------------------------------------------------------------------- the verdict


@pytest.mark.parametrize(
    "rows,policy,status",
    [
        ([FAILING, PASSING], "block", "blocked"),
        ([FAILING, PASSING], "warn", "warning"),
        ([FAILING, PASSING], "off", "disabled"),
        ([FAILING, PENDING], "block", "blocked"),
        ([PENDING, PASSING], "block", "checking"),
        ([PENDING, PASSING], "warn", "checking"),
        ([PENDING], "off", "disabled"),
        ([PASSING], "block", "ok"),
        ([PASSING], "warn", "ok"),
        ([PASSING], "off", "disabled"),
        ([], "block", "no-contracts"),
        ([_row("x", verdict="unchecked")], "block", "ok"),
        ([_row("x", state="running")], "block", "checking"),
        ([_row("x", state=None, run_failed=True, run_error="Unreadable.")], "block", "unavailable"),
    ],
)
def test_the_status_per_policy_and_state(rows, policy, status):
    result = _assess(rows, policy)
    assert result.status == status
    assert result.blocked is (status == "blocked")
    assert result.triggered is (status in ("blocked", "warning"))


def test_failing_contracts_come_first_with_owner_run_and_first_counting_finding():
    payload = _assess([PASSING, FAILING]).as_payload()
    assert [c["slug"] for c in payload["contracts"]] == ["checkout", "ledger"]
    first = payload["contracts"][0]
    assert first["owner"] == {"slug": "mobile", "name": "Mobile team"}
    assert first["run"] == 7
    assert first["finding"] == {
        "case": "Create a payment",
        "schema": None,
        "code": "response.body.schema",
        "message": "id is not a string.",
    }
    assert payload["message"] == "1 of 2 bound contracts fails on this version."
    assert payload["counts"]["failed"] == 1 and payload["total"] == 2


def test_a_case_that_fails_without_an_error_finding_still_says_so():
    contract = _assess([FAILING], cases=[_case(findings=[])]).contracts[0]
    assert contract["finding"]["message"] == "The case did not end as it expects."


def test_a_failing_schema_case_names_its_schema():
    """SCT-9.11: the card, the signal and the refusal read the same finding."""
    target = {"name": "Order", "pointer": "/components/schemas/Order"}
    case = _case(kind="schema", target=target)
    assert _assess([FAILING], cases=[case]).contracts[0]["finding"]["schema"] == target
    unnamed = _case(kind="schema", target={"name": None, "pointer": "/paths/~1a/get"}, findings=[])
    finding = _assess([FAILING], cases=[unnamed]).contracts[0]["finding"]
    assert finding["schema"] == {"name": None, "pointer": "/paths/~1a/get"}
    assert finding["message"] == "The case did not end as it expects."


@pytest.mark.parametrize(("schema_cases", "options"), [(True, {"require_operations": False}), (False, {})])
def test_a_version_with_nothing_to_call_is_read_for_schema_cases(schema_cases, options):
    """As a run reads it, so a broken schema case is not lost as `unavailable`."""
    database = _database([FAILING])
    answer = database.execute_query.side_effect
    database.execute_query.side_effect = lambda sql, params=None: (
        [{"schema_cases": schema_cases}] if sql == gate._BOUND_SQL else answer(sql, params)
    )
    asked: List[Dict[str, Any]] = []

    def loader(ref: str, *, tenant_id: str, database: Any, **kw: Any) -> Any:
        asked.append(kw)
        return SimpleNamespace(document=_SPEC)

    assert _assess([], database=database, loader=loader).blocked
    assert asked == [options]


def test_only_missing_runs_are_queued():
    database = _database([PENDING, _row("open", state=None, queue_open=True), _row("busy", state="running"), PASSING])
    _assess([], database=database)
    assert database.queued == [["id-refunds"]]


def test_a_published_version_queues_nothing():
    database = _database([PENDING])
    assert _assess([], database=database, version={"published": True}).status == "unavailable"
    assert database.queued == []


def test_the_list_is_capped_but_every_contract_counts():
    result = _assess([_row(f"c{i}") for i in range(60)])
    assert len(result.contracts) == gate.MAX_CONTRACTS
    assert result.total == 60 and len(result.run_ids) == 60


def test_a_caller_who_may_not_read_contracts_learns_nothing_and_queues_nothing():
    database = _database([FAILING, PENDING])
    result = _assess([], database=database, permitted=False)
    assert (result.status, result.reason, result.contracts) == ("unavailable", gate.REASON_FORBIDDEN, ())
    assert database.queued == []
    database.execute_query.assert_not_called()


def test_faults_never_block():
    broken = MagicMock()
    broken.execute_query.side_effect = RuntimeError("password=hunter2")
    result = _assess([], database=broken)
    assert result.status == "unavailable" and "hunter2" not in str(result.as_payload())

    def unreadable(*_a: Any, **_k: Any) -> Any:
        raise CheckError(422, "contracts-check-spec-unreadable", "It has no operations.")

    assert "It has no operations." in _assess([FAILING], loader=unreadable).message()


def test_marking_runs_never_raises():
    broken = MagicMock()
    broken.execute_query.side_effect = RuntimeError("down")
    gate.reference_runs(broken, "t1", ["r"])


# ------------------------------------------------------------------------------- the publish flow


def _shared(rows: List[Dict[str, Any]], policy: str) -> MagicMock:
    """The gate's database double, plus what the publish route reads."""
    shared = _database(rows, policy)
    version = {
        "id": "vid-1",
        "project_id": "pid-1",
        "version_id": "1.1.0",
        "published": False,
        "creator_id": "user-a",
        "description": "Ship it",
    }
    shared.get_version_by_id.side_effect = lambda vid, _tid: version if str(vid) == "vid-1" else None
    shared.get_version_core.side_effect = shared.get_version_by_id.side_effect
    shared.get_classes_for_version.return_value = [{"name": "Pet", "description": "Animal"}]
    shared.get_project_by_id.return_value = {"id": "pid-1", "slug": "pay", "metadata": {}}
    shared.get_prior_published_baseline_revision_id.return_value = None
    shared.get_assigned_style_guide.return_value = {
        "id": "g1",
        "name": "Payments",
        "source": "custom",
        "breaking_publish_policy": "off",
        "required_approvals": 0,
    }
    shared.publish_version.return_value = {**version, "published": True, "visibility": "private", "change_log": None}
    return shared


_TENANT = "7f2c1c5e-3b8a-4d0e-9c41-2a6f0d7b9e10"


def _call(shared: MagicMock, send, permitted: bool = True):
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": _TENANT,
        "user_id": "user-a",
        "auth_method": "jwt",
    }
    with patch("app.versions_routes.db", shared), patch("app.version_publish_prechecks.db", shared), patch(
        "app.approval_publish_gate.db", shared
    ), patch("app.breaking_publish_guardrail.db", shared), patch("app.publication_change_report.db", shared), patch(
        "app.version_publish_prechecks.openapi_for_revision", return_value=copy.deepcopy(_SPEC)
    ), patch("app.version_publish_prechecks.CompatibilityCheckEngine.run") as compat, patch(
        "app.version_publish_prechecks.evaluate_and_record", side_effect=RuntimeError("policy not configured")
    ), patch("app.maturity_publish_gate._default_judge", side_effect=RuntimeError("no ladder")), patch(
        "app.pacts_publish_gate._policy_and_environment", return_value=("off", None)
    ), patch("app.versions_routes.enforce_permission"), patch(
        "app.versions_routes.has_permission",
        side_effect=lambda _db, _auth, res, _act: permitted or res != Resource.CONTRACTS,
    ), patch.object(gate, "load_spec", return_value=SimpleNamespace(document=_SPEC)), patch.object(
        gate, "spec_stamp", return_value="a" * 64
    ):
        compat.return_value.overall = "non-breaking"
        return send()


def _publish(shared: MagicMock, body: Optional[Dict[str, Any]] = None, **kw: Any):
    body = {"shortMessage": "Ship it", **(body or {})}
    return _call(shared, lambda: client.post("/v1/versions/acme/pid-1/vid-1/publish", json=body), **kw)


def _audits(shared: MagicMock) -> list:
    return [
        call.args[6]
        for call in shared.insert_workflow_audit.call_args_list
        if len(call.args) > 6 and call.args[3] == gate.AUDIT_ACTION
    ]


def test_block_refuses_a_publish_a_contract_fails_on():
    shared = _shared([FAILING, PASSING], "block")
    res = _publish(shared)
    assert res.status_code == 422
    detail = res.json()["detail"]
    assert detail["contractTestsPublishGate"]["status"] == "blocked"
    # The deprecated pacts spelling stays the pacts gate's.
    assert "contractsPublishGate" not in detail
    assert "force-publish with a reason" in detail["message"]
    shared.publish_version.assert_not_called()
    assert _audits(shared) == []


@pytest.mark.parametrize("policy", ["block", "warn"])
def test_force_publish_is_audited_with_the_reason(policy):
    shared = _shared([FAILING], policy)
    # Judged while the version is still the draft its runs checked.
    published = shared.publish_version.return_value

    def publish(*_a: Any, **_k: Any) -> Dict[str, Any]:
        shared.judged_before = _judged(shared)
        return published

    shared.publish_version.side_effect = publish
    res = _publish(shared, {"skipPublishChecks": True, "forcePublishReason": "Incident 7412"})
    assert res.status_code == 200
    [audit] = _audits(shared)
    assert (audit["action"], audit["reason"]) == ("forced", "Incident 7412")
    assert audit["contractTestsPublishGate"]["contracts"][0]["slug"] == "checkout"
    assert shared.judged_before is True


def _judged(shared: MagicMock) -> bool:
    return any(call.args[0] == gate._CONTRACTS_SQL for call in shared.execute_query.call_args_list)


def test_warn_publishes_and_is_audited_as_warned():
    shared = _shared([FAILING], "warn")
    assert _publish(shared).status_code == 200
    [audit] = _audits(shared)
    assert (audit["action"], audit["reason"]) == ("warned", None)


@pytest.mark.parametrize("rows,policy", [([PASSING], "block"), ([PENDING], "block"), ([FAILING], "off"), ([], "block")])
def test_passing_pending_off_and_unbound_publishes_record_nothing(rows, policy):
    shared = _shared(rows, policy)
    assert _publish(shared).status_code == 200
    assert _audits(shared) == []


def test_a_publisher_without_contracts_view_is_not_refused_on_them():
    assert _publish(_shared([FAILING], "block"), permitted=False).status_code == 200


def test_the_preflight_answers_the_same_and_publishes_nothing():
    shared = _shared([FAILING, PASSING], "block")
    res = _call(shared, lambda: client.get(_URL))
    assert res.status_code == 200
    body = res.json()
    assert (body["status"], body["policy"], body["total"]) == ("blocked", "block", 2)
    assert body["contracts"][0]["uncheckedCases"] == 0
    shared.publish_version.assert_not_called()


def test_the_preflight_404s_for_a_revision_of_another_project():
    res = _call(_shared([], "warn"), lambda: client.get(_URL.replace("pid-1", "other")))
    assert res.status_code == 404
