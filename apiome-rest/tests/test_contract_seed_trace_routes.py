"""``POST …/contracts/{slug}/cases/from`` trace sources without a database — SCT-4.4 (#7395).

``source=workflow-run`` (the evidence of an ``apiome arazzo run``) and ``source=capture`` with
``workflow`` each propose one trace case, checked with the trace engine against the stored workflow.
The store, the evidence reads and the workflow reads are replaced with fixtures; nothing can write.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Optional

import pytest

from app import contract_seed_routes
from app.arazzo_workflow_persistence import WorkflowRow, WorkflowStepRow
from app.contract_check_service import CheckError
from app.contract_trace_service import LoadedWorkflow
from app.verification_evidence import EvidenceValidationError
from tests.test_contract_seed_routes import CONTRACT, SESSION, URL, client, seeded  # noqa: F401

RUN_ID = "00000000-0000-4000-8000-00000000e001"
VERSION_ID = "00000000-0000-4000-8000-0000000000f1"

#: The evidence of a run of ``browse`` against the pet-store mock: list, then read one pet.
RUN: Dict[str, Any] = {
    "id": RUN_ID,
    "outcome": "passed",
    "source": {"artifact_kind": "arazzo_workflow", "version_id": VERSION_ID, "workflow_id": "browse"},
    "operations": [
        {"sequence": 0, "case_id": "listPets", "operation_name": "listPets", "http_method": "GET",
         "http_path": "/pets", "actual_status": 200},
        {"sequence": 1, "case_id": "getPet", "operation_name": "getPet", "http_method": "GET",
         "http_path": "/pets/1", "actual_status": 200},
        {"sequence": 2, "case_id": "addPet", "operation_name": "addPet", "http_method": "POST",
         "http_path": "/pets", "actual_status": None},
    ],
}


@pytest.fixture(autouse=True)
def _no_workspace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have no database: the workspace has no Contracts settings (SCT-6.8)."""
    monkeypatch.setattr(
        "app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None
    )


def browse(*, status: str = "200") -> WorkflowRow:
    """listPets → getPet → addPet, each a status criterion."""
    return WorkflowRow(
        workflow_id="browse",
        steps=[
            WorkflowStepRow(step_id="listPets", order_index=0, operation_id="listPets",
                            success_criteria=[{"condition": "$statusCode == 200"}]),
            WorkflowStepRow(step_id="getPet", order_index=1, operation_id="getPet",
                            success_criteria=[{"condition": f"$statusCode == {status}"}]),
            WorkflowStepRow(step_id="addPet", order_index=2, operation_id="addPet",
                            success_criteria=[{"condition": "$statusCode == 201"}]),
        ],
    )


class _Evidence:
    """Stands in for a stored verification run (``get_run`` returns it)."""

    def __init__(self, record: Dict[str, Any]) -> None:
        self.record = record

    def model_dump(self, mode: str = "json") -> Dict[str, Any]:
        return self.record


