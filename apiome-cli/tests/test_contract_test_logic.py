"""Unit tests for :mod:`apiome_cli.contract_test` — SCT-5.2 (#7397): policy, selection, renderings, exit code."""

from __future__ import annotations

from xml.etree import ElementTree

import pytest

from apiome_cli.contract_test import (
    MAX_MESSAGE_CHARS,
    CaseResult,
    ContractResult,
    SuiteResult,
    case_from_entry,
    case_from_trace_report,
    detect_build_url,
    exchange_batch,
    exit_code_for_suite,
    policy_version,
    record_message,
    render_junit,
    render_markdown,
    render_text,
    select_cases,
    suite_json,
    trace_body,
)
from apiome_cli.exit_codes import (
    EXIT_CONTRACT_FAILED,
    EXIT_CONTRACT_UNCHECKED,
    EXIT_ERROR,
    EXIT_SUCCESS,
    EXIT_USAGE,
)

_FAIL = {"code": "response.body.schema", "severity": "error", "expected": "integer", "actual": "x"}


def _contract(*verdicts: str, error: str | None = None, error_exit: int = EXIT_ERROR) -> ContractResult:
    cases = [CaseResult(position=i, name=f"c{i}", verdict=v, findings=[_FAIL] if v == "failed" else []) for i, v in enumerate(verdicts)]
    return ContractResult(label="a.contract.yaml", name="A", cases=cases, error=error, error_exit=error_exit)


@pytest.mark.parametrize(
    ("policy", "override", "expected"),
    [
        ("latest-published", None, "latest-published"),
        ("every-version", None, "latest"),
        ("pinned:2.0.0", None, "2.0.0"),
        ("pinned:2.0.0", " 3.0.0-draft ", "3.0.0-draft"),
        ("", "", "latest-published"),
    ],
)
def test_policy_version(policy: str, override: str | None, expected: str) -> None:
    assert policy_version(policy, override) == expected


def test_select_cases_filters_by_tag_and_name_and_keeps_disabled_apart() -> None:
    cases = [
        {"name": "one", "tags": ["smoke"]},
        {"name": "two", "tags": ["slow"]},
        {"name": "three", "tags": ["smoke"], "enabled": False},
        {"tags": ["smoke"]},
    ]
    to_check, disabled = select_cases(cases, tags=["smoke"])
    assert [(c.position, c.name) for c in to_check] == [(0, "one"), (3, "case 4")]
    assert [c.name for c in disabled] == ["three"]
    to_check, disabled = select_cases(cases, names=["two"])
    assert [c.name for c in to_check] == ["two"] and disabled == []
    to_check, _ = select_cases(cases, tags=["smoke"], names=["two"])
    assert to_check == []


def test_exchange_batch_names_every_case_and_drops_case_only_keys() -> None:
    to_check, _ = select_cases([{"request": {"method": "GET"}, "tags": ["a"], "enabled": True}])
    assert exchange_batch(to_check) == [{"request": {"method": "GET"}, "name": "case 1"}]


def test_trace_body_reads_the_workflow_where_the_trace_says_or_from_the_spec() -> None:
    stored = {"kind": "trace", "trace": {"workflow": {"id": "w", "revision": "project/flows/1"}}}
    body = trace_body(stored, spec="project/p/2", profile="strict", mode="consumer", ignore=[{"code": "x", "reason": "y"}])
    assert body["workflow"] == "project/flows/1" and body["spec"] == "project/p/2"
    assert body["ignore"] == [{"code": "x", "reason": "y"}]
    assert trace_body({"trace": {"workflow": {"id": "w"}}}, spec="project/p/2", profile="balanced", mode="provider", ignore=None)[
        "workflow"
    ] == "project/p/2"


def test_case_from_entry_and_trace_report() -> None:
    entry = {"name": None, "verdict": "failed", "findings": [_FAIL], "resolution": {"operation": {"method": "GET", "path": "/p"}}}
    case = case_from_entry(entry, position=2, name="fallback")
    assert (case.name, case.verdict, case.operation, case.test_name) == ("fallback", "failed", "GET /p", "#3 fallback")
    trace = case_from_trace_report(
        {"verdict": "failed", "steps": [{"findings": [_FAIL]}, {"unchecked": [{"part": "criteria"}]}], "order": {"findings": [_FAIL]}},
        position=0,
        name="flow",
    )
    assert trace.kind == "trace" and len(trace.findings) == 2 and len(trace.unchecked) == 1


def test_contract_and_suite_verdicts() -> None:
    assert _contract("passed", "unchecked").verdict == "unchecked"
    assert _contract("passed", "failed", "unchecked").verdict == "failed"
    assert _contract("disabled").verdict == "skipped"
    assert _contract("passed", error="boom").verdict == "error"
    assert SuiteResult([_contract("passed"), _contract(error="boom")]).verdict == "error"
    assert SuiteResult([_contract("passed"), _contract("failed"), _contract(error="x")]).verdict == "failed"
    assert SuiteResult([]).verdict == "skipped"


