"""The trace check engine — SCT-4.2 (#7393).

A passing and a failing fixture for each of the four checks (operation, success criteria, data
flow and outputs, order and completeness), plus what cannot be evaluated (``unchecked`` with the
reason), retries, credentials, profiles and ignore rules.
"""

from __future__ import annotations

import copy
from datetime import date
from typing import Any, Dict, List, Optional

from app.arazzo_workflow_persistence import WorkflowRow, WorkflowStepRow
from app.contract_check_findings import RULES
from app.contract_check_policy import parse_policy
from app.contract_trace import parse_trace
from app.contract_trace_check import REPORT_FORMAT, check_trace

TODAY = date(2026, 12, 1)

CART = {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}, "total": {"type": "number"}}}
SPEC: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Shop", "version": "1"},
    "paths": {
        "/carts": {
            "post": {
                "operationId": "createCart",
                "responses": {
                    "201": {"description": "ok", "content": {"application/json": {"schema": CART}}},
                    "503": {"description": "busy"},
                },
            }
        },
        "/carts/{id}/items": {
            "post": {
                "operationId": "addItem",
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}},
                    {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                    {"name": "currency", "in": "query", "schema": {"type": "string"}},
                ],
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["sku"],
                                "properties": {"sku": {"type": "string"}, "cart": {"type": "integer"}},
                            }
                        }
                    }
                },
                "responses": {"201": {"description": "ok"}, "409": {"description": "conflict"}},
            }
        },
        "/checkout": {
            "post": {
                "operationId": "checkout",
                "requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}},
                "responses": {
                    "201": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"order": {"type": "string"}}}
                            }
                        },
                    }
                },
            }
        },
    },
}


def json_body(value: Any) -> Dict[str, Any]:
    """An exchange body holding ``value`` as JSON."""
    return {"contentType": "application/json", "json": value}


def create_cart(cart_id: int = 7, status: int = 201) -> Dict[str, Any]:
    """The recorded ``createCart`` call, answering ``cart_id``."""
    response: Dict[str, Any] = {"status": status}
    if status == 201:
        response["body"] = json_body({"id": cart_id, "total": 0})
    return {"request": {"method": "POST", "path": "/carts"}, "response": response}


def add_item(
    cart_id: Any = 7,
    *,
    sku: str = "A-1",
    cart: Any = 7,
    trace_id: str = "t-1",
    currency: str = "EUR",
    status: int = 201,
):
    """The recorded ``addItem`` call for ``cart_id``."""
    return {
        "request": {
            "method": "POST",
            "path": f"/carts/{cart_id}/items",
            "query": [{"name": "currency", "value": currency}],
            "headers": [{"name": "X-Trace", "value": trace_id}],
            "body": json_body({"sku": sku, "cart": cart}),
        },
        "response": {"status": status},
    }


def checkout(cart_id: Any = 7, order: Optional[str] = "o-1") -> Dict[str, Any]:
    """The recorded ``checkout`` call."""
    body = {} if order is None else {"order": order}
    return {
        "request": {"method": "POST", "path": "/checkout", "body": json_body({"cartId": cart_id})},
        "response": {"status": 201, "body": json_body(body)},
    }


def flow(**overrides: Any) -> WorkflowRow:
    """The checkout workflow: createCart → addItem → checkout, chained by the cart id."""
    steps = [
        WorkflowStepRow(
            step_id="createCart",
            order_index=0,
            operation_id="createCart",
            success_criteria=[{"condition": "$statusCode == 201"}],
            outputs={"cartId": "$response.body#/id"},
        ),
        WorkflowStepRow(
            step_id="addItem",
            order_index=1,
            operation_id="addItem",
            parameters=[
                {"name": "id", "in": "path", "value": "$steps.createCart.outputs.cartId"},
                {"name": "X-Trace", "in": "header", "value": "$inputs.traceId"},
                {"name": "currency", "in": "query", "value": "EUR"},
            ],
            extras={
                "requestBody": {
                    "contentType": "application/json",
                    "payload": {"sku": "$inputs.sku", "cart": "$steps.createCart.outputs.cartId"},
                }
            },
        ),
        WorkflowStepRow(
            step_id="checkout",
            order_index=2,
            operation_id="checkout",
            success_criteria=[
                {"condition": "$statusCode == 201"},
                {"context": "$response.body", "condition": "$.order", "type": "jsonpath"},
            ],
            outputs={"order": "$response.body#/order"},
            extras={
                "requestBody": {
                    "payload": {"cartId": 0},
                    "replacements": [{"target": "/cartId", "value": "$steps.createCart.outputs.cartId"}],
                }
            },
        ),
    ]
    workflow = WorkflowRow(
        workflow_id="checkout-flow", steps=steps, inputs=overrides.pop("inputs", {}), extras=overrides
    )
    return workflow


