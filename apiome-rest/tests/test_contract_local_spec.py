"""Checks against a spec file that is not imported — SCT-5.7 (#7402).

* **Same findings.** Over the whole SCT-2.7 conformance corpus (OpenAPI 3.0, 3.1 and Swagger 2.0), a
  fixture's spec sent as ``spec_document`` gives the verdicts and finding codes of its golden file —
  the findings of the same spec checked as a version. For OpenAPI 3.x the report entries are equal
  in full (messages and pointers too); a Swagger 2.0 document is read through its OpenAPI 3
  rewrite, as an imported version is, so its spec pointers name the rewrite instead of the 2.0 text.
* **Split files.** A spec split across files and sent as an archive gives the findings of the same
  spec in one file.
* **Nothing is written.** A check against a sent spec reads and writes nothing in the database.
* **Refusals.** A document that is not OpenAPI, undecodable base64, an archive the intake refuses,
  a document over ``contracts_check_spec_max_bytes``, a spec with no operations.
* **Traces.** An Arazzo file and an OpenAPI file sent with a trace check give the report of the same
  workflow and spec stored as versions.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import zipfile
from typing import Any, Dict, Iterator
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.config import settings
from app.contract_check_service import (
    CODE_SPEC_UNREADABLE,
    CheckError,
    check_exchanges,
    parse_check_request,
)
from app.contract_local_spec import (
    CODE_SPEC_DOCUMENT_INVALID,
    CODE_SPEC_TOO_LARGE,
    LocalDocument,
    load_local_spec,
    load_local_workflow,
)
from app.contract_trace import parse_trace
from app.contract_trace_check import check_trace
from app.contract_trace_service import (
    CODE_SPEC_REQUIRED,
    CODE_WORKFLOW_NOT_FOUND,
    TraceCheckRequestBody,
    check_trace_request,
)
from app.contracts_limits import reset_contract_check_state
from app.main import app
from tests.contract_check_corpus import CORPUS_DAY, case_exchanges, golden_document, load_fixtures
from tests.test_contract_trace_check import CART, INPUTS, SPEC, TODAY, add_item, checkout, create_cart, flow

client = TestClient(app)

_TENANT = "11111111-1111-4111-8111-111111111111"
_AUTH = {"tenant_id": _TENANT, "user_id": "u1", "auth_method": "api_key"}
FIXTURES = load_fixtures()


@pytest.fixture(autouse=True)
def _no_workspace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have no database: the workspace has no Contracts settings (SCT-6.8)."""
    monkeypatch.setattr("app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None)


def _doc(spec: Any, name: str = "openapi.json") -> LocalDocument:
    """A one-file ``spec_document`` holding ``spec`` as JSON."""
    return LocalDocument(name=name, content=json.dumps(spec))


def _zip(members: Dict[str, str]) -> str:
    """A base64 zip of ``members``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in members.items():
            archive.writestr(path, text)
    return base64.b64encode(buffer.getvalue()).decode()


def _codes(cases: Any) -> list:
    """Each case's verdict and sorted finding codes."""
    return [(case["verdict"], sorted(f["code"] for f in case.get("findings", []))) for case in cases]


# ------------------------------------------------------------------------------- same findings


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.key)
def test_a_sent_spec_gives_the_findings_of_the_same_spec_as_a_version(fixture: Any) -> None:
    spec = load_local_spec(_doc(fixture.data["spec"]))
    report = check_exchanges(spec, case_exchanges(fixture), mode=fixture.mode, today=CORPUS_DAY)
    got = golden_document(fixture, report)
    want = json.loads(fixture.golden_path.read_text(encoding="utf-8"))
    assert got["verdict"] == want["verdict"]
    assert _codes(got["cases"]) == _codes(want["cases"])
    if not fixture.key.startswith("swagger20/"):
        assert got == want


def test_the_spec_is_named_local_and_stamped() -> None:
    spec = load_local_spec(_doc(SPEC, "shop.json"))
    assert spec.ref == "local/shop.json"
    assert spec.coordinates["kind"] == "local" and spec.coordinates["name"] == "shop.json"
    assert len(spec.coordinates["sha256"]) == 64
    assert spec.document["openapi"].startswith("3.2")
    assert load_local_spec(_doc(SPEC, "shop.json")).coordinates["sha256"] == spec.coordinates["sha256"]


def test_yaml_reads_as_json_does() -> None:
    from_yaml = load_local_spec(LocalDocument(name="shop.yaml", content=yaml.safe_dump(SPEC)))
    assert from_yaml.document == load_local_spec(_doc(SPEC)).document