@pytest.mark.parametrize(
    ("contracts", "flag", "expected"),
    [
        ([_contract("passed")], False, EXIT_SUCCESS),
        ([_contract("unchecked")], False, EXIT_SUCCESS),
        ([_contract("unchecked")], True, EXIT_CONTRACT_UNCHECKED),
        ([_contract("failed"), _contract(error="x", error_exit=EXIT_USAGE)], True, EXIT_CONTRACT_FAILED),
        ([_contract("unchecked"), _contract(error="x")], True, EXIT_ERROR),
        ([_contract(error="x"), _contract(error="y", error_exit=EXIT_USAGE)], False, EXIT_USAGE),
    ],
)
def test_exit_code_for_suite(contracts: list[ContractResult], flag: bool, expected: int) -> None:
    assert exit_code_for_suite(SuiteResult(contracts), fail_on_unchecked=flag) == expected


def test_junit_is_valid_xml_with_escaped_names_and_no_timing() -> None:
    contract = ContractResult(
        label="a&b.contract.yaml",
        name="A",
        cases=[
            CaseResult(position=0, name='<quoted "name">', verdict="failed", findings=[_FAIL]),
            CaseResult(position=1, name="u", verdict="unchecked", unchecked=[{"part": "body", "reason": "no schema"}]),
        ],
    )
    xml = render_junit(SuiteResult([contract, _contract(error="down")]))
    root = ElementTree.fromstring(xml.split("\n", 1)[1])
    assert root.attrib == {"name": "apiome contract test", "tests": "3", "failures": "1", "errors": "1", "skipped": "1"}
    names = [case.get("name") for case in root.iter("testcase")]
    assert names == ['#1 <quoted "name">', "#2 u", "(contract)"]
    assert root.find("testsuite/testcase/skipped").get("message") == "body: no schema"
    assert "time" not in xml and "timestamp" not in xml


def test_a_failed_case_without_an_error_finding_says_why() -> None:
    case = CaseResult(position=0, name="n", verdict="failed", reason="Expected invalid, but it is valid.")
    text = render_text(SuiteResult([ContractResult(label="a", name="A", cases=[case])]))
    assert "a › #1 n › Expected invalid, but it is valid." in text


def test_ignored_and_warning_findings_do_not_count_as_failures() -> None:
    findings = [{**_FAIL, "ignored": True}, {**_FAIL, "severity": "warning"}, _FAIL]
    case = CaseResult(position=0, name="n", verdict="failed", findings=findings)
    text = render_text(SuiteResult([ContractResult(label="a", name="A", cases=[case])]))
    assert text.count("response.body.schema") == 2  # the case row and the Failures line, once each


def test_markdown_escapes_cells_and_lists_errors_and_recorded_runs() -> None:
    recorded = ContractResult(label="x|y", name="N", cases=[CaseResult(0, "c")], recorded={"slug": "s", "run": 3})
    md = render_markdown(SuiteResult([recorded, _contract(error="down | out")]))
    assert "| `x\\|y` N |" in md
    assert "- `a.contract.yaml`: down \\| out" in md
    assert "- `x\\|y` → run #3 of `s`" in md


def test_suite_json_shape() -> None:
    report = suite_json(SuiteResult([_contract("passed", "failed", "disabled")]))
    assert report["verdict"] == "failed"
    assert report["summary"]["byVerdict"] == {"passed": 1, "failed": 1, "unchecked": 0}
    assert report["summary"]["disabled"] == 1
    assert [case["test"] for case in report["contracts"][0]["cases"]] == ["#1 c0", "#2 c1", "#3 c2"]


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({}, None),
        (
            {"GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "a/b", "GITHUB_RUN_ID": "9"},
            "https://github.com/a/b/actions/runs/9",
        ),
        ({"CI_JOB_URL": "https://gitlab.com/a/b/-/jobs/1"}, "https://gitlab.com/a/b/-/jobs/1"),
        ({"BUILD_URL": "https://jenkins/job/1/"}, "https://jenkins/job/1/"),
        (
            {"BITBUCKET_GIT_HTTP_ORIGIN": "https://bitbucket.org/a/b", "BITBUCKET_BUILD_NUMBER": "5"},
            "https://bitbucket.org/a/b/pipelines/results/5",
        ),
        (
            {"SYSTEM_COLLECTIONURI": "https://dev.azure.com/o/", "SYSTEM_TEAMPROJECT": "p", "BUILD_BUILDID": "7"},
            "https://dev.azure.com/o/p/_build/results?buildId=7",
        ),
    ],
)
def test_detect_build_url(environ: dict[str, str], expected: str | None) -> None:
    assert detect_build_url(environ) == expected


def test_record_message_is_capped() -> None:
    assert record_message(commit=None, build_url=None) == "apiome contract test"
    assert record_message(commit="abc", build_url="https://ci/1", source="s/a.yaml") == (
        "apiome contract test · s/a.yaml · commit abc · build https://ci/1"
    )
    assert len(record_message(commit="c" * 2000, build_url=None)) == MAX_MESSAGE_CHARS
