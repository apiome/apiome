"""``POST /v1/tenants/{t}/contracts/check-trace`` — SCT-4.3 (#7394).

The service (:mod:`app.contract_trace_service`) is tested with a fake database: the workflow read
(COA-1.5), the spec named or inferred from the steps, every refusal. The route is tested over HTTP:
each ``Accept`` format, the permission before anything is read, the count. The renderings of one
trace report are goldens (``tests/golden/contract_trace_report``; regenerate with
``UPDATE_CONTRACT_TRACE_GOLDENS=1``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterator, Optional
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.contract_check_service import CheckError, CheckSpec, build_policy
from app.contract_trace import parse_trace
from app.contract_trace_check import check_trace
from app.contract_trace_report import (
    render_trace_junit,
    render_trace_markdown,
    render_trace_report,
    render_trace_sarif,
    step_table,
    trace_findings,
)
from app.contract_trace_service import (
    CODE_SPEC_REQUIRED,
    CODE_WORKFLOW_NOT_FOUND,
    LoadedWorkflow,
    TraceCheckRequestBody,
    check_trace_request,
    load_workflow,
    parse_trace_check_request,
    read_trace,
    report_header,
    trace_spec,
)
from app.contracts_limits import check_counts, reset_contract_check_state
from app.main import app
from app.permissions import Action, Resource
from tests.test_contract_trace_check import INPUTS, SPEC, TODAY, add_item, checkout, create_cart, flow

client = TestClient(app)

_URL = "/v1/tenants/acme/contracts/check-trace"
_SERVICE = "app.contract_trace_service"
_TENANT = "11111111-1111-4111-8111-111111111111"
_AUTH = {"tenant_id": _TENANT, "user_id": "u1", "auth_method": "api_key"}
_SHOP_VERSION = "22222222-2222-4222-8222-222222222222"
_FLOWS_REVISION = "33333333-3333-4333-8333-333333333333"
_FLOWS = "project/checkout-flows/1.0.0"

CHECK_SPEC = CheckSpec(
    ref="project/shop/1.0.0",
    document=SPEC,
    coordinates={"kind": "project", "artifactSlug": "shop", "revisionId": _SHOP_VERSION, "versionLabel": "1.0.0"},
)
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_trace_report"
UPDATE = os.environ.get("UPDATE_CONTRACT_TRACE_GOLDENS") == "1"


@pytest.fixture(autouse=True)
def _no_workspace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have no database: the workspace has no Contracts settings (SCT-6.8)."""
    monkeypatch.setattr(
        "app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None
    )


def _workflow():
    """The checkout workflow, its steps resolved into the shop version."""
    workflow = flow()
    for position, step in enumerate(workflow.steps):
        step.resolved_path_operation_id = f"op-{position}"
    return workflow


def _database(operations: Optional[Dict[str, Dict[str, Any]]] = None) -> MagicMock:
    """A fake database: one stored workflow, its components and the operations its steps resolved to."""
    database = MagicMock()
    database.load_arazzo_workflows.return_value = [_workflow()]
    database.get_arazzo_components.return_value = {}
    database.get_arazzo_step_operations.return_value = (
        operations
        if operations is not None
        else {
            f"op-{i}": {"version_id": _SHOP_VERSION, "project_id": "p-shop", "version_label": "1.0.0"} for i in range(3)
        }
    )
    database.get_version_source_projection.return_value = {"project_slug": "shop", "id": "p-shop"}
    return database


def _trace(*calls: Dict[str, Any]) -> Dict[str, Any]:
    """A trace document of ``calls`` for the checkout workflow."""
    return {"workflow": "checkout-flow", "inputs": INPUTS, "steps": list(calls)}


BODY: Dict[str, Any] = {"workflow": _FLOWS, "trace": _trace(create_cart(7), add_item(8), checkout(order=None))}


@pytest.fixture(autouse=True)
def authenticated() -> Iterator[None]:
    """Every request is the test principal; counts and budgets start empty."""
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    reset_contract_check_state()
    yield
    app.dependency_overrides.clear()
    reset_contract_check_state()