INPUTS = {"sku": "A-1", "traceId": "t-1"}


def run(
    *calls: Dict[str, Any], workflow: Optional[WorkflowRow] = None, inputs: Any = None, **options: Any
) -> Dict[str, Any]:
    """Check a trace of ``calls`` against the checkout workflow."""
    trace = parse_trace(
        {"workflow": "checkout-flow", "inputs": INPUTS if inputs is None else inputs, "steps": list(calls)}
    )
    return check_trace(trace, workflow or flow(), SPEC, today=TODAY, **options)


def codes(report: Dict[str, Any]) -> List[str]:
    """Every finding code of the report, steps first, then order."""
    return [f["code"] for step in report["steps"] for f in step["findings"]] + [
        f["code"] for f in report["order"]["findings"]
    ]


def step(report: Dict[str, Any], step_id: str, attempt: int = 1) -> Dict[str, Any]:
    """The report entry of ``step_id``."""
    return next(s for s in report["steps"] if s["stepId"] == step_id and s["attempt"] == attempt)


# ------------------------------------------------------------------------------ the whole trace


def test_a_trace_that_fits_the_workflow_passes_every_check():
    report = run(create_cart(), add_item(), checkout())
    assert report["format"] == REPORT_FORMAT and report["workflow"] == "checkout-flow"
    assert report["verdict"] == "passed" and codes(report) == []
    assert report["summary"] == {
        "exchanges": 3,
        "steps": 3,
        "superseded": 0,
        "byVerdict": {"passed": 3, "failed": 0, "unchecked": 0},
        "byCode": {},
    }
    assert step(report, "createCart")["checks"] == {"operation": "passed", "criteria": "passed", "outputs": "passed"}
    assert step(report, "addItem")["checks"] == {"operation": "passed", "criteria": "passed", "dataflow": "passed"}
    assert step(report, "checkout")["checks"] == {
        "operation": "passed",
        "criteria": "passed",
        "dataflow": "passed",
        "outputs": "passed",
    }
    assert step(report, "createCart")["outputs"] == ["cartId"] and report["order"]["verdict"] == "passed"


def test_the_report_is_deterministic_and_leaves_the_trace_alone():
    calls = [create_cart(), add_item(8), checkout(order=None)]
    before = copy.deepcopy(calls)
    assert run(*calls) == run(*calls)
    assert calls == before


def test_every_code_the_engine_reports_is_registered():
    report = run(add_item(8, sku="B", trace_id="x"), create_cart(), checkout(9, order=None), checkout())
    assert set(codes(report)) <= set(RULES) and codes(report)


# ------------------------------------------------------------------------- 1. the operation check


def test_the_operation_check_reports_what_the_spec_rejects_with_the_step_entry():
    bad = add_item()
    bad["request"]["body"]["json"] = {"cart": 7}
    report = run(create_cart(), bad, checkout())
    entry = step(report, "addItem")
    assert entry["verdict"] == "failed" and entry["checks"]["operation"] == "failed"
    assert "request.body.schema" in [f["code"] for f in entry["findings"]]
    assert report["verdict"] == "failed"


def test_a_call_named_as_a_step_it_is_not_fails_and_is_not_checked_against_it():
    wrong = create_cart()
    wrong["stepId"] = "addItem"
    report = run(dict(create_cart(), stepId="createCart"), wrong, dict(checkout(), stepId="checkout"))
    entry = step(report, "addItem")
    finding = next(f for f in entry["findings"] if f["code"] == "workflow.step.operation")
    assert (finding["expected"], finding["actual"], finding["step"]) == ("addItem", "POST /carts", "addItem")
    assert finding["specPointer"] == "/workflows/0/steps/1"
    assert "operation" not in entry["checks"]
    assert any(u["part"] == "operation" for u in entry["unchecked"]) and entry["verdict"] == "failed"


