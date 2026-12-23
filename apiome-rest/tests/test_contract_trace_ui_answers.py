"""Record the REST answers the workflow trace page's UI tests replay — SCT-6.6 (#7408).

``apiome-ui/tests/contracts-trace-ui.test.tsx`` and ``contracts-trace-model.test.ts`` replay them:

* ``workflows`` — the stored workflows of a version (the COA-1.5 read the picker uses);
* one ``check-trace`` answer per trace the page must explain: fully mapped, an unmapped call and a
  missing step, a failed success criterion, a data-flow mismatch, a retried step;
* the refusals the page words (``spec-required``);
* ``har`` — a capture with every kind of body, and the exchanges :func:`parse_trace_input` reads from
  it, which the page's own reader (used once a step is fixed by hand) must reproduce.

The routes are the real ones over a fake database, so this runs everywhere. Without
``RECORD_CONTRACT_UI_ANSWERS=1`` it checks that the recorded answers still match; with it, it
rewrites them.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterator
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.arazzo_workflow_persistence import WorkflowStepRow
from app.auth import validate_authentication
from app.contract_trace import parse_trace_input
from app.contracts_limits import reset_contract_check_state
from app.main import app
from tests.test_contract_trace_check import INPUTS, add_item, checkout, create_cart, flow
from tests.test_contract_trace_routes import _AUTH, _FLOWS, _FLOWS_REVISION, _SERVICE, _SHOP_VERSION, _URL, CHECK_SPEC

client = TestClient(app)

ANSWERS = Path(__file__).resolve().parents[2] / "apiome-ui" / "tests" / "fixtures" / "contracts-trace-answers.json"

_OPERATIONS = (
    ("POST", "/carts", "createCart"),
    ("POST", "/carts/{id}/items", "addItem"),
    ("POST", "/checkout", "checkout"),
)


def _workflow() -> Any:
    """The checkout workflow, ending in a step that calls another workflow."""
    workflow = flow()
    workflow.summary = "Buy the items in a cart"
    workflow.steps.append(
        WorkflowStepRow(
            step_id="sendReceipt",
            order_index=3,
            resolution_status="not_applicable",
            resolution_reason=None,
            extras={"workflowId": "notify"},
        )
    )
    for position in range(len(_OPERATIONS)):
        workflow.steps[position].resolved_path_operation_id = f"op-{position}"
        workflow.steps[position].resolution_status = "resolved"
        workflow.steps[position].resolution_reason = None
    return workflow


def _operations() -> Dict[str, Dict[str, Any]]:
    """What the workflow's steps resolved to."""
    return {
        f"op-{position}": {
            "path_operation_id": f"op-{position}",
            "method": method,
            "path": path,
            "path_id": f"path-{position}",
            "operation_id": operation_id,
            "version_id": _SHOP_VERSION,
            "version_label": "1.0.0",
            "project_id": "p-shop",
            "project_name": "Shop",
            "project_publishable": True,
        }
        for position, (method, path, operation_id) in enumerate(_OPERATIONS)
    }


@pytest.fixture
def database() -> Iterator[MagicMock]:
    """The workflow store and the spec reads, faked under the real routes."""
    fake = MagicMock()
    fake.load_arazzo_workflows.side_effect = lambda **_: [_workflow()]
    fake.get_arazzo_components.return_value = {}
    fake.get_arazzo_step_operations.side_effect = lambda **_: _operations()
    fake.get_arazzo_source_context.return_value = {"source_descriptions": [], "report": None}
    fake.get_version_for_tenant.return_value = {"project_id": "p-flows"}
    fake.get_version_source_projection.return_value = {"project_slug": "shop", "id": "p-shop"}
    # No contract settings row: the workspace's defaults, so no ignore rule (SCT-9).
    fake.execute_query.return_value = []
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    reset_contract_check_state()
    with (
        patch("app.arazzo_workflow_routes.db", fake),
        patch("app.contract_trace_routes.db", fake),
        patch("app.contract_trace_routes.enforce_permission", return_value="u1"),
        patch(f"{_SERVICE}.resolve_reference_revision", return_value=(None, {"id": "p-flows"}, _FLOWS_REVISION)),
        patch(f"{_SERVICE}.spec_for_revision", return_value=CHECK_SPEC),
    ):
        yield fake
    app.dependency_overrides.clear()
    reset_contract_check_state()


