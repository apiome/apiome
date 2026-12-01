"""Render a trace check report as JUnit, Markdown or SARIF — SCT-4.3 (#7394). Pure.

The report of :func:`app.contract_trace_check.check_trace` (with the ``spec`` and ``workflow`` the
route adds) leaves the platform in the same shapes as a check report
(:mod:`app.contract_check_report`), chosen by ``Accept``:

* **JUnit XML** — one ``<testcase>`` per checked step (``classname`` the step's operation), plus
  one for the order and completeness of the trace. A ``failed`` step is a ``<failure>`` listing its
  errors; an ``unchecked`` one, and an attempt a retry superseded, is ``<skipped>`` with the reason.
* **Markdown** — the verdict, a **step table** (each step's verdict and the verdict of each of its
  checks), then the order findings and the findings of every step that did not pass.
* **SARIF 2.1.0** — one result per finding that counts; a ``workflow.*`` finding points into the
  Arazzo document (the ``workflow`` reference), any other into the OpenAPI version.

The same helpers render a **trace case** of a saved contract inside a run's check report
(:func:`trace_findings`, :func:`step_table`): its findings carry ``step`` and their
``exchangePointer`` points into the trace.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Sequence, Tuple
from xml.etree import ElementTree

from .contract_check_findings import RULES, VERDICT_FAILED, VERDICT_UNCHECKED
from .contract_check_service import operation_label
from .gate_report_emit import (
    GATE_FORMAT_JUNIT,
    GATE_FORMAT_MARKDOWN,
    GATE_FORMAT_SARIF,
    media_type_for_format,
    to_sarif,
)
from .verification_evidence_export import xml_text

__all__ = [
    "SARIF_FINGERPRINT",
    "SARIF_RULE_PREFIX",
    "render_trace_junit",
    "render_trace_markdown",
    "render_trace_report",
    "render_trace_sarif",
    "sarif_results",
    "step_table",
    "trace_findings",
]

#: The SARIF rule id prefix (the same as a check's, so one rule set covers both).
SARIF_RULE_PREFIX = "apiome-contract-check/"
#: The ``partialFingerprints`` key a SARIF result is de-duplicated on.
SARIF_FINGERPRINT = "apiomeContractTrace/v1"

_TOOL_NAME = "apiome-contract-check"
_CHECKS = ("operation", "criteria", "dataflow", "outputs")
_CHECK_HEADINGS = ("Operation check", "Criteria", "Data flow", "Outputs")


def _counting(findings: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The findings that count: not ignored, error severity."""
    return [f for f in findings if "ignored" not in f and f.get("severity") == "error"]


def _cell(value: Any) -> str:
    """Text safe inside a Markdown table cell (pipes escaped, line breaks flattened)."""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _step_label(step: Mapping[str, Any]) -> str:
    """``#<n> <stepId>`` (1-based call number), with the attempt when it is a retry."""
    label = f"#{step['exchange'] + 1} {step['stepId']}"
    return label + (f" (attempt {step['attempt']})" if step.get("attempt", 1) > 1 else "")


def _step_operation(step: Mapping[str, Any]) -> str:
    """``METHOD /path`` of the operation the step's call landed on, or ``unresolved``."""
    return operation_label((step.get("resolution") or {}).get("operation"))


