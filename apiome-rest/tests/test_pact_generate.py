"""Unit tests of the pact generation engine, its spec reader and its diff (PFX-9.2, #7320)."""

from __future__ import annotations

from typing import Any, Dict, List

import pytest
from pact_generate_support import GOLDEN_DIR, call, load_json

from app.pact_generate import (
    EXCLUSION_REASONS,
    FieldOverride,
    GenerateOptions,
    Generation,
    generate_pact,
    override_problem,
    rule_path_text,
)
from app.pact_generate_diff import diff_pacts, response_fields
from app.pact_generate_spec import UUID_REGEX, SpecView, anchored_pattern

SPEC = load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")
VIEW = SpecView(SPEC)


def _gen(calls: List[Dict[str, Any]], mode: str = "type", *overrides: FieldOverride) -> Generation:
    return generate_pact(
        calls, spec=VIEW, consumer="Orders UI", provider="Billing", options=GenerateOptions(mode, tuple(overrides))
    )


def _inv(i: int, **extra: Any) -> Dict[str, Any]:
    return {"id": i, "amount": 10 * i, "currency": "EUR", **extra}


def _rules(generation: Generation, index: int = 0) -> Dict[str, Any]:
    assert generation.pact is not None
    return generation.pact["interactions"][index]["response"].get("matchingRules", {}).get("body", {})


def _body(generation: Generation, index: int = 0) -> Any:
    assert generation.pact is not None
    return generation.pact["interactions"][index]["response"]["body"]["content"]


# --- grouping and exclusions ---------------------------------------------------------------------


def test_calls_group_by_operation_status_and_state() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
            call(2, "/invoices/2", 200, _inv(2), template="/invoices/{id}"),
            call(3, "/invoices/3", 404, {"error": "x"}, template="/invoices/{id}", origin="scenario", scenario="gone"),
            call(4, "/invoices/4", 404, {"error": "y"}, template="/invoices/{id}"),
        ]
    )
    rows = [(row["description"], row["calls"], row["distinct_paths"]) for row in generation.interactions]
    assert rows == [
        ("GET /invoices/{id} returns 200", 2, 2),
        ("GET /invoices/{id} returns 404", 1, 1),
        ("GET /invoices/{id} returns 404 given gone", 1, 1),
    ]
    assert generation.pact is not None
    assert generation.pact["metadata"] == {"pactSpecification": {"version": "4.0"}}
    assert generation.pact["interactions"][0]["type"] == "Synchronous/HTTP"


@pytest.mark.parametrize("origin", ["chaos", "off-spec", "rejected"])
def test_chaos_off_spec_and_rejected_calls_are_left_out_with_their_reason(origin: str) -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
            call(2, "/invoices/1", 500, {}, template="/invoices/{id}", origin=origin, origin_detail="detail"),
        ]
    )
    assert [row["call_id"] for row in generation.excluded] == ["2"]
    assert generation.excluded[0]["reason"].startswith(EXCLUSION_REASONS[origin])
    assert ("(detail)" in generation.excluded[0]["reason"]) is (origin == "rejected")


def test_a_call_with_no_spec_path_is_off_spec_whatever_its_origin() -> None:
    generation = _gen([call(1, "/x", 200, {}, template=None)])
    assert generation.pact is None
    assert generation.excluded[0]["reason"] == EXCLUSION_REASONS["off-spec"]
    assert generation.empty_reason == "Nothing here matches the spec, so there is nothing to put in a pact."


def test_an_empty_session_has_no_pact_and_says_why() -> None:
    generation = _gen([])
    assert generation.pact is None and generation.empty_reason == "The session holds no calls."


def test_an_unknown_matching_mode_is_refused() -> None:
    with pytest.raises(ValueError):
        _gen([], "loose")


# --- provider states -------------------------------------------------------------------------------


def test_a_scenario_answer_is_in_the_scenarios_state_with_the_path_parameters() -> None:
    generation = _gen(
        [
            call(
                1,
                "/invoices/7",
                404,
                {"error": "x"},
                template="/invoices/{id}",
                origin="scenario",
                scenario="not-found",
            )
        ]
    )
    assert generation.pact is not None
    assert generation.pact["interactions"][0]["providerStates"] == [{"name": "not-found", "params": {"id": "7"}}]
    assert generation.interactions[0]["state_source"] == "scenario"