@pytest.fixture
def traced(seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:  # noqa: F811
    """``seeded``, plus one evidence record, one stored workflow and the version's project."""
    seeded["grants"].add(("verification_evidence", "view"))
    seeded["run"] = RUN
    seeded["workflow"] = browse()
    seeded["project_slug"] = "petstore"
    seeded["loads"] = []

    def get_run(tenant_id: str, run_id: str) -> _Evidence:
        if run_id != RUN_ID:
            raise EvidenceValidationError("evidence-run-not-found", f"no verification run '{run_id}' in this tenant")
        return _Evidence(seeded["run"])

    def load_workflow(ref: str, workflow_id: str, *, tenant_id: str, database: Any) -> LoadedWorkflow:
        seeded["loads"].append((ref, workflow_id))
        if workflow_id != seeded["workflow"].workflow_id:
            raise CheckError(404, "contracts-trace-workflow-not-found", f"{ref} stores no workflow {workflow_id!r}.")
        return LoadedWorkflow(ref=ref, revision_id=VERSION_ID, workflow=seeded["workflow"], components={},
                              operations={})

    class _Db:
        execute_query = None

        def get_version_source_projection(self, version_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
            return {"project_slug": seeded["project_slug"]} if version_id == VERSION_ID else None

        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"cases/from touched db.{name}")

    monkeypatch.setattr(contract_seed_routes, "get_run", get_run)
    monkeypatch.setattr(contract_seed_routes, "load_workflow", load_workflow)
    monkeypatch.setattr(contract_seed_routes, "db", _Db())
    yield seeded


def _post(**params: Any) -> Any:
    return client.post(URL, params=params, content=b"")


def _only(review: Dict[str, Any]) -> Dict[str, Any]:
    assert review["summary"]["candidates"] == len(review["candidates"]) == 1
    return review["candidates"][0]


# ------------------------------------------------------------------------------- workflow-run


def test_a_workflow_run_becomes_one_trace_case_that_passes(traced: Dict[str, Any]) -> None:
    response = _post(source="workflow-run", run=RUN_ID)
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["source"] == "workflow-run" and review["reference"] == "project/petstore/latest-published"
    candidate = _only(review)
    case = candidate["case"]
    assert case["kind"] == "trace" and case["name"] == "Run of browse"
    assert case["trace"]["workflow"] == {"id": "browse", "revision": f"project/petstore/{VERSION_ID}"}
    assert case["trace"]["recorded"] == "status"
    assert [step["stepId"] for step in case["trace"]["steps"]] == ["listPets", "getPet"]
    assert candidate["origin"] == {
        "kind": "workflow-run",
        "run": RUN_ID,
        "outcome": "passed",
        "skipped_steps": ["addPet"],
    }
    assert candidate["calls"] == 2 and candidate["operation"] is None and candidate["in_contract"] is False
    # The step that never answered is missing from the trace, so the order check names it.
    assert candidate["check"]["format"] == "apiome.contract.trace-report/v1"
    assert [s["verdict"] for s in candidate["check"]["steps"]] == ["passed", "passed"]
    assert [f["code"] for f in candidate["check"]["order"]["findings"]] == ["workflow.step.missing"]
    assert traced["loads"] == [(f"project/petstore/{VERSION_ID}", "browse")]
    assert any("addPet" in note for note in review["notes"])
    assert review["summary"]["read"] == 3


def test_a_workflow_whose_criteria_changed_fails_on_the_changed_step(traced: Dict[str, Any]) -> None:
    traced["workflow"] = browse(status="201")
    candidate = _only(_post(source="workflow-run", run=RUN_ID).json())
    assert candidate["verdict"] == "failed"
    failed = [s for s in candidate["check"]["steps"] if s["verdict"] == "failed"]
    assert [s["stepId"] for s in failed] == ["getPet"]
    assert failed[0]["findings"][0]["code"] == "workflow.criteria.failed"


def test_a_trace_the_contract_already_holds_is_flagged(traced: Dict[str, Any]) -> None:
    case = _only(_post(source="workflow-run", run=RUN_ID).json())["case"]
    traced["cases"] = [{"kind": "trace", "exchange": case["trace"]}]
    assert _only(_post(source="workflow-run", run=RUN_ID).json())["in_contract"] is True


def test_workflow_run_needs_to_read_evidence(traced: Dict[str, Any]) -> None:
    traced["grants"].discard(("verification_evidence", "view"))
    assert _post(source="workflow-run", run=RUN_ID).status_code == 403


def test_workflow_run_needs_a_run(traced: Dict[str, Any]) -> None:
    response = _post(source="workflow-run")
    assert response.status_code == 422 and response.json()["detail"]["location"] == "run"


def test_an_unknown_run_is_404(traced: Dict[str, Any]) -> None:
    response = _post(source="workflow-run", run="nope")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "contracts-cases-from-run-not-found"


@pytest.mark.parametrize(
    ("record", "message"),
    [
        ({**RUN, "source": {"artifact_kind": "contract_suite"}}, "not an Arazzo workflow run"),
        ({**RUN, "operations": [dict(RUN["operations"][2])]}, "No step of the run received a response"),
    ],
)
def test_evidence_that_cannot_become_a_trace_is_422(
    traced: Dict[str, Any], record: Dict[str, Any], message: str
) -> None:
    traced["run"] = record
    response = _post(source="workflow-run", run=RUN_ID)
    assert response.status_code == 422 and message in response.json()["detail"]["message"]


def test_a_run_of_another_project_is_422(traced: Dict[str, Any]) -> None:
    traced["project_slug"] = "billing"
    response = _post(source="workflow-run", run=RUN_ID)
    assert response.status_code == 422 and "petstore" in response.json()["detail"]["message"]


def test_a_workflow_the_version_no_longer_stores_is_404(traced: Dict[str, Any]) -> None:
    traced["workflow"] = WorkflowRow(workflow_id="other", steps=[])
    response = _post(source="workflow-run", run=RUN_ID)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "contracts-trace-workflow-not-found"


# ------------------------------------------------------------------------------ capture + workflow


def test_a_capture_session_with_a_workflow_becomes_one_trace_case(traced: Dict[str, Any]) -> None:
    response = _post(source="capture", session=SESSION, workflow="browse")
    assert response.status_code == 200, response.text
    review = response.json()
    candidate = _only(review)
    trace = candidate["case"]["trace"]
    assert candidate["case"]["kind"] == "trace" and candidate["case"]["name"] == "Capture of browse"
    assert trace["workflow"] == {"id": "browse"} and "recorded" not in trace
    # Every kept call, in the order the mock received it — no stepIds: the engine maps them.
    assert [(s["request"]["method"], s["request"]["path"]) for s in trace["steps"]] == [
        ("GET", "/pets"),
        ("GET", "/pets/7"),
        ("GET", "/pets/7"),
        ("POST", "/pets"),
    ]
    assert all("stepId" not in step for step in trace["steps"])
    assert candidate["origin"]["kind"] == "capture" and candidate["origin"]["workflow"] == "browse"
    assert candidate["origin"]["calls"] == ["1", "2", "3", "8"]
    reasons = {item["reason"]: item["count"] for item in review["summary"]["skipped"]}
    assert reasons == {"protocol": 1, "chaos": 1, "rejected": 1, "off-spec": 1}
    # The second getPet call comes where the workflow expects addPet.
    assert "workflow.order.out-of-order" in [f["code"] for f in candidate["check"]["order"]["findings"]]
    # Without a revision the workflow is read from the contract's bound version.
    assert traced["loads"] == [("project/petstore/latest-published", "browse")]
    assert review["notes"][0].startswith("Calls of orders-ui@3.4.0") and review["reading"]["from_field_usage"] is False


def test_a_capture_trace_still_needs_to_read_capture_sessions(traced: Dict[str, Any]) -> None:
    traced["grants"].discard(("pacts", "view"))
    assert _post(source="capture", session=SESSION, workflow="browse").status_code == 403


@pytest.mark.parametrize(
    ("params", "location"),
    [
        ({"source": "har", "run": RUN_ID}, "run"),
        ({"source": "examples", "workflow": "browse"}, "workflow"),
        ({"source": "workflow-run", "run": RUN_ID, "workflow": "browse"}, "workflow"),
        ({"source": "capture", "session": SESSION, "workflow": " "}, "workflow"),
    ],
)
def test_run_and_workflow_belong_to_their_source(
    traced: Dict[str, Any], params: Dict[str, Any], location: str
) -> None:
    response = _post(**params)
    assert response.status_code == 422 and response.json()["detail"]["location"] == location


def test_the_trace_sources_are_in_the_openapi_document() -> None:
    from app.main import app

    operation = app.openapi()["paths"]["/v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/from"]["post"]
    names = {parameter["name"] for parameter in operation["parameters"]}
    assert {"run", "workflow"} <= names
    source = next(p for p in operation["parameters"] if p["name"] == "source")
    assert "workflow-run" in source["schema"]["enum"]


def test_nothing_is_written(traced: Dict[str, Any]) -> None:
    # ``seeded`` replaces every store writer with one that fails: both trace sources answer.
    assert _post(source="workflow-run", run=RUN_ID).status_code == 200
    assert _post(source="capture", session=SESSION, workflow="browse").status_code == 200
