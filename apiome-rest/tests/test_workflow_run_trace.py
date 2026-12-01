"""Traces from workflow runs — SCT-4.4 (#7395).

The run's ECA-1.3 evidence becomes an ``apiome.contract.trace/v1`` document
(:mod:`app.workflow_run_trace`), marked ``recorded: "status"``, and the trace engine checks such a
trace for what it kept. The acceptance criteria run end to end here: the real runner executes a
workflow against a mock, its evidence becomes a trace, and the trace is checked against the same
workflow (passes) and against one whose criteria changed (fails on the changed step).
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any, Dict, List

import pytest

from app.arazzo_workflow_persistence import WorkflowRow
from app.arazzo_workflow_run import evidence_operations
from app.contract_exchange import ExchangeParseError
from app.contract_trace import RECORDED_STATUS, parse_trace
from app.contract_trace_check import check_trace
from app.workflow_run_trace import WorkflowRunTraceError, trace_from_workflow_run
from tests.test_arazzo_workflow_run import PetStoreMock, _run, _three_step_workflow

TODAY = date(2026, 12, 1)
VERSION_ID = "00000000-0000-4000-8000-0000000000f1"

#: The pet store the runner's mock answers, as the workflow's steps call it.
PET = {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"}}}
SPEC: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1"},
    "paths": {
        "/pets": {
            "get": {
                "operationId": "findPets",
                "parameters": [{"name": "status", "in": "query", "schema": {"type": "string"}}],
                "responses": {
                    "200": {
                        "description": "ok",
                        "headers": {"X-Total": {"required": True, "schema": {"type": "integer"}}},
                        "content": {"application/json": {"schema": {"type": "array", "items": PET}}},
                    }
                },
            }
        },
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {
                    "200": {"description": "ok", "content": {"application/json": {"schema": PET}}},
                    "404": {"description": "missing"},
                },
            }
        },
        "/pets/{petId}/owner": {
            "get": {
                "operationId": "getOwner",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "string"}}],
                "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {}}}}},
            }
        },
    },
}


def evidence_of(report: Any, *, run_id: str = "run-1") -> Dict[str, Any]:
    """The evidence record a run report becomes, as ``GET /v1/verification-runs/{id}`` answers it."""
    operations = []
    for sequence, operation in enumerate(evidence_operations(report)):
        operations.append({"sequence": sequence, **operation.model_dump(mode="json")})
    return {
        "id": run_id,
        "outcome": report.outcome,
        "source": {"artifact_kind": "arazzo_workflow", "version_id": VERSION_ID, "workflow_id": report.workflow_id},
        "operations": operations,
    }


def recorded_run(workflow: WorkflowRow, mock: PetStoreMock) -> Dict[str, Any]:
    """Run ``workflow`` against ``mock`` with the real runner and return its evidence."""
    _plan, report = _run(workflow, mock)
    assert report is not None
    return evidence_of(report)


def check(trace: Dict[str, Any], workflow: WorkflowRow) -> Dict[str, Any]:
    """Check a trace document against ``workflow`` and the pet store."""
    return check_trace(parse_trace(trace), workflow, SPEC, today=TODAY)


def entry(report: Dict[str, Any], step_id: str) -> Dict[str, Any]:
    """The report entry of ``step_id``."""
    return next(item for item in report["steps"] if item["stepId"] == step_id)


# ------------------------------------------------------------------------------ acceptance criteria


def test_a_run_saved_as_a_trace_and_checked_against_the_same_workflow_passes():
    workflow = _three_step_workflow()
    built = trace_from_workflow_run(recorded_run(workflow, PetStoreMock()), revision=f"project/pets/{VERSION_ID}")
    report = check(built.trace, workflow)
    assert report["verdict"] == "passed", report
    assert report["recorded"] == RECORDED_STATUS
    assert [item["stepId"] for item in report["steps"]] == ["findPets", "getPet", "getOwner"]
    assert all(item["verdict"] == "passed" for item in report["steps"])
    assert report["order"]["verdict"] == "passed" and report["summary"]["byCode"] == {}


def test_against_a_workflow_whose_criteria_changed_it_fails_on_the_changed_step():
    workflow = _three_step_workflow()
    built = trace_from_workflow_run(recorded_run(workflow, PetStoreMock()))
    changed = copy.deepcopy(workflow)
    changed.steps[1].success_criteria[0] = {"condition": "$statusCode == 201"}
    report = check(built.trace, changed)
    assert report["verdict"] == "failed"
    assert entry(report, "getPet")["verdict"] == "failed"
    finding = next(f for f in entry(report, "getPet")["findings"] if f["code"] == "workflow.criteria.failed")
    assert finding["step"] == "getPet" and finding["specPointer"] == "/workflows/0/steps/1/successCriteria/0"
    assert entry(report, "findPets")["verdict"] == "passed" and entry(report, "getOwner")["verdict"] == "passed"


# ------------------------------------------------------------------------------------- the builder


def test_the_trace_names_each_step_with_its_method_path_and_status():
    workflow = _three_step_workflow()
    built = trace_from_workflow_run(recorded_run(workflow, PetStoreMock()), revision="project/pets/1.0.0")
    assert built.trace == {
        "format": "apiome.contract.trace/v1",
        "workflow": {"id": "adoptPet", "revision": "project/pets/1.0.0"},
        "inputs": {},
        "recorded": "status",
        "steps": [
            {"stepId": "findPets", "request": {"method": "GET", "path": "/pets"}, "response": {"status": 200}},
            {"stepId": "getPet", "request": {"method": "GET", "path": "/pets/7"}, "response": {"status": 200}},
            {"stepId": "getOwner", "request": {"method": "GET", "path": "/pets/7/owner"}, "response": {"status": 200}},
        ],
    }
    assert (built.version_id, built.workflow_id, built.skipped) == (VERSION_ID, "adoptPet", [])
    assert parse_trace(built.trace)["recorded"] == "status"


def test_without_a_revision_the_workflow_is_named_by_its_id_only():
    built = trace_from_workflow_run(recorded_run(_three_step_workflow(), PetStoreMock()))
    assert built.trace["workflow"] == {"id": "adoptPet"}


def test_steps_are_written_in_execution_order_and_a_step_without_a_response_is_left_out():
    run = {
        "source": {"artifact_kind": "arazzo_workflow", "workflow_id": "flow"},
        "operations": [
            {"sequence": 2, "case_id": "b#2", "operation_name": "b", "http_method": "get", "http_path": "x",
             "actual_status": 200},
            {"sequence": 0, "case_id": "a", "http_method": "POST", "http_path": "/a", "actual_status": 201},
            {"sequence": 1, "case_id": "b", "operation_name": "b", "http_method": "GET", "http_path": "/b",
             "actual_status": None},
        ],
    }
    built = trace_from_workflow_run(run)
    assert [(s["stepId"], s["request"]["path"]) for s in built.trace["steps"]] == [("a", "/a"), ("b", "/x")]
    assert built.trace["steps"][1]["request"]["method"] == "GET"
    assert built.skipped == ["b"]


@pytest.mark.parametrize(
    ("run", "message"),
    [
        ({"source": {"artifact_kind": "contract_suite"}, "operations": []}, "not an Arazzo workflow run"),
        ({"source": {"artifact_kind": "arazzo_workflow"}, "operations": []}, "does not name the workflow"),
        (
            {
                "source": {"artifact_kind": "arazzo_workflow", "workflow_id": "flow"},
                "operations": [{"case_id": "a", "http_method": "GET", "http_path": "/a", "actual_status": None}],
            },
            "No step of the run received a response",
        ),
    ],
)
def test_evidence_that_is_not_a_usable_workflow_run_is_refused(run: Dict[str, Any], message: str):
    with pytest.raises(WorkflowRunTraceError, match=message):
        trace_from_workflow_run(run)


def test_the_run_report_of_a_failed_run_still_becomes_a_trace():
    mock = PetStoreMock(name="Bella")
    workflow = _three_step_workflow()
    built = trace_from_workflow_run(recorded_run(workflow, mock))
    # The run stopped at getPet (its name criterion failed); the trace keeps what ran.
    assert [s["stepId"] for s in built.trace["steps"]] == ["findPets", "getPet"]


# -------------------------------------------------------------------------- the trace document


def test_recorded_accepts_status_only():
    trace = {"workflow": "flow", "recorded": "headers", "steps": [{"request": {"method": "GET", "path": "/"}}]}
    with pytest.raises(ExchangeParseError) as caught:
        parse_trace(trace)
    assert caught.value.location == "recorded"


def test_a_whole_trace_is_written_without_recorded():
    trace = parse_trace({"workflow": "flow", "steps": [{"request": {"method": "GET", "path": "/"}}]})
    assert "recorded" not in trace and list(trace) == ["format", "workflow", "inputs", "steps"]


# ------------------------------------------------------------------- checking a status-only trace


def status_trace(*statuses: int) -> Dict[str, Any]:
    """A status-only trace of the adoptPet workflow answering ``statuses``."""
    paths = ["/pets", "/pets/7", "/pets/7/owner"]
    ids = ["findPets", "getPet", "getOwner"]
    steps: List[Dict[str, Any]] = [
        {"stepId": ids[i], "request": {"method": "GET", "path": paths[i]}, "response": {"status": status}}
        for i, status in enumerate(statuses)
    ]
    return {"workflow": "adoptPet", "recorded": "status", "steps": steps}


def test_what_reads_headers_the_query_or_bodies_is_unchecked_not_failed():
    report = check(status_trace(200, 200, 200), _three_step_workflow())
    find = entry(report, "findPets")
    outcomes = {c["condition"]: c["outcome"] for c in find["criteria"]}
    assert outcomes == {
        "$statusCode == 200": "passed",
        "$response.header.X-Total >= 1": "unchecked",
        "$[?(@.status == 'available')]": "unchecked",
    }
    reasons = " ".join(u["reason"] for u in find["unchecked"])
    assert "Not recorded" in reasons
    assert "query parameter `status`" in reasons and "Output `petId`" in reasons
    # The response declares a body and a required header: not recorded, so not a finding.
    assert "`response.body.missing`" in reasons and "`response.header.required`" in reasons
    assert find["findings"] == [] and find["verdict"] == "passed"


def test_a_status_the_operation_does_not_declare_still_fails():
    report = check(status_trace(200, 418, 200), _three_step_workflow())
    codes = [f["code"] for f in entry(report, "getPet")["findings"]]
    assert "response.status.undeclared" in codes and report["verdict"] == "failed"


def test_path_parameters_are_still_compared():
    workflow = _three_step_workflow()
    workflow.steps[1].parameters = [{"name": "petId", "in": "path", "value": "$inputs.petId"}]
    report = check({**status_trace(200, 200, 200), "inputs": {"petId": "8"}}, workflow)
    finding = next(f for f in entry(report, "getPet")["findings"] if f["code"] == "workflow.dataflow.mismatch")
    assert (finding["expected"], finding["actual"]) == ("8", "7")


def test_a_criterion_on_a_body_cannot_fail_a_status_only_trace():
    workflow = _three_step_workflow(expect_name="Somebody else")
    report = check(status_trace(200, 200, 200), workflow)
    assert report["verdict"] == "passed"
    assert {c["outcome"] for c in entry(report, "getPet")["criteria"][1:]} == {"unchecked"}


def test_a_status_only_trace_keeps_its_marker_in_the_report_and_a_whole_one_does_not():
    whole = dict(status_trace(200, 200, 200))
    del whole["recorded"]
    assert "recorded" not in check(whole, _three_step_workflow())
    assert check(status_trace(200, 200, 200), _three_step_workflow())["recorded"] == "status"
