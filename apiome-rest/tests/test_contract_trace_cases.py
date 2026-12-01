"""Workflow cases in saved contracts — SCT-4.3 (#7394).

A contract case can be a **trace** (``kind: trace``): it is stored, revisioned, redacted and run like
an exchange case. These tests cover the model (validation, redaction step by step, the revision
snapshot whose hash is unchanged for exchange cases), the case edits, the advice, a run that mixes
exchange and trace cases and reports both (its summary, coverage and every export), and the trace
case in a contract file.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List
from xml.etree import ElementTree

import pytest

from app.contract_check_report import render_junit, render_markdown, render_sarif
from app.contract_check_service import CheckError, CheckSpec
from app.contract_file import build_document, externalize_cases, read_document, resolve_cases
from app.contract_file_schema import schema_errors
from app.contract_model import (
    KIND_TRACE,
    MAX_TRACE_STEPS,
    ContractInvalidError,
    ContractTooLargeError,
    StoredCase,
    cases_hash,
    prepare_case,
    prepare_cases,
    redact_trace,
)
from app.contract_run_service import (
    RunPlan,
    build_policy,
    check_cases,
    coverage_entries,
    run_report,
    select_cases,
    spec_stamp,
    summary_of,
)
from app.contract_service import BoundVersion, build_case_redactor, case_advice, case_input, update_case
from app.contract_store import _case
from app.contract_trace_service import LoadedWorkflow
from tests.test_contract_trace_check import INPUTS, SPEC, TODAY, add_item, checkout, create_cart, flow

CHECK_SPEC = CheckSpec(
    ref="project/shop/1.0.0", document=SPEC, coordinates={"kind": "project", "versionLabel": "1.0.0"}
)
FLOWS = "project/checkout-flows/1.0.0"


def identity(exchange: Dict[str, Any]):
    """A redactor that replaces nothing."""
    return exchange, []


def trace_doc(*calls: Dict[str, Any], revision: str = FLOWS) -> Dict[str, Any]:
    """A trace document for the checkout workflow, stored in ``revision``."""
    return {"workflow": {"id": "checkout-flow", "revision": revision}, "inputs": INPUTS, "steps": list(calls)}


def trace_case(*calls: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    """A trace case as a caller sends it."""
    return {"kind": "trace", "trace": trace_doc(*calls), **extra}


GOOD = (create_cart(7), add_item(7), checkout(7))
BAD = (create_cart(7), add_item(8), checkout(7))


# ------------------------------------------------------------------------------------ the model


def test_a_trace_case_is_stored_with_its_trace_and_a_default_name():
    stored = prepare_case(trace_case(*GOOD, tags=["web"]), redact=identity)
    assert stored.kind == KIND_TRACE and stored.is_trace
    assert stored.name == "Trace of checkout-flow" and stored.tags == ("web",)
    assert stored.exchange["format"] == "apiome.contract.trace/v1" and len(stored.exchange["steps"]) == 3
    assert stored.expect == "valid" and stored.operation is None
    assert stored.as_input() == {"kind": "trace", "name": stored.name, "trace": stored.exchange}
    assert stored.as_exchange() == stored.as_input()


def test_the_snapshot_marks_a_trace_and_leaves_an_exchange_hash_unchanged():
    exchange = prepare_case({"name": "one", **create_cart()}, redact=identity)
    old = {key: value for key, value in exchange.snapshot().items()}
    assert "kind" not in old
    data = json.dumps([old], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert cases_hash([exchange]) == hashlib.sha256(data.encode("utf-8")).hexdigest()
    trace = prepare_case(trace_case(*GOOD), redact=identity)
    assert trace.snapshot()["kind"] == "trace" and cases_hash([trace]) != cases_hash([exchange])


@pytest.mark.parametrize(
    "raw, location",
    [
        ({"kind": "other", **create_cart()}, "cases[0].kind"),
        ({"kind": "trace"}, "cases[0].trace"),
        ({**trace_case(*GOOD), "request": {}}, "cases[0].request"),
        ({**trace_case(*GOOD), "expect": "invalid"}, "cases[0].expect"),
        ({**trace_case(*GOOD), "enabled": "yes"}, "cases[0].enabled"),
        ({"kind": "trace", "trace": {"workflow": "w", "steps": []}}, "cases[0].trace.steps"),
        ({"kind": "trace", "trace": {"workflow": "w", "steps": [{"bogus": 1}]}}, "cases[0].trace.steps[0]"),
    ],
)
def test_a_trace_case_that_cannot_be_stored_names_the_place(raw: Dict[str, Any], location: str):
    with pytest.raises(ContractInvalidError) as caught:
        prepare_case(raw, redact=identity)
    assert caught.value.location == location


def test_a_trace_case_holds_at_most_max_trace_steps_calls():
    with pytest.raises(ContractTooLargeError) as caught:
        prepare_case(trace_case(*([create_cart()] * (MAX_TRACE_STEPS + 1))), redact=identity)
    assert caught.value.location == "cases[0].trace.steps"


def test_redact_trace_redacts_each_step_and_points_into_the_trace():
    def mark(exchange):
        out = json.loads(json.dumps(exchange))
        out["response"]["status"] = 299
        return out, ["/response/status"]

    trace = prepare_case(trace_case(*GOOD), redact=identity).exchange
    trace["steps"][1]["stepId"] = "addItem"
    redacted, pointers = redact_trace(mark, trace)
    assert pointers == ["/steps/0/response/status", "/steps/1/response/status", "/steps/2/response/status"]
    assert redacted["steps"][1]["stepId"] == "addItem" and redacted["steps"][0]["response"]["status"] == 299


def test_the_case_redactor_strips_credentials_from_every_step_and_keeps_an_unchanged_trace():
    call = add_item(7)
    call["request"]["headers"].append({"name": "Authorization", "value": "Bearer eyJhbGciOiJIUzI1NiJ9.e30.secret-part"})
    bound = BoundVersion(reference="project/shop/1.0.0", document=SPEC)
    stored = prepare_cases([trace_case(create_cart(7), call)], redact=build_case_redactor(bound))[0]
    header = stored.exchange["steps"][1]["request"]["headers"][1]
    assert header["value"] == "Bearer redacted-token"
    assert "/steps/1/request/headers/1/value" in stored.redactions
    row = _row(stored)
    again = prepare_cases([case_input(_case(row))], redact=build_case_redactor(bound, previous=[_case(row)]))[0]
    assert again.exchange == stored.exchange and again.redactions == stored.redactions


def _row(stored: StoredCase, position: int = 0) -> Dict[str, Any]:
    """A ``contract_case`` row of a stored case."""
    return {
        "id": f"case-{position}",
        "position": position,
        "kind": stored.kind,
        "name": stored.name,
        "exchange": stored.exchange,
        "expect": stored.expect,
        "operation_hint": stored.operation,
        "tags": list(stored.tags),
        "enabled": stored.enabled,
        "redactions": list(stored.redactions),
    }


def test_the_store_answers_a_trace_case_with_its_trace():
    case = _case(_row(prepare_case(trace_case(*GOOD), redact=identity)))
    assert case["kind"] == "trace" and case["exchange"] is None and case["trace"]["steps"]
    exchange = _case(_row(prepare_case({"name": "one", **create_cart()}, redact=identity)))
    assert exchange["kind"] == "exchange" and exchange["trace"] is None and exchange["exchange"]["request"]


def test_a_trace_case_is_edited_by_name_trace_tags_and_enabled():
    current = [_case(_row(prepare_case(trace_case(*GOOD), redact=identity)))]
    cases, _previous = update_case(current, "case-0", {"name": "Checkout", "enabled": False})
    stored = prepare_cases(cases, redact=identity)[0]
    assert (stored.name, stored.enabled, stored.kind) == ("Checkout", False, "trace")
    cases, _ = update_case(current, "case-0", {"trace": trace_doc(*BAD)})
    assert prepare_cases(cases, redact=identity)[0].exchange["steps"][1]["request"]["path"] == "/carts/8/items"
    with pytest.raises(ContractInvalidError) as caught:
        update_case(current, "case-0", {"request": {"method": "GET", "path": "/"}})
    assert "trace case" in str(caught.value)


def test_the_advice_of_a_trace_case_counts_the_calls_that_land():
    bound = BoundVersion(reference="project/shop/1.0.0", document=SPEC)
    lost = {"request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 404}}
    cases = [
        _case(_row(prepare_case(trace_case(*GOOD), redact=identity))),
        _case(_row(prepare_case(trace_case(create_cart(), lost), redact=identity), 1)),
    ]
    advice = case_advice(bound, cases)
    assert [(c["outcome"], c["resolved"]) for c in advice["cases"]] == [("trace", True), ("trace", False)]
    assert advice["cases"][1]["reason"] == "1 of 2 calls land on an operation of this version"
    assert advice["unresolved"] == 1


# ---------------------------------------------------------------------------------------- runs


def _snapshot() -> List[Dict[str, Any]]:
    """A revision mixing an exchange case and two trace cases (one passing, one failing)."""
    cases = [
        prepare_case({"name": "Create a cart", **create_cart()}, redact=identity),
        prepare_case(trace_case(*GOOD, name="Checkout works"), redact=identity),
        prepare_case(trace_case(*BAD, name="Checkout sends the wrong cart"), redact=identity),
    ]
    return [case.snapshot() for case in cases]


def _loader(calls: List[Any]):
    """A workflow reader that knows only :data:`FLOWS`."""

    def load(ref: str, workflow_id: str) -> LoadedWorkflow:
        calls.append((ref, workflow_id))
        if ref != FLOWS:
            raise CheckError(404, "contracts-trace-workflow-not-found", f"{ref} stores no workflow {workflow_id!r}.")
        return LoadedWorkflow(ref, "rev-flows", flow(), {}, {})

    return load


def _plan(cases: Any, loader: Any) -> RunPlan:
    contract = {"profile": "balanced", "mode": "provider", "ignore": [], "project": {"slug": "shop"}}
    policy, policy_out = build_policy(contract)
    target = {
        "version_id": "v1",
        "version_label": "1.0.0",
        "spec_ref": CHECK_SPEC.ref,
        "spec_sha256": spec_stamp(CHECK_SPEC),
    }
    return RunPlan(
        spec=CHECK_SPEC,
        target=target,
        policy=policy,
        policy_out=policy_out,
        cases=tuple(cases),
        disabled=0,
        today=TODAY,
        workflows=loader,
    )


def _run(calls: List[Any]) -> List[Dict[str, Any]]:
    cases, disabled = select_cases(_snapshot(), [])
    assert disabled == 0 and [case.kind for case in cases] == ["exchange", "trace", "trace"]
    return check_cases(_plan(cases, _loader(calls)), cases)


def test_a_contract_mixing_exchange_and_trace_cases_runs_and_reports_both():
    calls: List[Any] = []
    rows = _run(calls)
    assert [row["verdict"] for row in rows] == ["passed", "passed", "failed"]
    assert [row["operation"] is None for row in rows] == [False, True, True]
    assert calls == [(FLOWS, "checkout-flow"), (FLOWS, "checkout-flow")]
    trace = rows[2]["entry"]
    assert trace["kind"] == "trace" and trace["workflow"] == {
        "id": "checkout-flow",
        "ref": FLOWS,
        "revisionId": "rev-flows",
    }
    assert [step["stepId"] for step in trace["steps"]] == ["createCart", "addItem", "checkout"]
    assert trace["steps"][1]["checks"]["dataflow"] == "failed"
    finding = next(f for f in trace["findings"] if f["code"] == "workflow.dataflow.mismatch")
    assert finding["exchangePointer"] == "/steps/1/request/path" and finding["step"] == "addItem"
    assert (trace["index"], trace["caseIndex"]) == (2, 2)


def test_the_run_summary_and_coverage_read_trace_cases():
    entries = [row["entry"] for row in _run([])]
    summary = summary_of(entries)
    assert summary["byVerdict"] == {"passed": 2, "failed": 1, "unchecked": 0}
    assert summary["unresolved"] == 0 and [row["path"] for row in summary["byOperation"]] == ["/carts"]
    assert {row["code"]: row["errors"] for row in summary["byCode"]} == {"workflow.dataflow.mismatch": 1}
    covered = coverage_entries(entries)
    assert len(covered) == 1 + 3 + 3 and all("resolution" in entry for entry in covered)


def test_a_trace_case_whose_workflow_cannot_be_read_is_unchecked_with_the_reason():
    cases, _ = select_cases(
        [
            prepare_case(
                {"kind": "trace", "trace": trace_doc(*GOOD, revision="project/gone/1")}, redact=identity
            ).snapshot()
        ],
        [],
    )
    row = check_cases(_plan(cases, _loader([])), cases)[0]
    assert row["verdict"] == "unchecked" and "stores no workflow" in row["entry"]["reason"]
    unread = check_cases(_plan(cases, None), cases)[0]
    assert unread["verdict"] == "unchecked"


def test_a_trace_without_a_revision_is_read_from_the_run_version():
    calls: List[Any] = []
    no_revision = prepare_case(
        {"kind": "trace", "trace": {**trace_doc(*GOOD), "workflow": "checkout-flow"}}, redact=identity
    )
    cases, _ = select_cases([no_revision.snapshot()], [])
    check_cases(_plan(cases, _loader(calls)), cases)
    assert calls == [(CHECK_SPEC.ref, "checkout-flow")]


def test_every_run_export_renders_a_trace_case():
    rows = _run([])
    run = {
        "number": 3,
        "revision_number": 2,
        "trigger": "manual",
        "spec_ref": CHECK_SPEC.ref,
        "version_id": "v1",
        "version_label": "1.0.0",
        "profile": "balanced",
        "mode": "provider",
        "verdict": "failed",
        "counts": {},
        "report_extra": {},
    }
    report = run_report({"slug": "checkout", "name": "Checkout"}, run, rows)
    root = ElementTree.fromstring(render_junit(report).split("\n", 1)[1])
    case = root.findall(".//testcase")[2]
    assert case.get("classname") == "workflow checkout-flow" and case.find("failure") is not None
    assert "workflow.dataflow.mismatch" in case.find("failure").get("type")
    markdown = render_markdown(report)
    assert "→ workflow checkout-flow" in markdown and "| Call | Step |" in markdown
    results = json.loads(render_sarif(report))["runs"][0]["results"]
    dataflow = next(r for r in results if r["ruleId"].endswith("workflow.dataflow.mismatch"))
    assert dataflow["locations"][0]["physicalLocation"]["artifactLocation"]["uri"].startswith(FLOWS + "#")
    assert dataflow["properties"]["exchangeIndex"] == 2


# ------------------------------------------------------------------------------- contract files


def test_a_trace_case_round_trips_through_a_contract_file():
    stored = _case(_row(prepare_case(trace_case(*GOOD, name="Checkout", tags=["web"]), redact=identity)))
    settings = {"name": "Checkout", "project": "shop", "versionPolicy": "latest-published"}
    document = build_document(settings, [stored])
    entry = document["cases"][0]
    assert list(entry) == ["name", "kind", "tags", "trace"]
    assert entry["trace"]["workflow"] == {"id": "checkout-flow", "revision": FLOWS}
    assert "protocol" not in entry["trace"]["steps"][0] and "format" not in entry["trace"]
    assert schema_errors(document) == []
    externalized, files = externalize_cases(document)
    assert files == {} and externalized["cases"][0] == entry
    read = resolve_cases(read_document(json.loads(json.dumps(document))), read_file=lambda path: b"")
    again = prepare_cases(read, redact=identity)[0]
    assert again.exchange == stored["trace"] and again.kind == "trace" and again.tags == ("web",)
    assert build_document(settings, [_case(_row(again))]) == document


@pytest.mark.parametrize(
    "case, pointer",
    [
        ({"kind": "other", "request": {}}, "/cases/0/kind"),
        ({"kind": "trace"}, "/cases/0/trace"),
        ({"kind": "trace", "trace": {"workflow": "w", "steps": []}, "request": {}}, "/cases/0/request"),
    ],
)
def test_a_trace_case_in_a_file_is_checked_for_shape(case: Dict[str, Any], pointer: str):
    from app.contract_file import ContractFileError

    with pytest.raises(ContractFileError) as caught:
        read_document({"format": "apiome.contract/v1", "name": "x", "project": "p", "cases": [case]})
    assert caught.value.pointer == pointer
