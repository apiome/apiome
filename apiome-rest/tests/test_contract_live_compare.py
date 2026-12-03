"""The stored response beside the live one — SCT-8.4 (#7421)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app.contract_live_compare import MAX_FINDINGS, compare_responses, json_type


def _response(body: Any = None, status: Optional[int] = 200, form: str = "json") -> Dict[str, Any]:
    out: Dict[str, Any] = {"headers": []}
    if status is not None:
        out["status"] = status
    if body is not None:
        out["body"] = {"contentType": "application/json", form: body}
    return out


def _codes(stored: Any, live: Any, **kwargs: Any) -> List[tuple]:
    result = compare_responses(stored, live, **kwargs)
    return [(finding.code, finding.exchange_pointer) for finding in result.findings]


@pytest.mark.parametrize(
    ("value", "name"),
    [(None, "null"), (True, "boolean"), (3, "number"), (3.5, "number"), ("a", "string"), ([], "array"), ({}, "object")],
)
def test_json_types(value: Any, name: str) -> None:
    assert json_type(value) == name


def test_the_same_shape_with_other_values_is_no_difference() -> None:
    stored = _response({"id": 1, "total": 9.5, "lines": [{"sku": "A"}], "note": None})
    live = _response({"id": 22, "total": 3, "lines": [{"sku": "B", "extra": True}], "note": "x", "new": 1})
    result = compare_responses(stored, live)
    assert result.findings == [] and result.checked is True and result.unchecked == []


def test_nothing_is_compared_without_a_stored_response() -> None:
    result = compare_responses(None, _response({"id": 1}))
    assert result.findings == [] and result.checked is False


def test_a_changed_status() -> None:
    [finding] = compare_responses(_response(status=200), _response(status=503)).findings
    assert finding.code == "live.status.changed" and finding.exchange_pointer == "/response/status"
    assert finding.message == "The stored response has status 200; the target answers 503."
    # Nothing here is the spec's, so the finding names both sides in its sentence only.
    assert finding.expected is None and finding.actual is None
    assert finding.severity == "error" and finding.part == "status"


def test_a_grpc_style_status_name_is_compared_as_text() -> None:
    assert _codes(_response(status=None) | {"status": "OK"}, _response(status=None) | {"status": "OK"}) == []


def test_missing_fields_are_named_by_pointer_at_any_depth() -> None:
    stored = _response({"a": {"b": {"c": 1}}, "list": [{"x": 1}, {"y": 2}], "a/b": 1})
    live = _response({"a": {"b": {}}, "list": [{}, {"y": 0}]})
    assert _codes(stored, live) == [
        ("live.field.missing", "/response/body/json/a/b/c"),
        ("live.field.missing", "/response/body/json/list/0/x"),
        ("live.field.missing", "/response/body/json/a~1b"),
    ]


def test_another_json_type() -> None:
    stored = _response({"id": 1, "tags": ["a"], "owner": {"n": 1}, "ok": True})
    live = _response({"id": "1", "tags": {"a": 1}, "owner": None, "ok": 1})
    assert _codes(stored, live) == [
        ("live.field.type", "/response/body/json/id"),
        ("live.field.type", "/response/body/json/tags"),
        ("live.field.type", "/response/body/json/owner"),
        ("live.field.type", "/response/body/json/ok"),
    ]
    finding = compare_responses(stored, live).findings[0]
    assert finding.message == "The stored response has a number at field `id`; the target answers with a string."


def test_stored_items_beyond_the_live_list_are_not_compared() -> None:
    assert _codes(_response({"items": [{"id": 1}, {"id": 2}]}), _response({"items": []})) == []


def test_a_json_body_that_is_gone_or_no_longer_json() -> None:
    assert _codes(_response({"id": 1}), _response()) == [("live.field.type", "/response/body")]
    assert _codes(_response({"id": 1}), _response("<html>", form="text")) == [("live.field.type", "/response/body")]


def test_a_stored_body_that_is_not_json_is_unchecked() -> None:
    result = compare_responses(_response("plain", form="text"), _response("other", form="text"))
    assert result.findings == []
    [part] = result.unchecked
    assert part.part == "body" and "not JSON" in part.reason


def test_graphql_is_compared_under_data_only() -> None:
    stored = _response({"data": {"user": {"id": "1", "name": "Ada"}}, "errors": [{"message": "old"}]})
    live = _response({"data": {"user": {"id": "2"}}})
    assert _codes(stored, live, protocol="graphql") == [("live.field.missing", "/response/body/json/data/user/name")]
    assert _codes(stored, _response({"errors": []}), protocol="graphql") == [
        ("live.field.missing", "/response/body/json/data")
    ]
    assert _codes(_response({"errors": [{"message": "x"}]}), live, protocol="graphql") == []


def test_at_most_fifty_differences_are_kept() -> None:
    stored = _response({f"f{i}": 1 for i in range(MAX_FINDINGS + 5)})
    result = compare_responses(stored, _response({}))
    assert len(result.findings) == MAX_FINDINGS and result.truncated is True