@pytest.fixture
def resolved() -> Iterator[MagicMock]:
    """The workflow reference resolves to :data:`_FLOWS_REVISION`; spec reads return :data:`CHECK_SPEC`."""
    with (
        patch(f"{_SERVICE}.resolve_reference_revision", return_value=(None, {"id": "p-flows"}, _FLOWS_REVISION)) as ref,
        patch(f"{_SERVICE}.load_spec", return_value=CHECK_SPEC) as load,
        patch(f"{_SERVICE}.spec_for_revision", return_value=CHECK_SPEC) as inferred,
    ):
        ref.load = load
        ref.inferred = inferred
        yield ref


def _body(**overrides: Any) -> TraceCheckRequestBody:
    """A validated request."""
    return TraceCheckRequestBody.model_validate({**BODY, **overrides})


# ------------------------------------------------------------------------------- the service


def test_the_workflow_is_read_from_the_version_the_reference_names(resolved: MagicMock) -> None:
    database = _database()
    loaded = load_workflow(_FLOWS, "checkout-flow", tenant_id=_TENANT, database=database)
    assert loaded.revision_id == _FLOWS_REVISION and loaded.workflow.workflow_id == "checkout-flow"
    database.load_arazzo_workflows.assert_called_once_with(tenant_id=_TENANT, version_id=_FLOWS_REVISION)
    database.get_arazzo_step_operations.assert_called_once_with(
        tenant_id=_TENANT, path_operation_ids=["op-0", "op-1", "op-2"]
    )


def test_an_unknown_workflow_is_a_404_naming_what_is_stored(resolved: MagicMock) -> None:
    with pytest.raises(CheckError) as caught:
        load_workflow(_FLOWS, "nope", tenant_id=_TENANT, database=_database())
    assert (caught.value.status_code, caught.value.code) == (404, CODE_WORKFLOW_NOT_FOUND)
    assert "checkout-flow" in caught.value.message


def test_the_spec_is_the_one_named_or_the_one_the_steps_resolved_to(resolved: MagicMock) -> None:
    loaded = load_workflow(_FLOWS, "checkout-flow", tenant_id=_TENANT, database=_database())
    assert trace_spec(loaded, "project/shop/2.0.0", tenant_id=_TENANT, database=_database()) is CHECK_SPEC
    assert resolved.load.call_args.args[0] == "project/shop/2.0.0"
    trace_spec(loaded, None, tenant_id=_TENANT, database=_database())
    assert resolved.inferred.call_args.args[:2] == ("project/shop/1.0.0", _SHOP_VERSION)
    assert resolved.inferred.call_args.kwargs["artifact"] == {"id": "p-shop", "slug": "shop"}


@pytest.mark.parametrize(
    "operations, why",
    [
        ({}, "none of the workflow's steps resolved"),
        ({"op-0": {"version_id": "v1"}, "op-1": {"version_id": "v2"}}, "call 2 versions"),
    ],
)
def test_a_spec_that_cannot_be_told_must_be_named(resolved: MagicMock, operations: Dict[str, Any], why: str) -> None:
    database = _database(operations)
    loaded = load_workflow(_FLOWS, "checkout-flow", tenant_id=_TENANT, database=database)
    with pytest.raises(CheckError) as caught:
        trace_spec(loaded, None, tenant_id=_TENANT, database=database)
    assert (caught.value.status_code, caught.value.code) == (422, CODE_SPEC_REQUIRED)
    assert caught.value.extra["location"] == "spec" and why in caught.value.message


def _har(*entries: tuple) -> str:
    """A HAR capture of ``(method, url, status)`` entries."""
    return json.dumps(
        {
            "log": {
                "entries": [
                    {
                        "request": {"method": method, "url": url, "headers": []},
                        "response": {
                            "status": status,
                            "headers": [],
                            "content": {"mimeType": "text/plain", "text": ""},
                        },
                    }
                    for method, url, status in entries
                ]
            }
        }
    )