def trace_findings(report: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Every finding of a trace report, in one list, pointing into the trace.

    The findings of superseded attempts are left out (they do not count). A step's findings point
    into its own exchange; here their ``exchangePointer`` is prefixed with ``/steps/<n>`` so it points
    into the trace document, as the order findings already do.

    Args:
        report: A trace report (or a trace case's run entry, which holds the same ``steps`` and
            ``order``).

    Returns:
        The findings, steps first (in trace order), then order and completeness.
    """
    out: List[Dict[str, Any]] = []
    for step in report.get("steps") or []:
        if step.get("superseded"):
            continue
        for finding in step.get("findings") or []:
            out.append(
                {
                    **finding,
                    "step": finding.get("step") or step["stepId"],
                    "exchangePointer": f"/steps/{step['exchange']}{finding.get('exchangePointer', '')}",
                }
            )
    out.extend(dict(finding) for finding in (report.get("order") or {}).get("findings") or [])
    return out


def step_table(steps: Sequence[Mapping[str, Any]]) -> List[str]:
    """The Markdown step table: one row per checked call.

    Args:
        steps: The report's ``steps``.

    Returns:
        The table lines (empty when no call was mapped to a step).
    """
    if not steps:
        return []
    lines = [
        "| Call | Step | Operation | Verdict | " + " | ".join(_CHECK_HEADINGS) + " |",
        "| --- | --- | --- | --- |" + " --- |" * len(_CHECKS),
    ]
    for step in steps:
        verdict = "superseded" if step.get("superseded") else step["verdict"]
        checks = step.get("checks") or {}
        cells = " | ".join(checks.get(name, "—") for name in _CHECKS)
        lines.append(
            f"| {step['exchange'] + 1} | `{_cell(step['stepId'])}`"
            + (f" (attempt {step['attempt']})" if step.get("attempt", 1) > 1 else "")
            + f" | {_cell(_step_operation(step))} | {verdict} | {cells} |"
        )
    return lines


def _findings_table(findings: Sequence[Mapping[str, Any]]) -> List[str]:
    """The Markdown table of some findings (empty when there are none)."""
    if not findings:
        return []
    lines = ["| Severity | Code | Where | Message |", "| --- | --- | --- | --- |"]
    for finding in findings:
        severity = finding["severity"] + (" (ignored)" if "ignored" in finding else "")
        where = _cell(finding["exchangePointer"])
        lines.append(f"| {severity} | `{finding['code']}` | `{where}` | {_cell(finding['message'])} |")
    return lines


def _workflow_line(report: Mapping[str, Any]) -> str:
    """``**Workflow:** … · **Spec:** … · **Profile:** … · **Reading:** …``."""
    workflow = report.get("workflow") if isinstance(report.get("workflow"), Mapping) else {"id": report.get("workflow")}
    spec = report.get("spec") or {}
    parts = [f"**Workflow:** `{workflow.get('id')}`" + (f" (`{workflow['ref']}`)" if workflow.get("ref") else "")]
    if spec.get("ref"):
        version = f" (version {spec['versionLabel']})" if spec.get("versionLabel") else ""
        parts.append(f"**Spec:** `{spec['ref']}`{version}")
    parts += [f"**Profile:** {report.get('profile')}", f"**Reading:** {report.get('mode')}"]
    return " · ".join(parts)


def _unchecked_reasons(entries: Sequence[Mapping[str, Any]]) -> List[str]:
    """Bullet lines for unchecked parts."""
    return [f"- {_cell(entry['reason'])}" for entry in entries]


def render_trace_markdown(report: Mapping[str, Any]) -> str:
    """Render a trace report as Markdown, for a pull-request comment.

    Args:
        report: The trace report.

    Returns:
        The Markdown text, ending in a newline.
    """
    summary = report["summary"]
    lines = [f"## Trace check: {report['verdict']}", "", _workflow_line(report), ""]
    counts = summary["byVerdict"]
    lines.append(
        f"{summary['exchanges']} calls, {summary['steps']} checked steps: "
        f"{counts.get('passed', 0)} passed, {counts.get('failed', 0)} failed, {counts.get('unchecked', 0)} unchecked"
        + (f", {summary['superseded']} superseded by a retry." if summary.get("superseded") else ".")
    )
    table = step_table(report.get("steps") or [])
    if table:
        lines += [""] + table
    order = report.get("order") or {}
    if order.get("findings") or order.get("unchecked"):
        lines += ["", f"### Order and completeness: {order.get('verdict')}"]
        if order.get("findings"):
            lines += [""] + _findings_table(order["findings"])
        if order.get("unchecked"):
            lines += [""] + _unchecked_reasons(order["unchecked"])
    if report.get("expiredIgnores"):
        lines += ["", "**Expired ignore rules** (no longer ignoring):"]
        for rule in report["expiredIgnores"]:
            lines.append(f"- rule {rule['rule']}, expired {rule.get('expires')}: {_cell(rule['reason'])}")
    for verdict, heading in ((VERDICT_FAILED, "Failed steps"), (VERDICT_UNCHECKED, "Unchecked steps")):
        steps = [s for s in report.get("steps") or [] if s["verdict"] == verdict and not s.get("superseded")]
        if not steps:
            continue
        lines += ["", f"### {heading}"]
        for step in steps:
            lines += ["", f"#### {_cell(_step_label(step))} → {_step_operation(step)}"]
            if step.get("findings"):
                lines += [""] + _findings_table(step["findings"])
            if step.get("unchecked"):
                lines += [""] + _unchecked_reasons(step["unchecked"])
    return "\n".join(lines) + "\n"


def render_trace_junit(report: Mapping[str, Any]) -> str:
    """Render a trace report as JUnit XML.

    Args:
        report: The trace report.

    Returns:
        The XML text with an ``<?xml?>`` declaration.
    """
    steps = list(report.get("steps") or [])
    order = report.get("order") or {}
    failures = sum(1 for s in steps if s["verdict"] == VERDICT_FAILED and not s.get("superseded"))
    failures += 1 if order.get("verdict") == VERDICT_FAILED else 0
    skipped = sum(1 for s in steps if s["verdict"] == VERDICT_UNCHECKED or s.get("superseded"))
    attributes = {"tests": str(len(steps) + 1), "failures": str(failures), "errors": "0", "skipped": str(skipped)}
    workflow = report.get("workflow") if isinstance(report.get("workflow"), Mapping) else {"id": report.get("workflow")}
    root = ElementTree.Element("testsuites", {"name": _TOOL_NAME, **attributes})
    suite = ElementTree.SubElement(root, "testsuite", {"name": xml_text(str(workflow.get("id"))), **attributes})
    properties = ElementTree.SubElement(suite, "properties")
    spec = report.get("spec") or {}
    for name, value in (
        ("workflow", workflow.get("id")),
        ("workflowRef", workflow.get("ref")),
        ("spec", spec.get("ref")),
        ("revisionId", spec.get("revisionId")),
        ("profile", report.get("profile")),
        ("mode", report.get("mode")),
        ("verdict", report.get("verdict")),
    ):
        if value is not None:
            ElementTree.SubElement(properties, "property", {"name": name, "value": xml_text(str(value))})
    for step in steps:
        case = ElementTree.SubElement(
            suite, "testcase", {"classname": xml_text(_step_operation(step)), "name": xml_text(_step_label(step))}
        )
        if step.get("superseded"):
            ElementTree.SubElement(case, "skipped", {"message": "superseded by a retry"})
        elif step["verdict"] == VERDICT_UNCHECKED:
            reasons = [entry["reason"] for entry in step.get("unchecked") or []]
            ElementTree.SubElement(
                case, "skipped", {"message": xml_text(reasons[0] if reasons else "nothing could be checked")}
            )
        elif step["verdict"] == VERDICT_FAILED:
            _failure(case, step.get("findings") or [])
    case = ElementTree.SubElement(suite, "testcase", {"classname": "workflow", "name": "order and completeness"})
    if order.get("verdict") == VERDICT_FAILED:
        _failure(case, order.get("findings") or [])
    elif order.get("verdict") == VERDICT_UNCHECKED:
        ElementTree.SubElement(case, "skipped", {"message": "no call was mapped to a step"})
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="unicode")


def _failure(case: ElementTree.Element, findings: Sequence[Mapping[str, Any]]) -> None:
    """Add a ``<failure>`` listing the errors that count."""
    errors = _counting(findings) or list(findings)
    first = errors[0] if errors else {"message": "failed", "code": "failed"}
    failure = ElementTree.SubElement(
        case, "failure", {"message": xml_text(str(first["message"])), "type": xml_text(str(first["code"]))}
    )
    failure.text = xml_text("\n".join(f"{f['code']} at {f['exchangePointer']}: {f['message']}" for f in errors))


def sarif_results(report: Mapping[str, Any], *, label: str = "") -> List[Dict[str, Any]]:
    """The SARIF results of a trace report: one per finding no ignore rule accepted.

    Args:
        report: A trace report, or a trace case's run entry.
        label: A prefix for messages (a run names the case).

    Returns:
        Results in the shape :func:`app.gate_report_emit.to_sarif` reads.
    """
    workflow = report.get("workflow") if isinstance(report.get("workflow"), Mapping) else {"id": report.get("workflow")}
    workflow_ref = workflow.get("ref") or f"workflow {workflow.get('id')}"
    spec_ref = (report.get("spec") or {}).get("ref") or "spec"
    results: List[Dict[str, Any]] = []
    for finding in trace_findings(report):
        if "ignored" in finding:
            continue
        on_workflow = str(finding["code"]).startswith("workflow.")
        where = workflow_ref if on_workflow else spec_ref
        step = finding.get("step")
        prefix = f"{label}{'step ' + step + ': ' if step else ''}"
        results.append(
            {
                "rule_id": finding["code"],
                "severity": finding["severity"],
                "message": f"{prefix}{finding['message']}",
                "location": {"path": f"{where}#{finding['specPointer']}"},
                "partial_fingerprints": {
                    SARIF_FINGERPRINT: f"{workflow.get('id')}|{step}|{finding['code']}|{finding['exchangePointer']}"
                },
                "properties": {
                    "step": step,
                    "exchangePointer": finding["exchangePointer"],
                    "specPointer": finding["specPointer"],
                },
            }
        )
    return results


def render_trace_sarif(report: Mapping[str, Any]) -> str:
    """Render a trace report as SARIF 2.1.0.

    Args:
        report: The trace report.

    Returns:
        The SARIF JSON text, keys sorted.
    """
    document = to_sarif(sarif_results(report), tool_name=_TOOL_NAME, tool_version="1", rule_prefix=SARIF_RULE_PREFIX)
    run = document["runs"][0]
    for rule in run["tool"]["driver"]["rules"]:
        code = rule["id"].removeprefix(SARIF_RULE_PREFIX)
        if code in RULES:
            rule["fullDescription"] = {"text": RULES[code].summary}
    workflow = report.get("workflow") if isinstance(report.get("workflow"), Mapping) else {"id": report.get("workflow")}
    run["properties"] = {
        "workflow": workflow.get("id"),
        "workflowRef": workflow.get("ref"),
        "spec": (report.get("spec") or {}).get("ref"),
        "profile": report.get("profile"),
        "mode": report.get("mode"),
        "verdict": report.get("verdict"),
    }
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False)


def render_trace_report(report: Mapping[str, Any], fmt: str) -> Tuple[str, str]:
    """Render a trace report in a format.

    Args:
        report: The trace report.
        fmt: One of :data:`app.contract_check_report.REPORT_FORMATS`.

    Returns:
        ``(text, media type)``.
    """
    if fmt == GATE_FORMAT_JUNIT:
        return render_trace_junit(report), media_type_for_format(fmt)
    if fmt == GATE_FORMAT_MARKDOWN:
        return render_trace_markdown(report), media_type_for_format(fmt)
    if fmt == GATE_FORMAT_SARIF:
        return render_trace_sarif(report), media_type_for_format(fmt)
    return json.dumps(report, ensure_ascii=False), "application/json"