def test_a_spec_split_across_files_gives_the_findings_of_the_same_spec_in_one_file() -> None:
    split = copy.deepcopy(SPEC)
    cart = split["paths"]["/carts"]["post"]["responses"]["201"]["content"]["application/json"]
    cart["schema"] = {"$ref": "schemas/cart.json"}
    archive = _zip(
        {
            "api/openapi.json": json.dumps(split),
            "api/schemas/cart.json": json.dumps(CART),
        }
    )
    sent = load_local_spec(LocalDocument(name="api.zip", archive=archive, root="api/openapi.json"))
    whole = load_local_spec(_doc(SPEC))
    broken = create_cart(7)
    broken["response"]["body"] = {"contentType": "application/json", "json": {"total": "x"}}
    exchanges = [create_cart(7), broken]
    reports = [check_exchanges(spec, exchanges, today=CORPUS_DAY) for spec in (sent, whole)]
    assert _codes(reports[0]["exchanges"]) == _codes(reports[1]["exchanges"])
    assert reports[0]["verdict"] == "failed"
    assert sent.coordinates["root"] == "api/openapi.json"


# ------------------------------------------------------------------------------------- refusals


def test_a_document_that_is_not_openapi_is_refused() -> None:
    with pytest.raises(CheckError) as caught:
        load_local_spec(LocalDocument(name="flow.yaml", content="arazzo: 1.0.0\ninfo: {title: x, version: '1'}\n"))
    assert caught.value.status_code == 422 and caught.value.code == CODE_SPEC_DOCUMENT_INVALID
    assert "flow.yaml" in str(caught.value)


@pytest.mark.parametrize(
    ("document", "status", "code"),
    [
        (LocalDocument(name="a.json", content="{not json"), 422, CODE_SPEC_DOCUMENT_INVALID),
        (LocalDocument(name="a.zip", archive="%%%not-base64%%%"), 422, CODE_SPEC_DOCUMENT_INVALID),
        (
            LocalDocument(name="a.zip", archive=base64.b64encode(b"not an archive").decode()),
            422,
            CODE_SPEC_DOCUMENT_INVALID,
        ),
        (
            LocalDocument(
                name="a.json",
                content=json.dumps({"openapi": "3.0.3", "info": {"title": "x", "version": "1"}, "paths": {}}),
            ),
            422,
            CODE_SPEC_UNREADABLE,
        ),
    ],
)
def test_unreadable_documents_are_refused_with_a_code(document: LocalDocument, status: int, code: str) -> None:
    with pytest.raises(CheckError) as caught:
        load_local_spec(document)
    assert (caught.value.status_code, caught.value.code) == (status, code)


def test_a_document_over_the_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "contracts_check_spec_max_bytes", 100)
    with pytest.raises(CheckError) as caught:
        load_local_spec(_doc(SPEC))
    assert (caught.value.status_code, caught.value.code) == (413, CODE_SPEC_TOO_LARGE)
    with pytest.raises(CheckError) as archived:
        load_local_spec(LocalDocument(name="a.zip", archive=_zip({"openapi.json": json.dumps(SPEC)})))
    assert archived.value.code == CODE_SPEC_TOO_LARGE


@pytest.mark.parametrize(
    "body",
    [
        {"spec": "project/shop/1.0.0", "spec_document": {"name": "a.json", "content": "{}"}},
        {},
        {"spec_document": {"name": "a.json"}},
        {"spec_document": {"name": "a.json", "content": "{}", "archive": "AA=="}},
        {"spec_document": {"name": "a.json", "content": "{}", "root": "a.json"}},
        {"spec_document": {"name": "a.json", "content": "{}", "path": "x"}},
    ],
)
def test_the_body_takes_exactly_one_spec(body: Dict[str, Any]) -> None:
    with pytest.raises(CheckError) as caught:
        parse_check_request(json.dumps({**body, "exchanges": []}).encode())
    assert caught.value.status_code == 422


# ------------------------------------------------------------------------------- over the route


@pytest.fixture
def authenticated() -> Iterator[None]:
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    reset_contract_check_state()
    yield
    app.dependency_overrides.clear()
    reset_contract_check_state()


def test_the_route_checks_a_sent_spec_and_writes_nothing(authenticated: None) -> None:
    database = MagicMock()
    with (
        patch("app.contract_check_routes.enforce_permission", return_value="u1"),
        patch("app.contract_check_routes.db", database),
        patch("app.contract_check_service.rendered_document") as rendered,
    ):
        answer = client.post(
            "/v1/tenants/acme/contracts/check",
            json={"spec_document": {"name": "shop.json", "content": json.dumps(SPEC)}, "exchanges": [create_cart(7)]},
        )
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert report["verdict"] == "passed" and report["spec"]["ref"] == "local/shop.json"
    assert report["spec"]["kind"] == "local"
    rendered.assert_not_called()
    assert database.mock_calls == []


def test_the_route_refuses_a_sent_document_with_its_code(authenticated: None) -> None:
    with patch("app.contract_check_routes.enforce_permission", return_value="u1"):
        answer = client.post(
            "/v1/tenants/acme/contracts/check",
            json={"spec_document": {"name": "x.json", "content": '{"hello": 1}'}, "exchanges": [create_cart(7)]},
        )
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == CODE_SPEC_DOCUMENT_INVALID


# ---------------------------------------------------------------------------------------- traces