def test_read_trace_takes_a_document_trace_json_or_a_har() -> None:
    assert read_trace(_body())["workflow"] == {"id": "checkout-flow"}
    text = TraceCheckRequestBody.model_validate({"workflow": _FLOWS, "input": json.dumps(BODY["trace"])})
    assert len(read_trace(text)["steps"]) == 3
    har = _har(("POST", "https://shop.example.com/carts", 201), ("GET", "https://shop.example.com/app.js", 200))
    body = TraceCheckRequestBody.model_validate(
        {
            "workflow": _FLOWS,
            "workflow_id": "checkout-flow",
            "input": har,
            "inputs": {"sku": "A"},
            "har_methods": ["POST"],
        }
    )
    trace = read_trace(body)
    assert trace["inputs"] == {"sku": "A"} and [s["request"]["method"] for s in trace["steps"]] == ["POST"]


@pytest.mark.parametrize(
    "overrides, status, code",
    [
        ({"workflow_id": "other"}, 422, "contracts-check-request-invalid"),
        ({"inputs": {"a": 1}}, 422, "contracts-check-input-unreadable"),
        ({"trace": {"workflow": "w", "steps": [create_cart()], "x": 1}}, 422, "contracts-check-input-unreadable"),
        ({"trace": {"workflow": "w", "steps": [create_cart()] * 5001}}, 413, "contracts-check-limit-exceeded"),
    ],
)
def test_read_trace_refuses_with_a_code(overrides: Dict[str, Any], status: int, code: str) -> None:
    with pytest.raises(CheckError) as caught:
        read_trace(_body(**overrides))
    assert (caught.value.status_code, caught.value.code) == (status, code)


def test_a_har_without_a_workflow_id_is_refused() -> None:
    body = TraceCheckRequestBody.model_validate(
        {"workflow": _FLOWS, "input": _har(("GET", "https://a.example/x", 200))}
    )
    with pytest.raises(CheckError) as caught:
        read_trace(body)
    assert caught.value.extra["reason"] == "OPTION_INVALID"


@pytest.mark.parametrize(
    "data, location",
    [
        (b"nope", None),
        (json.dumps({"workflow": _FLOWS}).encode(), None),
        (json.dumps({"workflow": _FLOWS, "trace": {}, "input": "x"}).encode(), None),
        (json.dumps({"workflow": _FLOWS, "trace": {}, "bogus": 1}).encode(), "bogus"),
    ],
)
def test_the_body_is_validated(data: bytes, location: Any) -> None:
    with pytest.raises(CheckError) as caught:
        parse_trace_check_request(data)
    assert caught.value.code == "contracts-check-request-invalid"
    assert caught.value.extra.get("location") == location


def test_the_report_names_the_spec_and_the_workflow(resolved: MagicMock) -> None:
    body = _body()
    report, steps = check_trace_request(body, tenant_id=_TENANT, database=_database(), policy=build_policy(body))
    assert steps == 3 and list(report)[:3] == ["format", "spec", "workflow"]
    assert report["workflow"] == {"id": "checkout-flow", "ref": _FLOWS, "revisionId": _FLOWS_REVISION}
    assert report["spec"]["ref"] == "project/shop/1.0.0" and report["verdict"] == "failed"


# ------------------------------------------------------------------------------ renderings


def _golden_report() -> Dict[str, Any]:
    """The golden trace: a retry, a data-flow mismatch, an unmet criterion and an extra call."""
    workflow = flow()
    workflow.steps[0].on_failure = [{"type": "retry", "retryLimit": 1}]
    trace = parse_trace(_trace(create_cart(status=503), create_cart(7), add_item(8), checkout(order=None), checkout()))
    report = check_trace(trace, workflow, SPEC, today=TODAY)
    return report_header(report, CHECK_SPEC, LoadedWorkflow(_FLOWS, _FLOWS_REVISION, workflow, {}, {}))


@pytest.mark.parametrize(
    "name, render",
    [
        ("report.json", lambda r: json.dumps(r, indent=2, sort_keys=True, ensure_ascii=False) + "\n"),
        ("report.junit.xml", render_trace_junit),
        ("report.md", render_trace_markdown),
        ("report.sarif.json", render_trace_sarif),
    ],
)
def test_golden(name: str, render: Any) -> None:
    """Each rendering of the golden trace equals its committed file."""
    text = render(_golden_report())
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{name} drifted; regenerate with UPDATE_CONTRACT_TRACE_GOLDENS=1"