def _har() -> str:
    """A capture holding every kind of body the HAR reader classifies."""

    def entry(request: Dict[str, Any], response: Dict[str, Any]) -> Dict[str, Any]:
        return {"request": request, "response": response}

    url = "https://shop.example.com"
    json_headers = [{"name": ":method", "value": "POST"}, {"name": "Content-Type", "value": "application/json"}]
    entries = [
        entry(
            {
                "method": "post",
                "url": f"{url}/carts?ref=a%20b",
                "headers": json_headers,
                "postData": {"mimeType": "application/json", "text": '{"sku":"A-1","é":1}'},
            },
            {"status": 201, "headers": [], "content": {"mimeType": "application/json", "text": '{"id":7}'}},
        ),
        entry(
            {
                "method": "POST",
                "url": f"{url}/form",
                "headers": [],
                "postData": {
                    "mimeType": "application/x-www-form-urlencoded",
                    "params": [{"name": "a b", "value": "1&2~*"}, {"name": "c", "value": "é(x)!'"}],
                },
            },
            {
                "status": 200,
                "headers": [],
                "content": {
                    "mimeType": "application/json",
                    "encoding": "base64",
                    "text": base64.b64encode(b'{"ok":true}').decode(),
                },
            },
        ),
        entry(
            {
                "method": "POST",
                "url": f"{url}/upload",
                "headers": [{"name": "X-N", "value": 5}],
                "postData": {
                    "mimeType": "multipart/form-data; boundary=xyz",
                    "params": [{"name": "f", "fileName": "a.txt", "contentType": "text/plain", "value": "hi"}],
                },
            },
            {
                "status": 200,
                "headers": [],
                "content": {
                    "mimeType": "image/png",
                    "encoding": "base64",
                    "text": base64.b64encode(b"\x89PNG\x00\xff").decode(),
                },
            },
        ),
        entry(
            {"method": "GET", "url": f"{url}/broken", "headers": [], "postData": {"mimeType": "x-unknown", "text": ""}},
            {"status": 200, "headers": [], "content": {"mimeType": "application/json", "text": "{not json"}},
        ),
        entry(
            {
                "method": "PUT",
                "url": f"{url}/raw",
                "headers": [],
                "postData": {"mimeType": "x-unknown", "text": "plain"},
            },
            {"status": 0, "headers": [], "content": {}},
        ),
    ]
    return json.dumps({"log": {"version": "1.2", "entries": entries}}, ensure_ascii=False)


def test_record_or_compare_trace_ui_answers(database: MagicMock) -> None:
    answers: Dict[str, Any] = {}
    workflows = client.get(f"/v1/workflows/acme/versions/{_FLOWS_REVISION}")
    answers["workflows"] = {"status": workflows.status_code, "body": workflows.json()}

    failed_checkout = checkout()
    failed_checkout["response"] = {"status": 201, "body": {"contentType": "application/json", "json": {}}}
    ping = {"request": {"method": "GET", "path": "/health"}, "response": {"status": 200}}
    traces = {
        "mapped": [create_cart(), add_item(), checkout()],
        "unmapped": [create_cart(), ping, add_item()],
        "criterion": [create_cart(), add_item(), failed_checkout],
        "dataflow": [create_cart(7), add_item(8), checkout()],
        "retried": [create_cart(status=503), {"stepId": "createCart", **create_cart()}, add_item(), checkout()],
    }
    for name, calls in traces.items():
        trace = {"format": "apiome.contract.trace/v1", "workflow": "checkout-flow", "inputs": INPUTS, "steps": calls}
        response = client.post(_URL, json={"workflow": _FLOWS, "trace": trace})
        answers[name] = {"trace": trace, "status": response.status_code, "body": response.json()}

    database.get_arazzo_step_operations.side_effect = lambda **_: {}
    refused = client.post(_URL, json={"workflow": _FLOWS, "trace": answers["mapped"]["trace"]})
    answers["spec-required"] = {"status": refused.status_code, "body": {"detail": refused.json()["detail"]}}

    har = _har()
    answers["har"] = {"capture": json.loads(har), "steps": parse_trace_input(har, workflow="checkout-flow")["steps"]}

    assert {name: answers[name]["body"]["verdict"] for name in traces} == {
        "mapped": "passed",
        "unmapped": "failed",
        "criterion": "failed",
        "dataflow": "failed",
        "retried": "passed",
    }
    assert answers["workflows"]["status"] == 200 and answers["spec-required"]["status"] == 422
    text = json.dumps(answers, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.environ.get("RECORD_CONTRACT_UI_ANSWERS") == "1":
        ANSWERS.write_text(text, encoding="utf-8")
        return
    assert ANSWERS.is_file(), f"{ANSWERS} is missing: record with RECORD_CONTRACT_UI_ANSWERS=1"
    assert ANSWERS.read_text(encoding="utf-8") == text, "the answers changed: record with RECORD_CONTRACT_UI_ANSWERS=1"
