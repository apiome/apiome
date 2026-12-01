"""The Contracts check report in JSON, JUnit, Markdown and SARIF — SCT-2.5 (#7382).

Golden tests: ``tests/golden/contract_check_report/input.json`` holds one spec, a batch of
exchanges through every report path and the options; the report built from it and its three
renderings must equal the committed ``report.json``, ``report.junit.xml``, ``report.md`` and
``report.sarif.json``. Regenerate them with ``UPDATE_CONTRACT_CHECK_GOLDENS=1``.

The other tests check what the renderings say against the report itself, so the four shapes agree.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Dict
from xml.etree import ElementTree

import pytest

from app.contract_check_findings import RULES
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_report import (
    SARIF_NEGATIVE_CASE_RULE,
    SARIF_RULE_PREFIX,
    negotiate_format,
    render_junit,
    render_markdown,
    render_report,
    render_sarif,
)
from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange import parse_exchange_json

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_report"
UPDATE = os.environ.get("UPDATE_CONTRACT_CHECK_GOLDENS") == "1"


def _report() -> Dict[str, Any]:
    """The report of the golden input."""
    data = json.loads((GOLDEN / "input.json").read_text(encoding="utf-8"))
    spec = CheckSpec(
        ref=data["spec"]["ref"], document=data["spec"]["document"], coordinates=data["spec"]["coordinates"]
    )
    exchanges = parse_exchange_json(json.dumps(data["exchanges"]))["exchanges"]
    return check_exchanges(
        spec,
        exchanges,
        policy=CheckPolicy(profile=data["profile"], ignore=parse_ignore_rules(data["ignore"])),
        mode=data["mode"],
        today=date.fromisoformat(data["today"]),
    )


REPORT = _report()


@pytest.mark.parametrize(
    ("name", "render"),
    [
        ("report.json", lambda report: json.dumps(report, indent=2, ensure_ascii=False) + "\n"),
        ("report.junit.xml", lambda report: render_junit(report) + "\n"),
        ("report.md", render_markdown),
        ("report.sarif.json", lambda report: render_sarif(report) + "\n"),
    ],
)
def test_golden(name: str, render: Any) -> None:
    """Each rendering of the golden batch equals its committed file."""
    text = render(REPORT)
    path = GOLDEN / name
    if UPDATE:
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{name} drifted; regenerate with UPDATE_CONTRACT_CHECK_GOLDENS=1"


def test_the_golden_batch_goes_through_every_path() -> None:
    """The fixture covers passed, failed, unchecked, both negative outcomes, ignored and expired rules."""
    verdicts = [entry["verdict"] for entry in REPORT["exchanges"]]
    assert verdicts == ["passed", "failed", "unchecked", "passed", "failed", "passed"]
    assert REPORT["verdict"] == "failed"
    assert REPORT["exchanges"][3]["rejectedBy"] == [
        {"code": "request.body.schema", "exchangePointer": "/request/body/json/name"}
    ]
    assert REPORT["exchanges"][4]["rejectedBy"] == []
    assert any("ignored" in finding for finding in REPORT["exchanges"][5]["findings"])
    assert [rule["rule"] for rule in REPORT["expiredIgnores"]] == [1]
    assert [rule["rule"] for rule in REPORT["exchanges"][1]["expiredIgnores"]] == [1]


def test_render_report_negotiates_media_types() -> None:
    """Each format comes back with its media type; JSON is the report itself."""
    assert render_report(REPORT, "junit")[1] == "application/junit+xml"
    assert render_report(REPORT, "markdown")[1].startswith("text/markdown")
    assert render_report(REPORT, "sarif")[1] == "application/sarif+json"
    text, media = render_report(REPORT, "json")
    assert media == "application/json" and json.loads(text) == REPORT


@pytest.mark.parametrize(
    ("accept", "fmt"),
    [
        (None, "json"),
        ("", "json"),
        ("application/json", "json"),
        ("*/*", "json"),
        ("application/junit+xml", "junit"),
        ("application/xml", "junit"),
        ("text/markdown; charset=utf-8", "markdown"),
        ("application/sarif+json", "sarif"),
        ("text/html, application/sarif+json;q=0.9", "sarif"),
        ("application/json, text/markdown", "markdown"),
    ],
)
def test_negotiate_format(accept: Any, fmt: str) -> None:
    """The first listed JUnit, Markdown or SARIF media type wins; anything else is JSON."""
    assert negotiate_format(accept) == fmt


def test_junit_counts_and_cases_match_the_report() -> None:
    """One testcase per exchange; failures and skips as the summary counts them."""
    root = ElementTree.fromstring(render_junit(REPORT).split("\n", 1)[1])
    counts = REPORT["summary"]["byVerdict"]
    assert root.get("tests") == str(len(REPORT["exchanges"]))
    assert root.get("failures") == str(counts["failed"]) and root.get("skipped") == str(counts["unchecked"])
    cases = root.findall("./testsuite/testcase")
    assert len(cases) == len(REPORT["exchanges"])
    for case, entry in zip(cases, REPORT["exchanges"]):
        assert (case.find("failure") is not None) is (entry["verdict"] == "failed")
        assert (case.find("skipped") is not None) is (entry["verdict"] == "unchecked")
    failure = cases[1].find("failure")
    assert failure is not None and failure.get("type") == "response.body.schema"
    negative = cases[4].find("failure")
    assert negative is not None and negative.get("type") == SARIF_NEGATIVE_CASE_RULE


def test_junit_strips_characters_xml_forbids() -> None:
    """A control character in an exchange name never breaks the XML."""
    report = json.loads(json.dumps(REPORT))
    report["exchanges"][1]["name"] = "bad\x01name"
    ElementTree.fromstring(render_junit(report).split("\n", 1)[1])


def test_sarif_lists_counting_findings_and_accepted_negative_cases() -> None:
    """Ignored findings are left out; every rule has its summary; fingerprints are set."""
    document = json.loads(render_sarif(REPORT))
    run = document["runs"][0]
    expected = sum(1 for entry in REPORT["exchanges"] for f in entry["findings"] if "ignored" not in f) + 1
    assert len(run["results"]) == expected
    rule_ids = {rule["id"] for rule in run["tool"]["driver"]["rules"]}
    assert f"{SARIF_RULE_PREFIX}{SARIF_NEGATIVE_CASE_RULE}" in rule_ids
    assert f"{SARIF_RULE_PREFIX}request.header.undeclared" not in rule_ids
    for rule in run["tool"]["driver"]["rules"]:
        code = rule["id"].removeprefix(SARIF_RULE_PREFIX)
        if code in RULES:
            assert rule["fullDescription"]["text"] == RULES[code].summary
    assert all(result["partialFingerprints"] for result in run["results"])


def test_markdown_escapes_pipes_and_lists_what_did_not_pass() -> None:
    """A pipe in a name never breaks a table; failed and unchecked exchanges have sections."""
    text = render_markdown(REPORT)
    assert "Traced \\| debug call" not in text  # it passed, so it is not listed
    assert "### Failed" in text and "### Unchecked" in text
    report = json.loads(json.dumps(REPORT))
    report["exchanges"][1]["findings"][0]["message"] = "a | b"
    assert "a \\| b" in render_markdown(report)
