"""``apiome schema test --format``: a run as JUnit, Markdown or SARIF — SCT-9.4 (#7479). Pure.

Every rendering reads the report of :func:`apiome_cli.schema_test.build_report`, so ``--format`` works
for payload files, suites and generated cases alike, with or without a Contracts report. JUnit is what
``--junit`` writes. A SARIF result sits on the payload file it is about.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Mapping, Optional
from urllib.parse import quote

from apiome_cli.contract_check import format_finding
from apiome_cli.schema_test import STATUS_ERROR, STATUS_FAILED, STATUS_PASSED, render_junit, suggestion_lines

__all__ = ["FORMATS", "render_markdown", "render_sarif"]

#: The SARIF rule of a case that failed with no finding to show: a payload that should be refused was not.
RULE_VERDICT = "schema-test.verdict"
#: The SARIF rule of a case that could not be checked.
RULE_UNCHECKED = "schema-test.unchecked"

#: SARIF ``level`` per finding severity.
_LEVELS = {"error": "error", "warning": "warning", "info": "note"}


def _findings(case: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """A case's findings in one shape, whichever way it was judged.

    Args:
        case: A case of the report.

    Returns:
        ``rule``, ``severity``, ``where`` (into the payload), ``spec`` (into the schema's document) and
        ``message`` per finding: those of the Contracts report that no rule ignores, else the validator's.
    """
    report = case.get("report")
    if isinstance(report, Mapping):
        return [
            {
                "rule": str(finding.get("code")),
                "severity": str(finding.get("severity") or "error"),
                "where": str(finding.get("exchangePointer") or ""),
                "spec": str(finding.get("specPointer") or ""),
                "message": format_finding(finding),
            }
            for finding in report.get("findings") or []
            if not finding.get("ignored")
        ]
    return [
        {
            "rule": str(finding.get("keyword") or "schema"),
            "severity": "error",
            "where": str(finding.get("pointer") or ""),
            "spec": str(finding.get("schema_pointer") or ""),
            "message": str(finding.get("message") or ""),
        }
        for finding in case.get("findings") or []
    ]


def _cell(value: Any) -> str:
    """Text safe inside a Markdown table cell."""
    return " ".join(str(value).replace("\\", "\\\\").replace("|", "\\|").split())


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a run as Markdown, for a job summary or a pull-request comment.

    Args:
        report: The run's report.

    Returns:
        The text, newline-terminated.
    """
    summary = report["summary"]
    verdict = "passed" if not summary["failed"] and not summary["errors"] else "failed"
    about = [f"**Schema:** `{report['schema_ref']}`"]
    if report.get("profile"):
        about.append(f"**Profile:** {report['profile']}")
        about.append(f"**Reading:** {report['mode']}")
    lines = [
        f"## Schema test: {verdict}",
        "",
        " · ".join(about),
        "",
        "| Outcome | Cases |",
        "| --- | --- |",
        f"| passed | {summary['passed']} |",
        f"| failed | {summary['failed']} |",
        f"| could not be checked | {summary['errors']} |",
    ]
    for status, heading in ((STATUS_FAILED, "Failed"), (STATUS_ERROR, "Could not be checked")):
        cases = [case for case in report["cases"] if case["status"] == status]
        if cases:
            lines += ["", f"### {heading}"]
        for case in cases:
            lines += ["", f"#### {_cell(case['id'])}", "", _cell(case["message"])]
            suggested = suggestion_lines(case.get("suggestions"))
            if suggested:
                lines += ["", *(f"- {_cell(line)}" for line in suggested)]
            findings = _findings(case)
            if findings:
                lines += ["", "| Severity | Rule | Where | Finding |", "| --- | --- | --- | --- |"]
                for item in findings:
                    where = _cell(item["where"]) or "/"
                    lines.append(f"| {item['severity']} | `{item['rule']}` | `{where}` | {_cell(item['message'])} |")
    return "\n".join(lines) + "\n"


def _sarif_result(
    report: Mapping[str, Any], case: Mapping[str, Any], *, rule: str, level: str, text: str, where: str = "", spec: str = ""
) -> Dict[str, Any]:
    """One SARIF result, on the payload file or — without one — on the schema reference.

    Args:
        report: The run's report.
        case: The case it is about.
        rule: The rule id.
        level: The SARIF level.
        text: What is wrong.
        where: Pointer into the payload.
        spec: Pointer into the schema's document.

    Returns:
        The result.
    """
    path = case.get("path")
    # A file name may hold what a URI may not; a payload from stdin has no file.
    uri = quote(str(path).replace("\\", "/"), safe="/~!$&'()*+,;=@") if path else quote(report["schema_ref"], safe="/")
    location: Dict[str, Any] = {"physicalLocation": {"artifactLocation": {"uri": uri}, "region": {"startLine": 1}}}
    if where:
        location["logicalLocations"] = [{"fullyQualifiedName": where, "kind": "member"}]
    return {
        "ruleId": rule,
        "level": level,
        "message": {"text": f"{case['id']}: {text}"},
        "locations": [location],
        "partialFingerprints": {"apiomeSchemaTest/v1": f"{case['id']}|{rule}|{where}|{spec}"},
        "properties": {"schema": report["schema_ref"], "specPointer": spec},
    }


def render_sarif(report: Mapping[str, Any], *, tool_version: Optional[str] = None) -> str:
    """Render a run as SARIF 2.1.0, for code scanning.

    A case that passed as it should adds only its warnings and notes; the findings that make a payload
    invalid *as expected* are not problems and are left out.

    Args:
        report: The run's report.
        tool_version: The CLI's version, for the tool entry.

    Returns:
        The JSON text, newline-terminated.
    """
    results: List[Dict[str, Any]] = []
    for case in report["cases"]:
        findings = _findings(case) if case["expected_valid"] else []
        for item in findings:
            level = _LEVELS.get(item["severity"], "warning")
            results.append(
                _sarif_result(
                    report,
                    case,
                    rule=item["rule"],
                    level=level,
                    text=item["message"],
                    where=item["where"],
                    spec=item["spec"],
                )
            )
        if case["status"] == STATUS_ERROR:
            results.append(_sarif_result(report, case, rule=RULE_UNCHECKED, level="warning", text=case["message"]))
        elif case["status"] != STATUS_PASSED and not findings:
            results.append(_sarif_result(report, case, rule=RULE_VERDICT, level="error", text=case["message"]))
    driver: Dict[str, Any] = {
        "name": "apiome schema test",
        "informationUri": "https://docs.apiome.dev/reference/cli",
        "rules": [{"id": rule} for rule in sorted({result["ruleId"] for result in results})],
    }
    if tool_version:
        driver["version"] = tool_version
    log = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": {"driver": driver}, "results": results}],
    }
    return json.dumps(log, indent=2, ensure_ascii=False) + "\n"


#: ``--format`` value → its rendering.
FORMATS: Dict[str, Callable[[Mapping[str, Any]], str]] = {
    "junit": render_junit,
    "md": render_markdown,
    "sarif": render_sarif,
}