@pytest.mark.parametrize(
    "method, path, template, status, state",
    [
        ("GET", "/invoices/7", "/invoices/{id}", 200, "a resource exists at /invoices/{id}"),
        ("GET", "/invoices/7", "/invoices/{id}", 404, "no resource exists at /invoices/{id}"),
        ("GET", "/invoices", "/invoices", 200, "resources created earlier exist at /invoices"),
        ("POST", "/invoices", "/invoices", 201, None),
    ],
)
def test_a_session_answer_takes_its_state_from_the_session(
    method: str, path: str, template: str, status: int, state: Any
) -> None:
    body: Any = [] if template == "/invoices" and method == "GET" else {"id": 7}
    generation = _gen([call(1, path, status, body, method=method, template=template, origin="session")])
    assert generation.interactions[0]["state"] == state
    assert generation.pact is not None
    assert ("providerStates" in generation.pact["interactions"][0]) is (state is not None)


def test_a_spec_answer_has_no_state_even_with_a_scenario_header() -> None:
    generation = _gen([call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}", scenario="happy-path")])
    assert generation.interactions[0]["state"] is None


def test_a_forced_status_is_noted() -> None:
    generation = _gen([call(1, "/invoices/1", 404, {"error": "x"}, template="/invoices/{id}", origin="forced")])
    assert any("forced" in note for note in generation.interactions[0]["notes"])


# --- requests ----------------------------------------------------------------------------------------


def test_the_request_keeps_declared_headers_the_query_and_the_body_and_names_what_it_leaves_out() -> None:
    generation = _gen(
        [
            call(
                1,
                "/invoices/1",
                200,
                _inv(1),
                template="/invoices/{id}",
                request_headers={"X-Tenant": "acme"},
                query=[("expand", "lines")],
            ),
            call(2, "/invoices/2", 200, _inv(2), template="/invoices/{id}", query=[("expand", "all")]),
        ]
    )
    assert generation.pact is not None
    request = generation.pact["interactions"][0]["request"]
    assert request["headers"] == {"X-Tenant": ["acme"]}
    assert request["query"] == {"expand": ["lines"]}
    assert request["matchingRules"]["path"]["matchers"] == [{"match": "regex", "regex": r"^/invoices/-?\d+$"}]
    notes = generation.interactions[0]["notes"]
    assert "Request headers the spec does not declare are left out: user-agent." in notes
    assert "The query differed between calls; the first call's is kept." in notes


def test_a_request_body_is_kept_with_its_content_type_and_differences_noted() -> None:
    generation = _gen(
        [
            call(1, "/invoices", 201, _inv(1), method="POST", request_body={"amount": 1}),
            call(2, "/invoices", 201, _inv(2), method="POST", request_body={"amount": 2}),
        ]
    )
    assert generation.pact is not None
    request = generation.pact["interactions"][0]["request"]
    assert request["headers"]["Content-Type"] == ["application/json"]
    assert request["body"] == {"content": {"amount": 1}, "contentType": "application/json", "encoded": False}
    assert "Request bodies differed between calls; the first call's is kept." in generation.interactions[0]["notes"]


def test_exact_matching_writes_no_path_rule() -> None:
    generation = _gen([call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")], "exact")
    assert generation.pact is not None
    assert "matchingRules" not in generation.pact["interactions"][0]["request"]


def test_a_path_that_does_not_fit_the_parameter_shape_falls_back_to_one_segment() -> None:
    generation = _gen([call(1, "/invoices/abc", 200, _inv(1), template="/invoices/{id}")])
    assert generation.pact is not None
    rule = generation.pact["interactions"][0]["request"]["matchingRules"]["path"]
    assert rule["matchers"][0]["regex"] == "^/invoices/[^/]+$"


def test_a_path_that_fits_no_template_shape_is_matched_exactly_and_noted() -> None:
    generation = _gen([call(1, "/invoices/a/b", 200, _inv(1), template="/invoices/{id}")])
    assert generation.pact is not None
    assert "matchingRules" not in generation.pact["interactions"][0]["request"]
    assert any("matched exactly" in note for note in generation.interactions[0]["notes"])


# --- response matching ------------------------------------------------------------------------------


def test_exact_mode_keeps_the_first_values_and_says_the_others_differed() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
            call(2, "/invoices/2", 200, _inv(2), template="/invoices/{id}"),
        ],
        "exact",
    )
    assert _body(generation) == _inv(1)
    assert _rules(generation) == {}
    assert (
        "1 other call(s) returned different values; exact matching keeps the first."
        in generation.interactions[0]["notes"]
    )


def test_type_mode_expects_fields_in_every_response_by_type() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1, note="a", memo=None), template="/invoices/{id}"),
            call(2, "/invoices/2", 200, _inv(2, memo="b"), template="/invoices/{id}"),
        ]
    )
    assert _body(generation) == {"id": 1, "amount": 10, "currency": "EUR", "memo": "b"}
    assert _rules(generation) == {
        "$": {"combine": "AND", "matchers": [{"match": "type"}]},
        "$.memo": {"combine": "OR", "matchers": [{"match": "type"}, {"match": "null"}]},
    }
    assert generation.interactions[0]["left_out"] == [
        {"path": "$.note", "reason": "Not in every response (in 1 of 2)."}
    ]