def test_the_golden_trace_goes_through_every_path() -> None:
    report = _golden_report()
    verdicts = {(s["verdict"], s["superseded"]) for s in report["steps"]}
    assert {("failed", True), ("passed", False), ("failed", False)} <= verdicts
    assert report["order"]["findings"] and report["verdict"] == "failed"


def test_the_renderings_agree() -> None:
    report = _golden_report()
    root = ElementTree.fromstring(render_trace_junit(report).split("\n", 1)[1])
    cases = root.findall(".//testcase")
    assert len(cases) == len(report["steps"]) + 1 and cases[-1].get("name") == "order and completeness"
    failed = sum(1 for s in report["steps"] if s["verdict"] == "failed" and not s["superseded"])
    assert root.get("failures") == str(failed) and root.get("skipped") == "1"
    markdown = render_trace_markdown(report)
    assert markdown.startswith("## Trace check: failed") and "| Call | Step |" in markdown
    assert "superseded" in markdown and "### Order and completeness" in markdown
    results = json.loads(render_trace_sarif(report))["runs"][0]["results"]
    assert len(results) == len([f for f in trace_findings(report) if "ignored" not in f])
    paths = {r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"].split("#")[0] for r in results}
    assert _FLOWS in paths


def test_trace_findings_point_into_the_trace_and_skip_superseded_attempts() -> None:
    report = _golden_report()
    findings = trace_findings(report)
    assert findings and all(f["exchangePointer"].startswith("/steps") for f in findings)
    superseded = {s["exchange"] for s in report["steps"] if s["superseded"]}
    assert not any(f["exchangePointer"].startswith(f"/steps/{n}/") for f in findings for n in superseded)
    assert step_table([]) == []


def test_render_trace_report_picks_the_format() -> None:
    report = _golden_report()
    assert render_trace_report(report, "json")[1] == "application/json"
    assert render_trace_report(report, "markdown")[0].startswith("## Trace check")


# --------------------------------------------------------------------------------- the route


@pytest.fixture
def allowed(resolved: MagicMock) -> Iterator[MagicMock]:
    """versions:view is granted; the database is :func:`_database`."""
    with (
        patch("app.contract_trace_routes.enforce_permission", return_value="u1") as enforce,
        patch("app.contract_trace_routes.db", _database()),
    ):
        yield enforce


def test_the_route_answers_the_json_report(allowed: MagicMock) -> None:
    response = client.post(_URL, json=BODY)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["format"] == "apiome.contract.trace-report/v1" and report["verdict"] == "failed"
    assert "workflow.dataflow.mismatch" in {f["code"] for s in report["steps"] for f in s["findings"]}
    assert allowed.call_args.args[2:] == (Resource.VERSIONS, Action.VIEW)
    assert check_counts()["check-trace"]["ok"] == 1


@pytest.mark.parametrize(
    "accept, starts",
    [("application/junit+xml", "<?xml"), ("text/markdown", "## Trace check: failed"), ("application/sarif+json", "{")],
)
def test_the_route_renders_each_format(allowed: MagicMock, accept: str, starts: str) -> None:
    response = client.post(_URL, json=BODY, headers={"Accept": accept})
    assert response.status_code == 200 and response.text.startswith(starts)
    assert response.headers["content-type"].startswith(accept)


def test_the_route_turns_a_refusal_into_the_error_envelope(allowed: MagicMock) -> None:
    response = client.post(_URL, json={**BODY, "workflow_id": "nope"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "contracts-check-request-invalid"
    assert check_counts()["check-trace"]["invalid"] == 1


def test_the_permission_is_checked_before_anything_is_read(resolved: MagicMock) -> None:
    database = _database()
    with (
        patch("app.contract_trace_routes.enforce_permission", side_effect=HTTPException(status_code=403)),
        patch("app.contract_trace_routes.db", database),
    ):
        assert client.post(_URL, json=BODY).status_code == 403
    database.load_arazzo_workflows.assert_not_called()


def test_the_route_is_in_the_openapi_document() -> None:
    operation = app.openapi()["paths"]["/v1/tenants/{tenant_slug}/contracts/check-trace"]["post"]
    assert operation["summary"] == "Check a workflow trace"
    assert set(operation["responses"]["200"]["content"]) >= {"application/json", "text/markdown"}