#: The Arazzo document of :func:`tests.test_contract_trace_check.flow`.
ARAZZO: Dict[str, Any] = {
    "arazzo": "1.0.1",
    "info": {"title": "Checkout flows", "version": "1.0.0"},
    "sourceDescriptions": [{"name": "shop", "url": "./shop.json", "type": "openapi"}],
    "workflows": [
        {
            "workflowId": "checkout-flow",
            "steps": [
                {
                    "stepId": "createCart",
                    "operationId": "createCart",
                    "successCriteria": [{"condition": "$statusCode == 201"}],
                    "outputs": {"cartId": "$response.body#/id"},
                },
                {
                    "stepId": "addItem",
                    "operationId": "addItem",
                    "parameters": [
                        {"name": "id", "in": "path", "value": "$steps.createCart.outputs.cartId"},
                        {"name": "X-Trace", "in": "header", "value": "$inputs.traceId"},
                        {"name": "currency", "in": "query", "value": "EUR"},
                    ],
                    "requestBody": {
                        "contentType": "application/json",
                        "payload": {"sku": "$inputs.sku", "cart": "$steps.createCart.outputs.cartId"},
                    },
                },
                {
                    "stepId": "checkout",
                    "operationId": "checkout",
                    "requestBody": {
                        "payload": {"cartId": 0},
                        "replacements": [{"target": "/cartId", "value": "$steps.createCart.outputs.cartId"}],
                    },
                    "successCriteria": [
                        {"condition": "$statusCode == 201"},
                        {"context": "$response.body", "condition": "$.order", "type": "jsonpath"},
                    ],
                    "outputs": {"order": "$response.body#/order"},
                },
            ],
        }
    ],
}

_TRACE = {"workflow": "checkout-flow", "inputs": INPUTS, "steps": [create_cart(7), add_item(8), checkout(order=None)]}


def _trace_body(**fields: Any) -> TraceCheckRequestBody:
    return TraceCheckRequestBody.model_validate({"trace": _TRACE, **fields})


def test_a_sent_workflow_reads_as_the_stored_one() -> None:
    local = load_local_workflow(LocalDocument(name="flows.arazzo.json", content=json.dumps(ARAZZO)))
    assert local.ref == "local/flows.arazzo.json"
    stored = flow()
    sent = local.workflows[0]
    assert sent.workflow_id == stored.workflow_id
    assert [(s.step_id, s.operation_id, s.success_criteria, s.outputs, s.parameters) for s in sent.steps] == [
        (s.step_id, s.operation_id, s.success_criteria, s.outputs, s.parameters) for s in stored.steps
    ]


def test_a_sent_workflow_and_spec_give_the_report_of_the_stored_ones() -> None:
    database = MagicMock()
    body = _trace_body(
        workflow_document={"name": "flows.arazzo.json", "content": json.dumps(ARAZZO)},
        spec_document={"name": "shop.json", "content": json.dumps(SPEC)},
    )
    report, steps = check_trace_request(body, tenant_id=_TENANT, database=database, policy=None)
    stored = check_trace(parse_trace(_TRACE), flow(), SPEC, today=TODAY)
    assert steps == 3
    assert report["workflow"] == {"id": "checkout-flow", "ref": "local/flows.arazzo.json", "revisionId": None}
    assert report["spec"]["ref"] == "local/shop.json"
    assert report["verdict"] == stored["verdict"] == "failed"
    assert _codes(report["steps"]) == _codes(stored["steps"])
    assert database.mock_calls == []


def test_a_sent_workflow_needs_a_spec() -> None:
    body = _trace_body(workflow_document={"name": "flows.json", "content": json.dumps(ARAZZO)})
    with pytest.raises(CheckError) as caught:
        check_trace_request(body, tenant_id=_TENANT, database=MagicMock(), policy=None)
    assert caught.value.code == CODE_SPEC_REQUIRED and "spec_document" in str(caught.value)


def test_a_sent_workflow_without_the_traced_workflow_is_a_404() -> None:
    other = {**_TRACE, "workflow": "refund"}
    body = TraceCheckRequestBody.model_validate(
        {
            "trace": other,
            "workflow_document": {"name": "flows.json", "content": json.dumps(ARAZZO)},
            "spec_document": {"name": "shop.json", "content": json.dumps(SPEC)},
        }
    )
    with pytest.raises(CheckError) as caught:
        check_trace_request(body, tenant_id=_TENANT, database=MagicMock(), policy=None)
    assert caught.value.status_code == 404 and caught.value.code == CODE_WORKFLOW_NOT_FOUND
    assert "checkout-flow" in str(caught.value)


def test_a_sent_workflow_that_is_not_arazzo_is_refused() -> None:
    with pytest.raises(CheckError) as caught:
        load_local_workflow(LocalDocument(name="shop.json", content=json.dumps(SPEC)))
    assert caught.value.code == CODE_SPEC_DOCUMENT_INVALID


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"workflow": "project/f/1", "workflow_document": {"name": "f.json", "content": "{}"}},
        {"workflow": "project/f/1", "spec": "project/s/1", "spec_document": {"name": "s.json", "content": "{}"}},
    ],
)
def test_the_trace_body_takes_one_workflow_and_at_most_one_spec(fields: Dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _trace_body(**fields)