def test_a_field_whose_type_varies_is_left_out() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1, note="a"), template="/invoices/{id}"),
            call(2, "/invoices/2", 200, _inv(2, note=3), template="/invoices/{id}"),
            call(3, "/invoices/3", 200, _inv(3, note={"x": 1}), template="/invoices/{id}"),
        ]
    )
    assert "note" not in _body(generation)
    assert generation.interactions[0]["left_out"][0]["reason"].startswith("Its type varied")


def test_an_object_that_is_sometimes_null_is_left_out() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1, note={"x": 1}), template="/invoices/{id}"),
            call(2, "/invoices/2", 200, _inv(2, note=None), template="/invoices/{id}"),
        ]
    )
    assert generation.interactions[0]["left_out"] == [
        {"path": "$.note", "reason": "null in some responses, an object in others."}
    ]


def test_array_items_merge_into_one_example() -> None:
    generation = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1, lines=[]), template="/invoices/{id}"),
            call(
                2,
                "/invoices/2",
                200,
                _inv(2, lines=[{"sku": "SKU-1", "qty": 1}, {"sku": "SKU-2"}]),
                template="/invoices/{id}",
            ),
        ]
    )
    assert _body(generation)["lines"] == [{"sku": "SKU-1"}]
    assert generation.interactions[0]["left_out"] == [
        {"path": "$.lines[*].qty", "reason": "Not in every response (in 1 of 2)."}
    ]


def test_spec_mode_adds_formats_patterns_and_integers() -> None:
    body = _inv(1, uid="3f2b8c1e-5a6d-4e7f-8a9b-0c1d2e3f4a5b", due="2026-12-01", lines=[{"sku": "SKU-1"}])
    rules = _rules(_gen([call(1, "/invoices/1", 200, body, template="/invoices/{id}")], "spec"))
    assert rules["$.uid"]["matchers"] == [{"match": "regex", "regex": UUID_REGEX}]
    assert rules["$.due"]["matchers"] == [{"match": "regex", "regex": r"^\d{4}-\d{2}-\d{2}$"}]
    assert rules["$.lines[*].sku"]["matchers"] == [{"match": "regex", "regex": r"^SKU-\d+$"}]
    assert rules["$.id"]["matchers"] == [{"match": "integer"}]
    assert "$.currency" not in rules  # an enum stays a type match


def test_spec_mode_keeps_a_type_match_when_a_value_does_not_fit_the_spec() -> None:
    generation = _gen([call(1, "/invoices/1", 200, _inv(1, uid="not-a-uuid"), template="/invoices/{id}")], "spec")
    assert "$.uid" not in _rules(generation)
    assert any("$.uid keeps a type match" in note for note in generation.interactions[0]["notes"])


def test_a_non_json_body_is_expected_as_text() -> None:
    generation = _gen([call(1, "/reports/daily", 200, "a,b\n", template="/reports/{name}", media_type="text/plain")])
    assert generation.pact is not None
    response = generation.pact["interactions"][0]["response"]
    assert response["body"] == {"content": "a,b\n", "contentType": "text/plain", "encoded": False}
    assert "matchingRules" not in response


