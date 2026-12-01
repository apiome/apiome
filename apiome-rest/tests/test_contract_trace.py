"""The trace document and step mapping — SCT-4.1 (#7392).

Fixtures: a linear workflow, a retry, a ``goto`` branch, an out-of-order trace, an extra call and a
missing step, plus ambiguity, explicit ``stepId``, a step that calls another workflow and the
trace document itself (JSON, a HAR, and every refusal).
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

import pytest

from app.arazzo_workflow_persistence import WorkflowRow, WorkflowStepRow
from app.contract_check_resolve import OperationIndex
from app.contract_exchange import ExchangeParseError
from app.contract_exchange_har import HarFilters
from app.contract_trace import FORMAT, map_trace, parse_trace, parse_trace_input

SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Shop", "version": "1"},
    "paths": {
        "/carts": {"post": {"operationId": "createCart", "responses": {"201": {"description": "ok"}}}},
        "/carts/{id}": {
            "get": {"operationId": "getCart", "responses": {"200": {"description": "ok"}}},
            "delete": {"operationId": "cancelCart", "responses": {"204": {"description": "ok"}}},
        },
        "/carts/{id}/items": {"post": {"operationId": "addItem", "responses": {"201": {"description": "ok"}}}},
        "/checkout": {"post": {"operationId": "checkout", "responses": {"201": {"description": "ok"}}}},
    },
}
INDEX = OperationIndex.from_document(SPEC)
SOURCE = "$sourceDescriptions.shop.url"

CALLS = {
    "createCart": ("POST", "/carts", 201),
    "addItem": ("POST", "/carts/7/items", 201),
    "checkout": ("POST", "/checkout", 201),
    "getCart": ("GET", "/carts/7", 200),
    "cancelCart": ("DELETE", "/carts/7", 204),
}


def step(step_id: str, operation: Optional[str] = None, **extras: Any) -> WorkflowStepRow:
    """A workflow step calling ``operation`` (an operationId); ``on_failure`` and the rest by name."""
    on_failure = extras.pop("on_failure", [])
    return WorkflowStepRow(
        step_id=step_id,
        order_index=0,
        operation_id=operation,
        on_failure=on_failure,
        extras=extras,
    )


def workflow(*steps: WorkflowStepRow, **extras: Any) -> WorkflowRow:
    """A workflow of ``steps`` in order."""
    for position, item in enumerate(steps):
        item.order_index = position
    return WorkflowRow(workflow_id="checkout-flow", steps=list(steps), extras=extras)


def call(operation: str, step_id: Optional[str] = None) -> Dict[str, Any]:
    """One recorded exchange of ``operation``, with a ``stepId`` when given."""
    method, path, status = CALLS[operation]
    out: Dict[str, Any] = {"request": {"method": method, "path": path}, "response": {"status": status}}
    if step_id:
        out["stepId"] = step_id
    return out


def trace(*calls: Dict[str, Any]) -> Dict[str, Any]:
    """A canonical trace of ``calls``."""
    return parse_trace({"workflow": "checkout-flow", "steps": list(calls)})


LINEAR = workflow(step("createCart", "createCart"), step("addItem", "addItem"), step("checkout", "checkout"))


def ids(mapping) -> List[str]:
    """The step ids the exchanges were mapped to, in trace order."""
    return [item.step_id for item in mapping.steps]


# ----------------------------------------------------------------------------------- mapping


def test_a_linear_trace_maps_each_call_to_its_step():
    mapping = map_trace(trace(call("createCart"), call("addItem"), call("checkout")), LINEAR, INDEX)
    assert ids(mapping) == ["createCart", "addItem", "checkout"]
    assert [item.attempt for item in mapping.steps] == [1, 1, 1]
    assert all(item.operation_match is True and not item.explicit for item in mapping.steps)
    assert mapping.complete and mapping.unmapped == [] and mapping.missing == []


def test_a_retry_maps_the_repeated_call_to_the_same_step():
    flow = workflow(
        step("createCart", "createCart"),
        step("checkout", "checkout", on_failure=[{"type": "retry", "retryLimit": 2}]),
    )
    mapping = map_trace(trace(call("createCart"), call("checkout"), call("checkout"), call("checkout")), flow, INDEX)
    assert ids(mapping) == ["createCart", "checkout", "checkout", "checkout"]
    assert [item.attempt for item in mapping.steps] == [1, 1, 2, 3]
    assert mapping.complete


def test_a_retry_over_its_limit_is_not_mapped():
    flow = workflow(step("checkout", "checkout", on_failure=[{"type": "retry", "retryLimit": 1}]))
    mapping = map_trace(trace(call("checkout"), call("checkout"), call("checkout")), flow, INDEX)
    assert ids(mapping) == ["checkout", "checkout"]
    assert [(entry.exchange, entry.reason) for entry in mapping.unmapped] == [(2, "after-end")]


def test_a_retry_without_a_limit_allows_one():
    flow = workflow(step("checkout", "checkout", on_failure=[{"type": "retry"}]))
    mapping = map_trace(trace(call("checkout"), call("checkout"), call("checkout")), flow, INDEX)
    assert len(mapping.steps) == 2 and mapping.unmapped[0].exchange == 2


def test_a_repeat_with_no_retry_action_is_not_mapped():
    mapping = map_trace(trace(call("createCart"), call("createCart")), LINEAR, INDEX)
    assert ids(mapping) == ["createCart"]
    assert mapping.unmapped[0].reason == "out-of-order"
    assert [entry.step_id for entry in mapping.missing] == ["addItem", "checkout"]


def goto_flow() -> WorkflowRow:
    return workflow(
        step("createCart", "createCart"),
        step(
            "addItem",
            "addItem",
            on_failure=[{"type": "goto", "stepId": "cancel", "criteria": [{"condition": "$statusCode == 409"}]}],
        ),
        step("checkout", "checkout"),
        step("cancel", "cancelCart"),
    )


def test_a_goto_branch_maps_and_does_not_report_the_steps_it_jumped_over():
    mapping = map_trace(trace(call("createCart"), call("addItem"), call("cancelCart")), goto_flow(), INDEX)
    assert ids(mapping) == ["createCart", "addItem", "cancel"]
    assert mapping.missing == [] and mapping.complete


def test_the_other_branch_reports_the_branch_it_did_not_take_as_missing():
    mapping = map_trace(trace(call("createCart"), call("addItem"), call("checkout")), goto_flow(), INDEX)
    assert ids(mapping) == ["createCart", "addItem", "checkout"]
    assert [entry.step_id for entry in mapping.missing] == ["cancel"]


def test_an_unconditional_success_goto_replaces_the_next_step():
    flow = workflow(
        step("createCart", "createCart", onSuccess=[{"type": "goto", "stepId": "checkout"}]),
        step("addItem", "addItem"),
        step("checkout", "checkout"),
    )
    mapping = map_trace(trace(call("createCart"), call("checkout")), flow, INDEX)
    assert ids(mapping) == ["createCart", "checkout"] and mapping.missing == []
    skipped = map_trace(trace(call("createCart"), call("addItem")), flow, INDEX)
    assert [entry.reason for entry in skipped.unmapped] == ["out-of-order"]


def test_workflow_level_actions_apply_to_a_step_without_its_own():
    flow = workflow(
        step("checkout", "checkout"),
        failureActions=[{"type": "retry", "retryLimit": 1}],
    )
    assert len(map_trace(trace(call("checkout"), call("checkout")), flow, INDEX).steps) == 2


def test_an_out_of_order_trace_reports_what_did_not_come_next():
    mapping = map_trace(trace(call("addItem"), call("createCart"), call("checkout")), LINEAR, INDEX)
    assert ids(mapping) == ["createCart"]
    first, second = mapping.unmapped
    assert (first.exchange, first.reason, first.candidates) == (0, "out-of-order", ("addItem",))
    assert "expected createCart" in first.message
    assert (second.exchange, second.reason) == (2, "out-of-order")
    assert [entry.step_id for entry in mapping.missing] == ["addItem", "checkout"]
    assert not mapping.complete


def test_an_extra_call_is_unmapped_and_the_walk_goes_on():
    mapping = map_trace(trace(call("createCart"), call("getCart"), call("addItem"), call("checkout")), LINEAR, INDEX)
    assert ids(mapping) == ["createCart", "addItem", "checkout"]
    assert [(e.exchange, e.reason) for e in mapping.unmapped] == [(1, "no-step")]
    assert "GET /carts/{id}" in mapping.unmapped[0].message
    assert mapping.missing == []


def test_a_call_after_the_end_is_reported_as_such():
    mapping = map_trace(trace(call("createCart"), call("addItem"), call("checkout"), call("checkout")), LINEAR, INDEX)
    assert [(e.exchange, e.reason) for e in mapping.unmapped] == [(3, "after-end")]


def test_a_missing_step_is_reported_in_workflow_order():
    mapping = map_trace(trace(call("createCart")), LINEAR, INDEX)
    assert [(e.step_id, e.step_index) for e in mapping.missing] == [("addItem", 1), ("checkout", 2)]
    assert mapping.missing[0].to_dict()["reason"] == "not-called"


def test_a_call_that_lands_on_no_operation_is_unresolved():
    bad = {"request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 404}}
    mapping = map_trace(trace(call("createCart"), bad, call("addItem"), call("checkout")), LINEAR, INDEX)
    assert [(e.exchange, e.reason) for e in mapping.unmapped] == [(1, "unresolved-operation")]
    assert len(mapping.steps) == 3


def test_a_call_that_two_expected_steps_fit_is_ambiguous_never_guessed():
    both = workflow(
        step("a", "createCart", on_failure=[{"type": "goto", "stepId": "c"}]),
        step("b", "addItem"),
        step("c", "addItem"),
    )
    tie = map_trace(trace(call("createCart"), call("addItem")), both, INDEX)
    assert tie.unmapped[0].reason == "ambiguous" and tie.unmapped[0].candidates == ("b", "c")
    assert tie.steps and tie.steps[-1].step_id == "a"


def test_a_stepid_names_the_step_and_notes_whether_the_operation_agrees():
    mapping = map_trace(
        trace(call("createCart", "createCart"), call("checkout", "addItem"), call("checkout", "checkout")),
        LINEAR,
        INDEX,
    )
    assert ids(mapping) == ["createCart", "addItem", "checkout"]
    assert [item.explicit for item in mapping.steps] == [True, True, True]
    assert [item.operation_match for item in mapping.steps] == [True, False, True]


def test_an_unknown_stepid_is_reported_and_the_walk_stays_put():
    mapping = map_trace(trace(call("createCart", "nope"), call("createCart")), LINEAR, INDEX)
    assert [(e.exchange, e.reason) for e in mapping.unmapped] == [(0, "unknown-step")]
    assert ids(mapping) == ["createCart"]


def test_a_step_that_calls_another_workflow_is_unsupported_and_passed_through():
    flow = workflow(
        step("createCart", "createCart"),
        step("pay", None, workflowId="pay-flow"),
        step("checkout", "checkout"),
    )
    mapping = map_trace(trace(call("createCart"), call("checkout")), flow, INDEX)
    assert ids(mapping) == ["createCart", "checkout"]
    assert [(u.step_id, u.reason) for u in mapping.unsupported] == [("pay", "calls-workflow")]
    assert mapping.missing == [] and mapping.complete


def test_a_first_step_that_is_unsupported_is_passed_through_too():
    flow = workflow(step("sub", None, workflowId="other"), step("createCart", "createCart"))
    mapping = map_trace(trace(call("createCart")), flow, INDEX)
    assert ids(mapping) == ["createCart"] and mapping.complete


def test_a_step_naming_no_operation_is_unsupported():
    flow = workflow(step("createCart", "createCart"), step("blank", None))
    mapping = map_trace(trace(call("createCart")), flow, INDEX)
    assert [(u.step_id, u.reason) for u in mapping.unsupported] == [("blank", "no-operation")]


def test_an_operation_ref_with_a_route_and_method_matches():
    flow = WorkflowRow(
        workflow_id="checkout-flow",
        steps=[
            WorkflowStepRow(step_id="c", order_index=0, operation_ref=f"{SOURCE}#/paths/~1carts/post"),
            WorkflowStepRow(step_id="g", order_index=1, operation_ref=f"{SOURCE}#/paths/~1carts~1{{id}}/get"),
        ],
    )
    mapping = map_trace(trace(call("createCart"), call("getCart")), flow, INDEX)
    assert ids(mapping) == ["c", "g"]


def test_a_workflow_with_no_steps_maps_nothing():
    mapping = map_trace(trace(call("createCart")), workflow(), INDEX)
    assert [e.reason for e in mapping.unmapped] == ["no-steps"] and not mapping.complete


def test_mapping_is_deterministic():
    document = trace(call("addItem"), call("createCart"), call("getCart"), call("addItem"), call("checkout"))
    first = map_trace(document, LINEAR, INDEX).to_dict()
    for _ in range(3):
        assert map_trace(document, LINEAR, INDEX).to_dict() == first
    assert json.dumps(first, sort_keys=True)


def test_the_mapping_serializes():
    data = map_trace(trace(call("createCart")), LINEAR, INDEX).to_dict()
    assert data["workflow"] == "checkout-flow" and data["complete"] is False
    assert data["steps"][0] == {
        "exchange": 0,
        "stepId": "createCart",
        "attempt": 1,
        "explicit": False,
        "operationMatch": True,
        "operation": {
            "operationId": "createCart",
            "method": "POST",
            "path": "/carts",
            "pointer": "/paths/~1carts/post",
        },
    }


# -------------------------------------------------------------------------------- the document


def test_parse_trace_reads_a_workflow_id_or_a_reference():
    plain = parse_trace({"workflow": "w", "steps": [call("createCart")]})
    assert plain["format"] == FORMAT and plain["workflow"] == {"id": "w"} and plain["inputs"] == {}
    pinned = parse_trace(
        {"workflow": {"id": "w", "revision": 3}, "inputs": {"sku": "A"}, "steps": [call("createCart", "x")]}
    )
    assert pinned["workflow"] == {"id": "w", "revision": "3"} and pinned["inputs"] == {"sku": "A"}
    assert list(pinned["steps"][0])[0] == "stepId" and pinned["steps"][0]["protocol"] == "http"


@pytest.mark.parametrize(
    "value, location",
    [
        ([], "trace"),
        ({"workflow": "w", "steps": [call("createCart")], "extra": 1}, "extra"),
        ({"format": "other/v1", "workflow": "w", "steps": [call("createCart")]}, "format"),
        ({"steps": [call("createCart")]}, "workflow"),
        ({"workflow": "", "steps": [call("createCart")]}, "workflow.id"),
        ({"workflow": {"id": "w", "x": 1}, "steps": [call("createCart")]}, "workflow.x"),
        ({"workflow": {"id": "w", "revision": ""}, "steps": [call("createCart")]}, "workflow.revision"),
        ({"workflow": 4, "steps": [call("createCart")]}, "workflow"),
        ({"workflow": "w", "inputs": [], "steps": [call("createCart")]}, "inputs"),
        ({"workflow": "w", "steps": []}, "steps"),
        ({"workflow": "w"}, "steps"),
        ({"workflow": "w", "steps": ["x"]}, "steps[0]"),
        ({"workflow": "w", "steps": [{"stepId": 3, **call("createCart")}]}, "steps[0].stepId"),
        (
            {"workflow": "w", "steps": [call("createCart"), {"stepId": "a", "bogus": 1, "request": {"path": "/"}}]},
            "steps[1]",
        ),
    ],
)
def test_parse_trace_names_what_is_wrong(value, location):
    with pytest.raises(ExchangeParseError) as caught:
        parse_trace(value)
    assert caught.value.location == location


def test_parse_trace_refuses_too_many_steps():
    big = {"workflow": "w", "steps": [call("createCart")] * 5001}
    with pytest.raises(ExchangeParseError) as caught:
        parse_trace(big)
    assert caught.value.code == "LIMIT_EXCEEDED"


HAR = json.dumps(
    {
        "log": {
            "entries": [
                {
                    "request": {"method": m, "url": f"https://shop.example.com{p}", "headers": [], "queryString": []},
                    "response": {"status": s, "headers": [], "content": {"mimeType": "application/json", "text": "{}"}},
                }
                for m, p, s in [("POST", "/carts", 201), ("GET", "/static/app.js", 200), ("POST", "/checkout", 201)]
            ]
        }
    }
)


def test_a_har_is_a_trace_when_the_workflow_is_named():
    document = parse_trace_input(HAR, workflow="checkout-flow", inputs={"sku": "A"})
    assert [s["request"]["method"] for s in document["steps"]] == ["POST", "GET", "POST"]
    assert document["workflow"] == {"id": "checkout-flow"} and document["inputs"] == {"sku": "A"}


def test_har_filters_choose_the_entries():
    document = parse_trace_input(HAR.encode(), workflow="w", har_filters=HarFilters(urls=("https://shop.example.com/c*",)))
    assert [s["request"]["url"] for s in document["steps"]] == [
        "https://shop.example.com/carts",
        "https://shop.example.com/checkout",
    ]
    mapped = map_trace(document, workflow(step("createCart", "createCart"), step("checkout", "checkout")), INDEX)
    assert mapped.complete


def test_a_har_needs_a_workflow_and_a_match():
    with pytest.raises(ExchangeParseError) as caught:
        parse_trace_input(HAR)
    assert caught.value.code == "OPTION_INVALID"
    with pytest.raises(ExchangeParseError) as empty:
        parse_trace_input(HAR, workflow="w", har_filters=HarFilters(methods=("PUT",)))
    assert "No HAR entry" in str(empty.value)


def test_a_json_trace_is_read_and_refuses_options_that_belong_to_a_har():
    text = json.dumps({"workflow": "w", "steps": [call("createCart")]})
    assert parse_trace_input(text)["workflow"] == {"id": "w"}
    with pytest.raises(ExchangeParseError) as caught:
        parse_trace_input(text, workflow="other")
    assert caught.value.code == "OPTION_INVALID"
    with pytest.raises(ExchangeParseError) as broken:
        parse_trace_input("{nope")
    assert "not valid JSON" in str(broken.value)