def test_a_named_step_whose_call_lands_nowhere_is_unchecked_for_the_operation():
    lost = {"stepId": "createCart", "request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 201}}
    entry = step(run(lost, add_item(), checkout()), "createCart")
    assert "operation" not in entry["checks"]
    assert any("lands on no operation" in u["reason"] for u in entry["unchecked"])


# ------------------------------------------------------------------------- 2. success criteria


def test_a_criterion_that_does_not_hold_fails_with_expected_and_actual():
    report = run(create_cart(), add_item(), checkout(order=None))
    entry = step(report, "checkout")
    finding = next(f for f in entry["findings"] if f["code"] == "workflow.criteria.failed")
    assert finding["specPointer"] == "/workflows/0/steps/2/successCriteria/1"
    assert finding["exchangePointer"] == "/response" and finding["step"] == "checkout"
    assert finding["expected"] == "jsonpath $.order on $response.body" and finding["actual"] == "{}"
    assert entry["checks"]["criteria"] == "failed" and report["verdict"] == "failed"
    assert [c["outcome"] for c in entry["criteria"]] == ["passed", "failed"]


def test_a_step_without_criteria_gets_the_implicit_2xx_check():
    passing = step(run(create_cart(), add_item(), checkout()), "addItem")
    assert passing["criteria"] == [
        {
            "condition": "$statusCode >= 200 && $statusCode < 300",
            "type": "simple",
            "outcome": "passed",
            "expected": "$statusCode >= 200 && $statusCode < 300",
            "implicit": True,
            "actual": "201 >= 200 && 201 < 300",
        }
    ]
    failing = step(run(create_cart(), add_item(status=409), checkout()), "addItem")
    finding = next(f for f in failing["findings"] if f["code"] == "workflow.criteria.failed")
    assert "implicit 2XX" in finding["message"] and finding["specPointer"] == "/workflows/0/steps/1"


def test_a_criterion_that_cannot_be_evaluated_is_unchecked_with_the_reason():
    workflow = flow()
    workflow.steps[0].success_criteria = [
        {"context": "$response.body", "condition": "/id", "type": "xpath"},
        {"condition": "$response.header.X-Missing == 'a'"},
        {"condition": "$statusCode == 201"},
    ]
    entry = step(run(create_cart(), add_item(), checkout(), workflow=workflow), "createCart")
    assert [c["outcome"] for c in entry["criteria"]] == ["unchecked", "unchecked", "passed"]
    reasons = [u["reason"] for u in entry["unchecked"] if u["part"] == "criteria"]
    assert "xpath criteria are not supported" in reasons[0] and "no header 'X-Missing'" in reasons[1]
    assert entry["unchecked"][0]["specPointer"] == "/workflows/0/steps/0/successCriteria/0"
    assert "workflow.criteria.failed" not in [f["code"] for f in entry["findings"]]
    assert entry["checks"]["criteria"] == "passed" and entry["verdict"] == "passed"


def test_criteria_with_no_recorded_response_are_unchecked_never_passed():
    workflow = flow()
    workflow.steps[0].outputs = {}
    only_request = {"request": {"method": "POST", "path": "/carts"}}
    entry = step(run(only_request, workflow=workflow), "createCart")
    assert entry["checks"]["criteria"] == "unchecked"
    assert "no response has been received" in entry["unchecked"][0]["reason"]


# ------------------------------------------------------------------- 3. data flow and outputs


def test_a_step_that_sends_another_id_than_the_first_returned_fails_with_both_values():
    report = run(create_cart(7), add_item(8, cart=7), checkout())
    entry = step(report, "addItem")
    finding = next(f for f in entry["findings"] if f["code"] == "workflow.dataflow.mismatch")
    assert (finding["expected"], finding["actual"]) == ("7", "8")
    assert "sent as `8`" in finding["message"] and "passes `7`" in finding["message"]
    assert finding["exchangePointer"] == "/request/path"
    assert finding["specPointer"] == "/workflows/0/steps/1/parameters/0/value" and finding["step"] == "addItem"
    assert entry["checks"]["dataflow"] == "failed" and report["verdict"] == "failed"
    assert report["summary"]["byCode"] == {"workflow.dataflow.mismatch": 1}


def test_header_and_body_values_are_compared_and_literals_are_not():
    report = run(create_cart(), add_item(sku="B-2", cart=9, trace_id="other", currency="USD"), checkout(5))
    found = {
        f["exchangePointer"]: (f["expected"], f["actual"])
        for s in report["steps"]
        for f in s["findings"]
        if f["code"] == "workflow.dataflow.mismatch"
    }
    assert found == {
        "/request/headers/0/value": ("t-1", "other"),
        "/request/body/json/sku": ("A-1", "B-2"),
        "/request/body/json/cart": (7, 9),
        "/request/body/json/cartId": (7, 5),
    }


def test_a_value_the_workflow_passes_that_was_not_sent_is_a_mismatch():
    call = add_item()
    call["request"]["headers"] = []
    del call["request"]["body"]["json"]["cart"]
    entry = step(run(create_cart(), call, checkout()), "addItem")
    missing = [f for f in entry["findings"] if f["code"] == "workflow.dataflow.mismatch"]
    assert [f["exchangePointer"] for f in missing] == ["/request/body/json/cart", "/request/headers"]
    assert all("was not sent" in f["message"] and "actual" not in f for f in missing)


def test_a_value_that_cannot_be_worked_out_is_unchecked_with_the_reason():
    report = run(create_cart(), add_item(), checkout(), inputs={"sku": "A-1"})
    entry = step(report, "addItem")
    reasons = [u["reason"] for u in entry["unchecked"] if u["part"] == "dataflow"]
    assert len(reasons) == 1 and "no input named 'traceId'" in reasons[0]
    assert entry["checks"]["dataflow"] == "passed" and report["verdict"] == "passed"


def test_every_value_the_workflow_passes_is_a_data_flow_row():
    call = add_item(8, cart=7)
    call["request"]["headers"] = []
    report = run(create_cart(7), call, checkout(), inputs={"traceId": "t-1"})
    rows = {row["target"]: row for row in step(report, "addItem")["dataflow"]}
    assert list(rows) == ["path parameter id", "header parameter X-Trace", "body value /sku", "body value /cart"]
    path = rows["path parameter id"]
    assert path["expression"] == "$steps.createCart.outputs.cartId" and path["outcome"] == "failed"
    assert (path["expected"], path["actual"], path["sent"]) == ("7", "8", True)
    assert path["exchangePointer"] == "/request/path"
    unsent = rows["header parameter X-Trace"]
    assert (unsent["outcome"], unsent["sent"], unsent["expected"]) == ("failed", False, "t-1")
    assert "actual" not in unsent
    same = rows["body value /cart"]
    assert (same["outcome"], same["expected"], same["actual"]) == ("passed", 7, 7)
    unknown = rows["body value /sku"]
    assert unknown["outcome"] == "unchecked" and "cannot be worked out" in unknown["message"]
    assert "expected" not in unknown and step(report, "createCart")["dataflow"] == []


def test_a_data_flow_row_hides_a_secret_whatever_its_field_is_called():
    workflow = flow()
    workflow.steps[2].extras["requestBody"] = {"payload": {"auth": {"value": "$inputs.accessToken"}}}
    call = checkout()
    call["request"]["body"] = json_body({"auth": {"value": "s3cr3t"}})
    inputs = dict(INPUTS, accessToken="s3cr3t")
    entry = step(run(create_cart(), add_item(), call, workflow=workflow, inputs=inputs), "checkout")
    (row,) = entry["dataflow"]
    assert row["outcome"] == "passed" and row["credential"] is True and "expected" not in row and "actual" not in row
    assert "s3cr3t" not in str(entry)


def test_a_body_that_was_not_sent_is_one_row_without_values():
    call = checkout()
    del call["request"]["body"]
    (row,) = step(run(create_cart(), add_item(), call), "checkout")["dataflow"]
    assert (row["target"], row["expression"], row["sent"], row["outcome"]) == (
        "the request body",
        "requestBody",
        False,
        "failed",
    )


def test_a_credential_is_compared_but_never_shown():
    workflow = flow()
    workflow.steps[1].parameters.append({"name": "Authorization", "in": "header", "value": "Bearer {$inputs.token}"})
    workflow.steps[1].parameters.append({"name": "session", "in": "cookie", "value": "$inputs.session"})
    call = add_item()
    call["request"]["headers"] += [
        {"name": "Authorization", "value": "Bearer wrong"},
        {"name": "Cookie", "value": "theme=dark; session=nope"},
    ]
    inputs = dict(INPUTS, token="right", session="s-1")
    entry = step(run(create_cart(), call, checkout(), workflow=workflow, inputs=inputs), "addItem")
    secret = [f for f in entry["findings"] if f["code"] == "workflow.dataflow.mismatch"]
    assert len(secret) == 2 and all("expected" not in f and "actual" not in f for f in secret)
    assert all("values not shown" in f["message"] for f in secret)
    assert "right" not in str(entry) and "s-1" not in str(entry)
    call["request"]["headers"][1]["value"] = "Bearer right"
    call["request"]["headers"][2]["value"] = "session=s-1"
    assert (
        step(run(create_cart(), call, checkout(), workflow=workflow, inputs=inputs), "addItem")["verdict"] == "passed"
    )


def test_workflow_parameters_apply_and_a_step_parameter_overrides_them():
    workflow = flow(
        parameters=[{"name": "X-Trace", "in": "header", "value": "never"}, {"reference": "$components.parameters.cur"}]
    )
    components = {"parameters": {"cur": {"name": "currency", "in": "query", "value": "{$inputs.currency}"}}}
    workflow.steps[1].parameters = workflow.steps[1].parameters[:2]
    inputs = dict(INPUTS, currency="GBP")
    entry = step(
        run(create_cart(), add_item(), checkout(), workflow=workflow, inputs=inputs, components=components), "addItem"
    )
    finding = next(f for f in entry["findings"] if f["code"] == "workflow.dataflow.mismatch")
    assert (finding["expected"], finding["actual"]) == ("GBP", "EUR")
    assert finding["specPointer"] == "/workflows/0/parameters/1/value"
    assert finding["exchangePointer"] == "/request/query/0/value"


def test_a_parameter_that_cannot_be_read_and_a_body_that_is_not_json_are_unchecked():
    workflow = flow()
    workflow.steps[1].parameters.append({"reference": "$components.parameters.nope"})
    call = add_item()
    call["request"]["body"] = {"contentType": "text/plain", "text": "sku=A-1"}
    entry = step(run(create_cart(), call, checkout(), workflow=workflow), "addItem")
    reasons = [u["reason"] for u in entry["unchecked"] if u["part"] == "dataflow"]
    assert any("cannot be read" in r for r in reasons) and any("not JSON" in r for r in reasons)


def test_input_defaults_feed_the_data_flow():
    workflow = flow(inputs={"type": "object", "properties": {"traceId": {"type": "string", "default": "t-1"}}})
    assert run(create_cart(), add_item(), checkout(), workflow=workflow, inputs={"sku": "A-1"})["verdict"] == "passed"


def test_a_declared_output_that_does_not_resolve_fails_and_later_steps_say_why():
    first = create_cart()
    first["response"]["body"] = json_body({"total": 0})
    report = run(first, add_item(), checkout())
    entry = step(report, "createCart")
    finding = next(f for f in entry["findings"] if f["code"] == "workflow.outputs.unresolved")
    assert (
        finding["specPointer"] == "/workflows/0/steps/0/outputs/cartId" and finding["expected"] == "$response.body#/id"
    )
    assert entry["checks"]["outputs"] == "failed" and entry["outputs"] == []
    later = [u["reason"] for u in step(report, "addItem")["unchecked"] if u["part"] == "dataflow"]
    assert later and all("cartId" in reason for reason in later)


# ------------------------------------------------------------- 4. order and completeness


def test_order_and_completeness_come_from_the_mapping():
    extra = {"request": {"method": "POST", "path": "/checkout", "body": json_body({})}, "response": {"status": 201}}
    report = run(add_item(), create_cart(), extra)
    order = report["order"]
    assert [f["code"] for f in order["findings"]] == [
        "workflow.step.missing",
        "workflow.step.missing",
        "workflow.order.out-of-order",
        "workflow.order.out-of-order",
    ]
    assert order["findings"][2]["exchangePointer"] == "/steps/0" and order["findings"][2]["expected"] == ["addItem"]
    assert order["findings"][0]["step"] == "addItem" and order["findings"][0]["specPointer"] == "/workflows/0/steps/1"
    assert order["verdict"] == "failed" and report["verdict"] == "failed"
    assert [m["stepId"] for m in order["missing"]] == ["addItem", "checkout"]


def test_an_extra_call_is_a_warning_by_default_and_an_error_when_strict():
    calls = [create_cart(), add_item(), checkout(), checkout()]
    balanced = run(*calls)
    assert [(f["code"], f["severity"]) for f in balanced["order"]["findings"]] == [
        ("workflow.order.extra-call", "warning")
    ]
    assert balanced["verdict"] == "passed" and balanced["order"]["verdict"] == "passed"
    strict = run(*calls, policy=parse_policy({"profile": "strict"}))
    assert strict["order"]["findings"][0]["severity"] == "error" and strict["verdict"] == "failed"


def test_an_unknown_stepid_fails_and_what_cannot_be_placed_is_unchecked():
    lost = {"request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 404}}
    report = run(dict(create_cart(), stepId="nope"), create_cart(), lost, add_item(), checkout())
    order = report["order"]
    assert [f["code"] for f in order["findings"]] == ["workflow.step.unknown"]
    assert [u["exchangePointer"] for u in order["unchecked"]] == ["/steps/2"]
    assert order["verdict"] == "failed"


def test_a_step_that_calls_another_workflow_is_listed_as_unchecked():
    workflow = flow()
    workflow.steps.insert(1, WorkflowStepRow(step_id="pay", order_index=1, extras={"workflowId": "pay-flow"}))
    for position, item in enumerate(workflow.steps):
        item.order_index = position
    report = run(create_cart(), add_item(), checkout(), workflow=workflow)
    assert report["verdict"] == "passed"
    assert "runs another workflow" in report["order"]["unchecked"][0]["reason"]
    assert report["order"]["unsupported"] == [{"stepId": "pay", "index": 1, "reason": "calls-workflow"}]


def test_a_trace_with_nothing_mapped_is_unchecked_or_failed_never_passed():
    lost = {"request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 404}}
    report = run(lost)
    assert report["steps"] == [] and report["order"]["verdict"] == "failed" and report["verdict"] == "failed"
    empty = run(lost, workflow=WorkflowRow(workflow_id="checkout-flow"))
    assert empty["verdict"] == "unchecked" and empty["order"]["verdict"] == "unchecked"


# --------------------------------------------------------------------- retries and policy


def test_a_retried_step_is_judged_by_its_last_attempt():
    workflow = flow()
    workflow.steps[0].on_failure = [{"type": "retry", "retryLimit": 2}]
    report = run(create_cart(status=503), create_cart(), add_item(), checkout(), workflow=workflow)
    first, second = step(report, "createCart", 1), step(report, "createCart", 2)
    assert (first["verdict"], first["superseded"]) == ("failed", True)
    assert (second["verdict"], second["superseded"]) == ("passed", False)
    assert report["verdict"] == "passed"
    assert report["summary"]["steps"] == 3 and report["summary"]["superseded"] == 1
    assert report["summary"]["byCode"] == {}
    exhausted = run(create_cart(status=503), create_cart(status=503), workflow=workflow)
    assert exhausted["verdict"] == "failed" and step(exhausted, "createCart", 2)["superseded"] is False


def test_an_ignore_rule_accepts_a_workflow_finding_and_an_expired_one_is_reported():
    calls = [create_cart(7), add_item(8), checkout()]
    policy = parse_policy({"ignore": [{"code": "workflow.dataflow.*", "reason": "Known id rewrite"}]})
    report = run(*calls, policy=policy)
    finding = next(f for f in step(report, "addItem")["findings"] if f["code"] == "workflow.dataflow.mismatch")
    assert finding["ignored"]["reason"] == "Known id rewrite"
    assert report["verdict"] == "passed" and report["summary"]["byCode"] == {}
    old = parse_policy({"ignore": [{"code": "workflow.dataflow.*", "reason": "Old", "expires": "2026-01-01"}]})
    expired = run(*calls, policy=old)
    assert expired["verdict"] == "failed" and [rule["reason"] for rule in expired["expiredIgnores"]] == ["Old"]


def test_the_profile_and_mode_are_reported():
    report = run(create_cart(), add_item(), checkout(), policy=parse_policy({"profile": "lenient"}), mode="consumer")
    assert (report["profile"], report["mode"], report["basePath"]) == ("lenient", "consumer", None)