def test_a_response_without_a_body_accepts_any_and_a_dropped_body_is_noted() -> None:
    dropped = call(1, "/exports/1", 200, None, template="/exports/{id}")
    dropped["redactions"] = [{"pointer": "/response/body", "rule": "body-too-large", "reason": "too large"}]
    generation = _gen([dropped])
    assert generation.pact is not None
    assert "body" not in generation.pact["interactions"][0]["response"]
    assert generation.interactions[0]["notes"] == [
        "Request headers the spec does not declare are left out: user-agent.",
        "The response body was not stored (too large); any body is accepted.",
    ]


# --- redaction ---------------------------------------------------------------------------------------


def test_a_redacted_field_is_restored_from_the_spec_example_with_a_type_match() -> None:
    generation = _gen(
        [call(1, "/customers/1", 200, {"id": 1}, template="/customers/{id}", redacted=["/response/body/email"])]
    )
    assert _body(generation) == {"id": 1, "email": "ada@example.com"}
    assert _rules(generation)["$.email"] == {"combine": "AND", "matchers": [{"match": "type"}]}
    assert generation.interactions[0]["redacted"] == [
        {"path": "$.email", "handling": "example", "reason": "an email address"}
    ]


def test_a_redacted_field_the_spec_gives_nothing_for_is_left_out() -> None:
    generation = _gen(
        [call(1, "/customers/1", 200, {"id": 1}, template="/customers/{id}", redacted=["/response/body/card"])]
    )
    assert generation.interactions[0]["left_out"] == [
        {"path": "$.card", "reason": "Removed by redaction (an email address) and the spec gives no example."}
    ]


def test_exact_mode_restores_redacted_fields_too() -> None:
    generation = _gen(
        [call(1, "/customers/1", 200, {"id": 1}, template="/customers/{id}", redacted=["/response/body/email"])],
        "exact",
    )
    assert _body(generation) == {"id": 1, "email": "ada@example.com"}
    assert _rules(generation) == {"$.email": {"combine": "AND", "matchers": [{"match": "type"}]}}


def test_a_field_redacted_in_some_responses_and_missing_from_others_is_left_out() -> None:
    generation = _gen(
        [
            call(1, "/customers/1", 200, {"id": 1}, template="/customers/{id}", redacted=["/response/body/phone"]),
            call(2, "/customers/2", 200, {"id": 2}, template="/customers/{id}"),
        ]
    )
    assert generation.interactions[0]["left_out"] == [
        {"path": "$.phone", "reason": "Not in every response (in 0 of 2; removed by redaction in 1)."}
    ]


def test_redacted_request_parts_are_reported() -> None:
    stored = call(1, "/invoices", 201, _inv(1), method="POST", request_body={"amount": 1})
    stored["redactions"] = [{"pointer": "/request/body/card", "rule": "policy-field", "reason": "a card"}]
    generation = _gen([stored])
    assert generation.interactions[0]["left_out"] == [
        {"path": "request $.card", "reason": "Removed by redaction (a card)."}
    ]


