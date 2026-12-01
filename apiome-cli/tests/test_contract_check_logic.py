"""Unit tests for the pure helpers of ``apiome contract check`` — SCT-5.1 (#7396)."""

from __future__ import annotations

import pytest

from apiome_cli.contract_check import (
    DEFAULT_IGNORE_REASON,
    CheckInput,
    CheckInputError,
    build_request_body,
    exit_code_for_report,
    format_finding,
    operation_hint,
    parse_har_filters,
    parse_ignore_rules,
    read_inputs,
    render_report_text,
    spec_reference,
)
from apiome_cli.contract_exchange import FORMAT, MAX_EXCHANGES
from apiome_cli.exit_codes import EXIT_CONTRACT_FAILED, EXIT_CONTRACT_UNCHECKED, EXIT_SUCCESS


def test_spec_reference_builds_the_grammar() -> None:
    assert spec_reference(project="petstore", catalog=None, version="1.0.0") == "project/petstore/1.0.0"
    assert spec_reference(project=None, catalog="legacy", version="latest") == "catalog/legacy/latest"
    with pytest.raises(CheckInputError):
        spec_reference(project="a", catalog="b", version="1")
    with pytest.raises(CheckInputError):
        spec_reference(project="a", catalog=None, version=" ")


def test_operation_hint_reads_both_forms() -> None:
    assert operation_hint(None) is None
    assert operation_hint("getPet") == {"operationId": "getPet"}
    assert operation_hint("get /pets/{petId}") == {"method": "GET", "path": "/pets/{petId}"}
    for bad in ("", "GET pets"):
        with pytest.raises(CheckInputError):
            operation_hint(bad)


def test_ignore_rules_keep_colons_in_the_reason() -> None:
    rules = parse_ignore_rules(["a.b:why: because", "c.d"])
    assert rules == [{"code": "a.b", "reason": "why: because"}, {"code": "c.d", "reason": DEFAULT_IGNORE_REASON}]
    assert parse_ignore_rules(None) is None


def test_har_filters_group_by_key() -> None:
    filters = parse_har_filters(["URL=/api", "method=get", "status=2xx", "status=404"])
    assert filters is not None
    assert filters.urls == ("/api",)
    assert filters.methods == ("get",)
    assert filters.statuses == ("2xx", "404")
    assert parse_har_filters([]) is None


def test_a_batch_over_the_limit_is_refused_with_the_count() -> None:
    document = '{"format": "%s", "exchanges": [%s]}' % (
        FORMAT,
        ",".join(['{"request": {"method": "GET", "path": "/a"}}'] * (MAX_EXCHANGES // 2 + 1)),
    )
    item = CheckInput("a.json", document.encode())
    with pytest.raises(CheckInputError, match="LIMIT_EXCEEDED"):
        read_inputs([item, item])


def test_build_request_body_leaves_out_what_was_not_given() -> None:
    body = build_request_body(
        spec="project/p/1", exchanges=[{"request": {"method": "GET", "path": "/a"}}],
        profile="balanced", mode="provider", ignore=None, base_path=None,
    )
    assert set(body) == {"spec", "exchanges", "profile", "mode"}
    assert body["exchanges"]["format"] == FORMAT


def test_format_finding_without_an_expectation_uses_the_message() -> None:
    finding = {"code": "x", "message": "the header is missing", "exchangePointer": "/request/headers"}
    assert format_finding(finding) == "the header is missing at /request/headers"
    assert format_finding({"code": "x"}) == "x"
    long_value = {"expected": "string", "actual": "y" * 200}
    # A long actual value is cut to one short line with an ellipsis.
    assert format_finding(long_value).endswith("…")
    assert len(format_finding(long_value)) < 120


@pytest.mark.parametrize(
    ("verdicts", "fail_on_unchecked", "code"),
    [
        (["passed"], False, EXIT_SUCCESS),
        (["passed", "unchecked"], False, EXIT_SUCCESS),
        (["passed", "unchecked"], True, EXIT_CONTRACT_UNCHECKED),
        (["failed", "unchecked"], True, EXIT_CONTRACT_FAILED),
        (["failed"], False, EXIT_CONTRACT_FAILED),
    ],
)
def test_exit_code_counts_exchanges_when_there_is_no_summary(
    verdicts: list[str], fail_on_unchecked: bool, code: int
) -> None:
    report = {"exchanges": [{"index": i, "verdict": v} for i, v in enumerate(verdicts)]}
    assert exit_code_for_report(report, fail_on_unchecked=fail_on_unchecked) == code


def test_a_response_only_exchange_renders() -> None:
    report = {
        "spec": {"ref": "project/p/1"},
        "verdict": "passed",
        "exchanges": [
            {"index": 0, "verdict": "passed", "resolution": {"outcome": "matched", "operation": {"method": "GET", "path": "/a"}}},
        ],
    }
    text = render_report_text(report)
    assert "[passed] #1 (response only)" in text
    assert "GET /a" in text
    assert "Coverage" not in text
