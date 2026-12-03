"""The ``contract-tests`` signal of the deploy gate and the check suite (SCT-7.2, #7413)."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from app import api_check_suite_store
from app import contract_tests_publish_gate as gate
from app import deploy_gate_service as service
from app.api_check_suite import (
    COMPONENT_CONTRACT,
    COMPONENT_CONTRACT_TESTS,
    COMPONENT_LABELS,
    DEFAULT_POLICY,
    component_from_signal,
    policy_fingerprint,
    policy_from_body,
    requirements_fingerprint,
)
from app.contract_check_service import CheckError
from app.contract_tests_state import STATES, BoundContracts
from app.deploy_gate import contract_tests_message, evaluate_contract_tests
from tests.test_api_check_suite_store import (  # noqa: F401 - the suite's fixtures, reused
    TENANT,
    _run,
    _set_policy,
    evidence,
    fake,
    provider,
)
from tests.test_contract_tests_publish_gate import FAILING, PASSING, PENDING, _database, _row

_LINK = "/v1/tenants/acme/contracts?project=pid-1"


def _contract(slug: str, state: str = "passed") -> Dict[str, Any]:
    """One bound contract as the reader lists it."""
    failed = state == "failed"
    return {
        "slug": slug,
        "name": slug.title(),
        "owner": {"slug": "mobile", "name": "Mobile team"},
        "state": state,
        "run": 148 if state in ("failed", "passed", "unchecked") else None,
        "finding": {"case": "Pay", "code": "response.body.undeclared", "message": "receiptUrl is new."}
        if failed
        else None,
        "uncheckedCases": 0,
        "detail": None,
    }


def _bound(*states: str, listed: Optional[int] = None) -> BoundContracts:
    """Contracts in the given states, named ``c0``, ``c1``… in attention order."""
    ordered = sorted(states, key=STATES.index)
    contracts = [_contract(f"c{i}", state) for i, state in enumerate(ordered)]
    return BoundContracts(
        contracts=tuple(contracts[:listed]), counts={s: ordered.count(s) for s in set(ordered)}
    )


# ------------------------------------------------------------------------------------- the rule


@pytest.mark.parametrize(
    "states,status,reason,satisfied,suite,warned",
    [
        ((), "not_configured", "contract-tests-none-bound", None, "skipped", False),
        (("passed", "passed"), "pass", "contract-tests-passed", True, "pass", False),
        (("passed", "unchecked"), "warn", "contract-tests-unchecked", False, "pass", True),
        (("passed", "unchecked", "not-run"), "unknown", "contract-tests-not-run", None, "pending", False),
        (("not-run", "checking"), "unknown", "contract-tests-pending", None, "pending", False),
        (("checking", "failed", "passed"), "fail", "contract-tests-failed", False, "fail", False),
    ],
)
def test_the_signal_and_the_component_for_each_state(states, status, reason, satisfied, suite, warned):
    signal = evaluate_contract_tests(bound=_bound(*states), link=_LINK)
    assert (signal.signal, signal.status, signal.reason) == ("contract-tests", status, reason)
    assert signal.satisfied is satisfied and signal.link == _LINK
    component = component_from_signal(COMPONENT_CONTRACT_TESTS, signal, "required")
    assert (component.state, component.warned, component.reason) == (suite, warned, reason)


def test_the_data_lists_the_failing_contracts():
    signal = evaluate_contract_tests(bound=_bound("failed", "checking", "unchecked", "passed"))
    assert signal.data["failingContracts"] == [
        {
            "slug": "c0",
            "name": "C0",
            "owner": {"slug": "mobile", "name": "Mobile team"},
            "run": 148,
            "finding": {"case": "Pay", "code": "response.body.undeclared", "message": "receiptUrl is new."},
        }
    ]
    assert signal.data["waitingContracts"] == ["c1"]
    assert signal.data["uncheckedContracts"] == ["c2"]
    assert signal.data["counts"] == {"failed": 1, "checking": 1, "not-run": 0, "unchecked": 1, "passed": 1}
    assert (signal.data["total"], signal.data["truncated"]) == (4, False)
    assert signal.detail == "1 of 4 bound contracts fails on this version: c0."


def test_a_long_list_is_counted_in_full_and_named_in_part():
    signal = evaluate_contract_tests(bound=_bound(*["failed"] * 60, listed=50))
    assert len(signal.data["failingContracts"]) == 50
    assert (signal.data["total"], signal.data["truncated"]) == (60, True)
    assert signal.detail.startswith("60 of 60 bound contracts fail on this version: c0, c1, c2, c3, c4")
    assert signal.detail.endswith("and 55 more.")


@pytest.mark.parametrize(
    "counts,message",
    [
        ({}, "No saved contract is bound to this version."),
        ({"passed": 1}, "1 bound contract passes on this version."),
        ({"passed": 3}, "3 bound contracts pass on this version."),
        ({"checking": 2, "passed": 1}, "2 of 3 bound contracts are still being checked."),
        ({"not-run": 1}, "1 of 1 bound contract has no run of this version as it is now."),
    ],
)
def test_the_message_names_no_contract(counts, message):
    assert contract_tests_message(counts) == message


# ----------------------------------------------------------------------------- reading the runs


def _read(rows: List[Dict[str, Any]], published: bool, policy: str = "warn", **kw: Any):
    """Judge through the real reader over a database double; returns the signal and the double."""
    database = kw.pop("database", None) or _database(rows, policy)
    with patch.object(service, "db", database), patch.object(gate, "spec_stamp", return_value="a" * 64), patch.object(
        gate, "load_spec", side_effect=kw.pop("loader", lambda *a, **k: SimpleNamespace(document={}))
    ):
        signal = service.contract_tests_signal(
            "t1", "pid-1", {"id": "vid-1", "version_id": "1.1.0", "published": published}, link=_LINK, **kw
        )
    return signal, database


def test_a_drafts_missing_run_is_queued_and_pending():
    signal, database = _read([PENDING, PASSING], published=False)
    assert signal.reason == "contract-tests-pending"
    assert database.queued == [["id-refunds"]]


def test_a_published_versions_missing_run_is_reported_and_not_queued():
    signal, database = _read([PENDING], published=True)
    assert signal.reason == "contract-tests-not-run"
    assert database.queued == []


def test_a_published_versions_queued_run_is_pending():
    signal, database = _read([_row("refunds", state=None, queue_open=True)], published=True)
    assert signal.reason == "contract-tests-pending"
    assert database.queued == []


@pytest.mark.parametrize("policy", ["off", "warn", "block"])
def test_the_publish_policy_does_not_change_the_signal(policy):
    signal, _database_ = _read([FAILING, PASSING], published=True, policy=policy)
    assert signal.status == "fail"
    assert [c["slug"] for c in signal.data["failingContracts"]] == ["checkout"]


def test_the_runs_relied_on_are_kept_once():
    _signal, database = _read([FAILING, _row("ledger", run_kept=True), PENDING], published=True)
    kept = [
        call.args[1][0]
        for call in database.execute_query.call_args_list
        if "SET gate_referenced_at" in call.args[0]
    ]
    assert kept == ["run-checkout"]


def test_without_contracts_view_nothing_is_read():
    database = MagicMock()
    signal, _ = _read([], published=True, database=database, permitted=False)
    assert (signal.status, signal.reason) == ("unknown", "contract-tests-forbidden")
    database.execute_query.assert_not_called()


def test_a_version_that_cannot_be_checked_is_unknown():
    def unreadable(*_a: Any, **_k: Any) -> Any:
        raise CheckError(422, "contracts-check-spec-unreadable", "It has no operations.")

    signal, _ = _read([FAILING], published=True, loader=unreadable)
    assert (signal.status, signal.reason) == ("unknown", "contract-tests-version-unreadable")
    assert "It has no operations." in signal.detail


# -------------------------------------------------------------------------------- the check suite


def _component(run: Any) -> Any:
    return next(c for c in run.components if c.component == COMPONENT_CONTRACT_TESTS)


def test_the_component_is_not_the_contract_runner_one():
    assert COMPONENT_CONTRACT_TESTS != COMPONENT_CONTRACT
    assert COMPONENT_LABELS[COMPONENT_CONTRACT_TESTS] != COMPONENT_LABELS[COMPONENT_CONTRACT]


def test_policies_keep_their_fingerprint_while_the_component_is_advisory():
    explicit = policy_from_body({"components": {COMPONENT_CONTRACT_TESTS: "advisory"}})
    assert policy_fingerprint(explicit) == policy_fingerprint(DEFAULT_POLICY)
    required = policy_from_body({"components": {COMPONENT_CONTRACT_TESTS: "required"}})
    assert requirements_fingerprint(required) != requirements_fingerprint(DEFAULT_POLICY)


def test_the_pull_request_names_the_schema_of_a_failing_schema_case(fake, provider, evidence):  # noqa: F811
    bound = _bound("failed")
    finding = {**bound.contracts[0]["finding"], "schema": {"name": "Order", "pointer": "/components/schemas/Order"}}
    evidence.saved_contracts = replace(bound, contracts=({**bound.contracts[0], "finding": finding},))
    summary = _run(provider).check.check.summary
    assert "- Contract `c0` failed in run #148 on schema `Order`: receiptUrl is new." in summary


def test_a_failing_contract_is_reported_and_decides_only_when_required(fake, provider, evidence):  # noqa: F811
    evidence.saved_contracts = _bound("failed", "passed")
    advisory = _run(provider)
    assert advisory.run.state == "pass" and _component(advisory.run).state == "fail"
    # The pull request's summary names the contract, its run and its finding.
    assert "- Contract `c0` failed in run #148: receiptUrl is new." in advisory.check.check.summary

    _set_policy(fake, {"components": {"contract-tests": "required"}})
    required = _run(provider).run
    assert required.state == "fail"
    assert "saved contracts" in required.title


def test_a_queued_run_holds_a_required_component_until_it_finishes(fake, provider, evidence):  # noqa: F811
    _set_policy(fake, {"components": {"contract-tests": "required"}})
    evidence.saved_contracts = _bound("checking")
    assert _run(provider).run.state == "pending"
    evidence.saved_contracts = _bound("passed")
    finished = _run(provider)
    assert finished.run.state == "pass" and finished.replayed is False
    assert _run(provider).replayed is True


def test_an_unreadable_store_costs_only_this_component(fake, provider, evidence):  # noqa: F811
    evidence.broken = {"contract-tests"}
    run = _run(provider).run
    assert _component(run).reason == "evidence-unavailable"
    assert run.state == "pass"


def test_switched_off_it_is_not_read(fake, provider, evidence):  # noqa: F811
    _set_policy(fake, {"components": {"contract-tests": "off"}})
    assert _component(_run(provider).run).reason == "component-off"
    assert evidence.calls["contract-tests"] == 0


def test_a_reader_without_contracts_view_never_sees_a_name(fake, provider, evidence):  # noqa: F811
    evidence.saved_contracts = _bound("failed", "passed")
    visible = _run(provider)
    reads = {
        "latest": lambda **kw: api_check_suite_store.latest_run(TENANT, "acme", "pets", "2.0.0", **kw),
        "one": lambda **kw: api_check_suite_store.get_run(TENANT, "acme", "pets", visible.run.id, **kw),
        "list": lambda **kw: api_check_suite_store.list_runs(TENANT, "acme", "pets", "2.0.0", **kw),
    }
    for read in reads.values():
        assert "receiptUrl" in json.dumps(read().model_dump(mode="json"))
        text = json.dumps(read(contracts_visible=False).model_dump(mode="json"))
        assert all(hidden not in text for hidden in ("receiptUrl", "Mobile team", "version: c0", "`c0`"))
    hidden = _component(reads["latest"](contracts_visible=False).run)
    assert hidden.state == "fail" and hidden.evidence["redacted"] is True
    assert hidden.evidence["counts"]["failed"] == 1