# --- overrides -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "override, words",
    [
        (FieldOverride("GET /x", "$.a", "fancy"), "match must be one of"),
        (FieldOverride("GET", "$.a", "type"), "interaction must read"),
        (FieldOverride("GET /x", "a.b", "type"), "is not a Pact path"),
        (FieldOverride("GET /x", "$", "omit"), "whole body cannot be omitted"),
        (FieldOverride("GET /x", "$.a", "regex"), "needs a regex"),
        (FieldOverride("GET /x", "$.a", "regex", regex="("), "does not compile"),
        (FieldOverride("GET /x", "$.a", "type", regex="x"), "only read with match 'regex'"),
    ],
)
def test_an_unusable_override_says_why(override: FieldOverride, words: str) -> None:
    problem = override_problem(override)
    assert problem is not None and words in problem
    generation = _gen([call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")], "type", override)
    assert generation.overrides[0]["applied_to"] == [] and words in generation.overrides[0]["reason"]


def test_an_override_sets_a_matcher_only_where_it_matches() -> None:
    calls = [
        call(1, "/invoices/1", 200, _inv(1, uid="3f2b8c1e-5a6d-4e7f-8a9b-0c1d2e3f4a5b"), template="/invoices/{id}"),
        call(2, "/invoices/2", 404, {"error": "x"}, template="/invoices/{id}"),
    ]
    generation = _gen(calls, "type", FieldOverride("GET /invoices/{id}", "$.uid", "uuid"))
    assert _rules(generation)["$.uid"] == {"combine": "AND", "matchers": [{"match": "regex", "regex": UUID_REGEX}]}
    row = generation.overrides[0]
    assert row["applied_to"] == ["GET /invoices/{id} returns 200"]
    assert row["not_applied"] == [
        {"interaction": "GET /invoices/{id} returns 404", "reason": "No field at $.uid in the response."}
    ]
    assert row["reason"] is None


def test_an_override_the_captured_value_does_not_satisfy_is_not_applied() -> None:
    generation = _gen(
        [call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")],
        "type",
        FieldOverride("GET /invoices/{id}", "$.amount", "boolean"),
    )
    assert "$.amount" not in _rules(generation)
    assert generation.overrides[0]["not_applied"][0]["reason"] == "The captured value 10 does not satisfy boolean."


def test_an_exact_override_needs_equal_values() -> None:
    calls = [
        call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
        call(2, "/invoices/2", 200, _inv(2), template="/invoices/{id}"),
    ]
    differing = _gen(calls, "type", FieldOverride("GET /invoices/{id}", "$.amount", "exact"))
    assert differing.overrides[0]["applied_to"] == []
    same = _gen(calls, "type", FieldOverride("GET /invoices/{id}", "$.currency", "exact"))
    assert _rules(same)["$.currency"]["matchers"] == [{"match": "equality"}]


def test_omit_removes_the_field_and_its_rules() -> None:
    body = _inv(1, lines=[{"sku": "SKU-1"}])
    generation = _gen(
        [call(1, "/invoices/1", 200, body, template="/invoices/{id}")],
        "spec",
        FieldOverride("GET /invoices/{id}", "$.lines", "omit"),
    )
    assert "lines" not in _body(generation)
    assert not any(path.startswith("$.lines") for path in _rules(generation))
    assert {"path": "$.lines", "reason": "Left out by an override."} in generation.interactions[0]["left_out"]


def test_status_and_state_narrow_an_override() -> None:
    calls = [
        call(1, "/invoices/1", 404, {"error": "a"}, template="/invoices/{id}"),
        call(2, "/invoices/2", 404, {"error": "b"}, template="/invoices/{id}", origin="scenario", scenario="gone"),
    ]
    generation = _gen(calls, "type", FieldOverride("GET /invoices/{id}", "$.error", "omit", status=404, state="gone"))
    assert generation.overrides[0]["applied_to"] == ["GET /invoices/{id} returns 404 given gone"]
    unmatched = _gen(calls, "type", FieldOverride("GET /invoices/{id}", "$.error", "omit", status=500))
    assert unmatched.overrides[0]["reason"] == "No interaction of the pact matches this operation, status and state."


def test_an_override_on_a_text_body_is_not_applied() -> None:
    generation = _gen(
        [call(1, "/reports/daily", 200, "x", template="/reports/{name}", media_type="text/plain")],
        "type",
        FieldOverride("GET /reports/{name}", "$.a", "type"),
    )
    assert generation.overrides[0]["not_applied"][0]["reason"] == "The response has no JSON body."


def test_rule_paths_quote_keys_that_are_not_identifiers() -> None:
    assert rule_path_text(["a", None, "b-c", 0, "it's"]) == "$.a[*]['b-c'][0]['it\\'s']"


def test_metadata_is_written_under_apiome() -> None:
    generation = generate_pact(
        [call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")],
        spec=VIEW,
        consumer="c",
        provider="p",
        options=GenerateOptions(),
        metadata={"generatedFrom": {"captureSession": "s"}},
    )
    assert generation.pact is not None
    assert generation.pact["metadata"]["apiome"] == {"generatedFrom": {"captureSession": "s"}}


# --- leaving interactions out (PFX-9.3) ------------------------------------------------------------


def test_a_named_interaction_is_left_out_and_reported() -> None:
    calls = [
        call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
        call(2, "/invoices/2", 404, {"error": "x"}, template="/invoices/{id}"),
        call(3, "/invoices/3", 404, {"error": "y"}, template="/invoices/{id}"),
    ]
    options = GenerateOptions(leave_out=("GET /invoices/{id} returns 404", "GET /invoices/{id} returns 404"))
    generation = generate_pact(calls, spec=VIEW, consumer="Orders UI", provider="Billing", options=options)
    assert [row["description"] for row in generation.interactions] == ["GET /invoices/{id} returns 200"]
    assert generation.pact is not None and len(generation.pact["interactions"]) == 1
    # Named twice, reported once, with the calls behind it.
    assert [(row["description"], row["calls"], row["reason"]) for row in generation.left_out_interactions] == [
        ("GET /invoices/{id} returns 404", 2, "Left out by request.")
    ]
    assert "_body" not in generation.left_out_interactions[0]


def test_a_name_no_interaction_has_is_reported_not_ignored() -> None:
    calls = [call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")]
    options = GenerateOptions(leave_out=("GET /nowhere returns 200",))
    generation = generate_pact(calls, spec=VIEW, consumer="Orders UI", provider="Billing", options=options)
    assert generation.pact is not None and len(generation.pact["interactions"]) == 1
    assert generation.left_out_interactions == [
        {
            "description": "GET /nowhere returns 200",
            "calls": 0,
            "reason": "No interaction by this name in the session; ignored.",
        }
    ]


def test_leaving_every_interaction_out_leaves_no_pact_and_says_so() -> None:
    calls = [call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}")]
    options = GenerateOptions(leave_out=("GET /invoices/{id} returns 200",))
    generation = generate_pact(calls, spec=VIEW, consumer="Orders UI", provider="Billing", options=options)
    assert generation.pact is None
    assert generation.empty_reason == "Every interaction was left out, so there is nothing to put in a pact."


# --- the spec reader -------------------------------------------------------------------------------


def test_the_spec_reader_lists_operations_and_declared_fields() -> None:
    assert ("GET", "/invoices/{id}") in VIEW.operations() and ("POST", "/invoices") in VIEW.operations()
    assert SpecView(None).operations() == []
    view = SpecView(
        {
            "openapi": "3.1.0",
            "paths": {"/a": {"parameters": [], "get": {}, "x-note": {}}},
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "lines": {"type": "array", "items": {"type": "object", "properties": {"sku": {}}}},
                            "next": {"$ref": "#/components/schemas/Node"},
                            "either": {"oneOf": [{"type": "object", "properties": {"hidden": {}}}]},
                        },
                    }
                }
            },
        }
    )
    assert view.operations() == [("GET", "/a")]
    fields = view.schema_fields({"$ref": "#/components/schemas/Node"})
    assert {"$.id", "$.lines", "$.lines[*].sku", "$.next", "$.next.id", "$.either"} <= fields
    assert "$.either.hidden" not in fields  # the document does not say which shape applies
    assert len(fields) < 200  # a recursive schema stops
    assert view.schema_fields(None) == set()


def test_the_spec_reader_follows_local_refs_and_refuses_others() -> None:
    view = SpecView(
        {"openapi": "3.1.0", "paths": {}, "components": {"schemas": {"A": {"$ref": "#/components/schemas/A"}}}}
    )
    assert view.resolve({"$ref": "#/components/schemas/A"}) is None  # a loop
    assert view.resolve({"$ref": "other.yaml#/X"}) is None
    assert view.resolve({"$ref": "#/nope"}) is None
    assert not view.available
    assert SpecView(None).response_schema("GET", "/x", 200, None) is None


def test_the_spec_reader_picks_the_most_literal_template() -> None:
    view = SpecView({"openapi": "3.1.0", "paths": {"/users/{id}": {}, "/users/me": {}}})
    assert view.match_template("/users/me") == "/users/me"
    assert view.match_template("/users/42") == "/users/{id}"
    assert view.match_template("/teams/1") is None


def test_the_spec_reader_falls_back_to_status_ranges_and_default() -> None:
    error = {
        "description": "e",
        "content": {"application/json": {"schema": {"type": "object", "properties": {"e": {"type": "string"}}}}},
    }
    view = SpecView({"openapi": "3.1.0", "paths": {"/a": {"get": {"responses": {"4XX": error, "default": error}}}}})
    assert view.response_schema("GET", "/a", 404, "application/problem+json") is not None
    assert view.response_schema("GET", "/a", 500, None) is not None
    assert view.response_schema("GET", "/b", 500, None) is None


def test_examples_come_from_the_schema_first() -> None:
    assert VIEW.example_for({"type": "string", "example": "x", "default": "y"}) == (True, "x")
    assert VIEW.example_for({"examples": ["e"]}) == (True, "e")
    assert VIEW.example_for({"enum": ["a", "b"]}) == (True, "a")
    assert VIEW.example_for({"type": "string", "format": "uuid"})[1] == "00000000-0000-4000-8000-000000000000"
    assert VIEW.example_for({"type": "integer"}) == (True, 0)
    assert VIEW.example_for({}) == (False, None)
    assert VIEW.example_for(None) == (False, None)


def test_schema_patterns_become_full_match_expressions() -> None:
    assert anchored_pattern("^a+$") == "^a+$"
    assert anchored_pattern("a+") == "^.*(?:a+).*$"


def test_schema_lookup_stops_at_one_of() -> None:
    view = SpecView({"openapi": "3.1.0", "paths": {}})
    assert view.schema_at({"type": "object", "properties": {"a": {"oneOf": [{"type": "string"}]}}}, ["a"]) is None
    assert view.schema_at({"type": "object", "additionalProperties": {"type": "integer"}}, ["k"]) == {"type": "integer"}
    assert view.schema_at({"allOf": [{"properties": {"a": {"type": "string"}}}]}, ["a"]) == {"type": "string"}


# --- the diff ----------------------------------------------------------------------------------------


def _interaction(
    method: str, path: str, status: int, body: Any, *, states: Any = None, v2_state: Any = None
) -> Dict[str, Any]:
    item: Dict[str, Any] = {"request": {"method": method, "path": path}, "response": {"status": status, "body": body}}
    if states:
        item["providerStates"] = [{"name": name} for name in states]
    if v2_state:
        item["providerState"] = v2_state
    return item


def test_the_diff_lists_new_dropped_and_changed_interactions() -> None:
    generated = _gen(
        [
            call(1, "/invoices/1", 200, _inv(1), template="/invoices/{id}"),
            call(
                2,
                "/invoices/7",
                404,
                {"error": "x"},
                template="/invoices/{id}",
                origin="scenario",
                scenario="not-found",
            ),
            call(3, "/customers/1", 200, {"id": 1, "name": "Ada"}, template="/customers/{id}"),
        ]
    ).pact
    assert generated is not None
    previous = {
        "interactions": [
            _interaction("GET", "/invoices/99", 200, {"id": 1, "amount": 2, "currency": "EUR"}),  # same fields
            _interaction("GET", "/customers/5", 200, {"id": 1, "name": "x", "phone": "y"}),  # phone dropped
            _interaction("POST", "/invoices", 201, {"id": 1}),  # no longer needed
        ],
        "metadata": {"pactSpecification": {"version": "2.0.0"}},
    }
    diff = diff_pacts(generated, previous, VIEW)
    assert diff["added"] == ["GET /invoices/{id} returns 404 given not-found"]
    assert diff["removed"] == ["POST /invoices returns 201"]
    assert diff["changed"] == [
        {"interaction": "GET /customers/{id} returns 200", "fields_added": [], "fields_removed": ["$.phone"]}
    ]
    assert diff["unchanged"] == 1
    assert diff["looser"] is True


def test_a_stricter_pact_is_not_looser_and_v2_states_pair() -> None:
    generated = _gen(
        [
            call(
                1,
                "/invoices/7",
                404,
                {"error": "x", "code": 1},
                template="/invoices/{id}",
                origin="scenario",
                scenario="gone",
            )
        ]
    ).pact
    assert generated is not None
    previous = {"interactions": [_interaction("GET", "/invoices/7", 404, {"error": "x"}, v2_state="gone")]}
    diff = diff_pacts(generated, previous, VIEW)
    assert diff["changed"] == [
        {"interaction": "GET /invoices/{id} returns 404 given gone", "fields_added": ["$.code"], "fields_removed": []}
    ]
    assert diff["looser"] is False


def test_response_fields_merge_array_items() -> None:
    assert response_fields({"a": [{"b": 1}, {"c": 2}]}) == {"$.a", "$.a[*].b", "$.a[*].c"}
