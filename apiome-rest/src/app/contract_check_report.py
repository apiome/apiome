"""Render a Contracts check report as JSON, JUnit, Markdown or SARIF — SCT-2.5 (#7382). Pure.

The report of :func:`app.contract_check_service.check_exchanges` leaves the platform in the shapes
of the ECA-1.3 evidence exports, chosen by the request's ``Accept`` header:

* **JSON** (``application/json``, the default) — the report itself.
* **JUnit XML** (``application/junit+xml``) — one ``<testcase>`` per exchange, grouped by operation
  (``classname``); ``failed`` is a ``<failure>`` listing its errors, ``unchecked`` a
  ``<skipped>`` with the reason. Text goes through the ECA exporter's XML sanitizer
  (:func:`app.verification_evidence_export.xml_text`).
* **Markdown** (``text/markdown``) — a summary for a pull-request comment: the verdict, counts,
  coverage, then every exchange that did not pass with its findings.
* **SARIF 2.1.0** (``application/sarif+json``) — one result per finding that counts (ignored ones
  are left out), plus one per negative case the spec accepted, rendered by
  :func:`app.gate_report_emit.to_sarif` as the ECA SARIF export is; each rule carries its summary.

Every rendering is derived from the report alone and never recomputes a verdict, so the four
shapes always agree.

A contract run's report can hold **trace cases** (SCT-4.3): an entry with ``kind: "trace"``, its
``steps`` and its findings flattened into ``findings``. It is one test case (named after the case,
grouped under its workflow), its Markdown section adds the step table, and its SARIF results point
the ``workflow.*`` findings into the Arazzo document (:mod:`app.contract_trace_report`).

An entry with ``kind: "schema"`` (SCT-9.3) is a payload checked against a schema: ``target`` names the
schema where an exchange names its operation. A report made only of those has no ``coverage``.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from xml.etree import ElementTree

from .contract_check_findings import RULES, VERDICT_FAILED, VERDICT_UNCHECKED
from .contract_check_service import operation_label
from .contract_trace_report import sarif_results, step_table
from .gate_report_emit import (
    GATE_FORMAT_JSON,
    GATE_FORMAT_JUNIT,
    GATE_FORMAT_MARKDOWN,
    GATE_FORMAT_SARIF,
    media_type_for_format,
    normalize_gate_format,
    to_sarif,
)
from .verification_evidence_export import xml_text

__all__ = [
    "REPORT_FORMATS",
    "SARIF_FINGERPRINT",
    "SARIF_NEGATIVE_CASE_RULE",
    "SARIF_RULE_PREFIX",
    "negotiate_format",
    "render_junit",
    "render_markdown",
    "render_report",
    "render_sarif",
]

#: The formats a report renders as.
REPORT_FORMATS = (GATE_FORMAT_JSON, GATE_FORMAT_JUNIT, GATE_FORMAT_MARKDOWN, GATE_FORMAT_SARIF)

#: The SARIF rule id prefix of contract check findings.
SARIF_RULE_PREFIX = "apiome-contract-check/"
#: The SARIF rule of a negative case (``expect: invalid``) the spec accepted.
SARIF_NEGATIVE_CASE_RULE = "expect.invalid.accepted"
#: The ``partialFingerprints`` key a SARIF result is de-duplicated on.
SARIF_FINGERPRINT = "apiomeContractCheck/v1"

_TOOL_NAME = "apiome-contract-check"


def negotiate_format(accept: Optional[str]) -> str:
    """The report format an ``Accept`` header asks for.

    Args:
        accept: The header (``text/markdown``, ``application/junit+xml, */*;q=0.1``), or ``None``.

    Returns:
        The first listed media type that names JUnit, Markdown or SARIF; otherwise JSON.
    """
    for part in (accept or "").split(","):
        media = part.split(";", 1)[0].strip()
        if not media:
            continue
        fmt = normalize_gate_format(media)
        if fmt in (GATE_FORMAT_JUNIT, GATE_FORMAT_MARKDOWN, GATE_FORMAT_SARIF):
            return fmt
    return GATE_FORMAT_JSON


def _exchange_label(entry: Mapping[str, Any]) -> str:
    """A short name for one exchange: its name, else ``#<n> METHOD target``.

    Args:
        entry: The report entry.

    Returns:
        The label (1-based number).
    """
    if entry.get("name"):
        return f"#{entry['index'] + 1} {entry['name']}"
    if _is_schema(entry):
        return f"#{entry['index'] + 1} payload"
    request = entry.get("request") or {}
    target = f" {request.get('method')} {request.get('target')}" if request else ""
    return f"#{entry['index'] + 1}{target}"


def _is_trace(entry: Mapping[str, Any]) -> bool:
    """Whether a report entry is a trace case of a contract run."""
    return entry.get("kind") == "trace"


def _is_schema(entry: Mapping[str, Any]) -> bool:
    """Whether a report entry is a payload checked against a schema."""
    return entry.get("kind") == "schema"


def _entry_operation(entry: Mapping[str, Any]) -> str:
    """What an entry was checked against.

    Args:
        entry: The report entry.

    Returns:
        ``METHOD /path``; ``workflow <id>`` for a trace case; ``schema <name or pointer>`` for a payload.
    """
    if _is_schema(entry):
        target = entry.get("target") or {}
        return f"schema {target.get('name') or target.get('pointer') or 'unknown'}"
    if _is_trace(entry):
        return f"workflow {(entry.get('workflow') or {}).get('id')}"
    return operation_label((entry.get("resolution") or {}).get("operation"))


def _unchecked_reason(entry: Mapping[str, Any]) -> Optional[str]:
    """Why an entry is unchecked: its own reason, else its resolution's (or its first unchecked step's)."""
    if entry.get("reason"):
        return str(entry["reason"])
    if _is_trace(entry):
        for step in entry.get("steps") or []:
            for item in step.get("unchecked") or []:
                return str(item.get("reason"))
        return None
    return (entry.get("resolution") or {}).get("reason")


def _counting(entry: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """The findings of an entry that count: not ignored, error severity."""
    return [f for f in entry.get("findings", []) if "ignored" not in f and f.get("severity") == "error"]


def _failure_text(entry: Mapping[str, Any]) -> Tuple[str, str, str]:
    """``(message, type, detail)`` of a failed exchange's JUnit ``<failure>``.

    Args:
        entry: A failed report entry.

    Returns:
        The message (the reason or the first error), the type (the first error code, or
        :data:`SARIF_NEGATIVE_CASE_RULE`) and one line per error.
    """
    errors = _counting(entry)
    if not errors:
        return entry.get("reason") or "failed", SARIF_NEGATIVE_CASE_RULE, entry.get("reason") or ""
    lines = [f"{f['code']} at {f['exchangePointer']}: {f['message']}" for f in errors]
    return errors[0]["message"], errors[0]["code"], "\n".join(lines)


def render_junit(report: Mapping[str, Any]) -> str:
    """Render a report as JUnit XML.

    Args:
        report: The check report.

    Returns:
        The XML text with an ``<?xml?>`` declaration.
    """
    counts = report["summary"]["byVerdict"]
    total = str(report["summary"]["exchanges"])
    attributes = {
        "tests": total,
        "failures": str(counts.get(VERDICT_FAILED, 0)),
        "errors": "0",
        "skipped": str(counts.get(VERDICT_UNCHECKED, 0)),
    }
    root = ElementTree.Element("testsuites", {"name": _TOOL_NAME, **attributes})
    suite = ElementTree.SubElement(root, "testsuite", {"name": xml_text(report["spec"]["ref"]), **attributes})
    properties = ElementTree.SubElement(suite, "properties")
    spec = report["spec"]
    for name, value in (
        ("spec", spec.get("ref")),
        ("revisionId", spec.get("revisionId")),
        ("versionLabel", spec.get("versionLabel")),
        ("profile", report.get("profile")),
        ("mode", report.get("mode")),
        ("verdict", report.get("verdict")),
    ):
        if value is not None:
            ElementTree.SubElement(properties, "property", {"name": name, "value": xml_text(str(value))})
    for entry in report["exchanges"]:
        case = ElementTree.SubElement(
            suite,
            "testcase",
            {
                "classname": xml_text(_entry_operation(entry)),
                "name": xml_text(_exchange_label(entry)),
            },
        )
        if entry["verdict"] == VERDICT_UNCHECKED:
            reason = _unchecked_reason(entry) or "nothing could be checked"
            ElementTree.SubElement(case, "skipped", {"message": xml_text(reason)})
        elif entry["verdict"] == VERDICT_FAILED:
            message, kind, detail = _failure_text(entry)
            failure = ElementTree.SubElement(case, "failure", {"message": xml_text(message), "type": xml_text(kind)})
            failure.text = xml_text(detail)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="unicode")


def _cell(value: Any) -> str:
    """Text safe inside a Markdown table cell (pipes escaped, line breaks flattened)."""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _findings_table(findings: Iterable[Mapping[str, Any]]) -> List[str]:
    """The Markdown table of an exchange's findings.

    Args:
        findings: The entry's findings.

    Returns:
        The table lines (empty when there are none).
    """
    rows = list(findings)
    if not rows:
        return []
    lines = ["| Severity | Code | Where | Message |", "| --- | --- | --- | --- |"]
    for finding in rows:
        severity = finding["severity"] + (" (ignored)" if "ignored" in finding else "")
        where = _cell(finding["exchangePointer"])
        lines.append(f"| {severity} | `{finding['code']}` | `{where}` | {_cell(finding['message'])} |")
    return lines


def render_markdown(report: Mapping[str, Any]) -> str:
    """Render a report as Markdown, for a pull-request comment.

    Args:
        report: The check report.

    Returns:
        The Markdown text, ending in a newline.
    """
    spec = report["spec"]
    summary = report["summary"]
    coverage = report.get("coverage")
    payloads = bool(report["exchanges"]) and all(_is_schema(entry) for entry in report["exchanges"])
    noun = "Payloads" if payloads else "Exchanges"
    version = f" (version {spec['versionLabel']})" if spec.get("versionLabel") else ""
    lines = [
        f"## Contract check: {report['verdict']}",
        "",
        f"**Spec:** `{spec['ref']}`{version} · **Profile:** {report['profile']} · **Reading:** {report['mode']}",
        "",
        f"| Verdict | {noun} |",
        "| --- | --- |",
    ]
    for verdict, count in summary["byVerdict"].items():
        lines.append(f"| {verdict} | {count} |")
    if coverage is not None:
        percent = f"{coverage['ratio'] * 100:.0f}%"
        lines += ["", f"**Coverage:** {coverage['touched']} of {coverage['total']} operations ({percent})."]
    if report.get("expiredIgnores"):
        lines += ["", "**Expired ignore rules** (no longer ignoring):"]
        for rule in report["expiredIgnores"]:
            lines.append(f"- rule {rule['rule']}, expired {rule.get('expires')}: {_cell(rule['reason'])}")
    for verdict, heading in ((VERDICT_FAILED, "Failed"), (VERDICT_UNCHECKED, "Unchecked")):
        entries = [entry for entry in report["exchanges"] if entry["verdict"] == verdict]
        if not entries:
            continue
        lines += ["", f"### {heading}"]
        for entry in entries:
            operation = _entry_operation(entry)
            lines += ["", f"#### {_cell(_exchange_label(entry))} → {operation}"]
            reason = entry.get("reason")
            if reason is None and verdict == VERDICT_UNCHECKED:
                reason = _unchecked_reason(entry)
            if reason:
                lines += ["", _cell(reason)]
            if _is_trace(entry) and entry.get("steps"):
                lines += [""] + step_table(entry["steps"])
            table = _findings_table(entry.get("findings", []))
            if table:
                lines += [""] + table
    return "\n".join(lines) + "\n"


def render_sarif(report: Mapping[str, Any]) -> str:
    """Render a report as SARIF 2.1.0.

    Args:
        report: The check report.

    Returns:
        The SARIF JSON text, keys sorted.
    """
    spec_ref = report["spec"]["ref"]
    findings: List[Dict[str, Any]] = []
    for entry in report["exchanges"]:
        label = _exchange_label(entry)
        identity = entry.get("name") or str(entry["index"])
        if _is_trace(entry):
            for result in sarif_results({**entry, "spec": report["spec"]}, label=f"{label}: "):
                result["properties"]["exchangeIndex"] = entry["index"]
                findings.append(result)
            continue
        operation = _entry_operation(entry)
        for finding in entry.get("findings", []):
            if "ignored" in finding:
                continue
            findings.append(
                {
                    "rule_id": finding["code"],
                    "severity": finding["severity"],
                    "message": f"{label} ({operation}): {finding['message']}",
                    "location": {"path": f"{spec_ref}#{finding['specPointer']}"},
                    "partial_fingerprints": {
                        SARIF_FINGERPRINT: f"{identity}|{finding['code']}|{finding['exchangePointer']}"
                    },
                    "properties": {
                        "exchangeIndex": entry["index"],
                        "exchangePointer": finding["exchangePointer"],
                        "specPointer": finding["specPointer"],
                        "operation": operation,
                    },
                }
            )
        if entry.get("expect") == "invalid" and entry["verdict"] == VERDICT_FAILED:
            findings.append(
                {
                    "rule_id": SARIF_NEGATIVE_CASE_RULE,
                    "severity": "error",
                    "message": f"{label} ({operation}): {entry.get('reason')}",
                    "location": {"path": spec_ref},
                    "partial_fingerprints": {SARIF_FINGERPRINT: f"{identity}|{SARIF_NEGATIVE_CASE_RULE}"},
                    "properties": {"exchangeIndex": entry["index"], "operation": operation},
                }
            )
    document = to_sarif(findings, tool_name=_TOOL_NAME, tool_version="1", rule_prefix=SARIF_RULE_PREFIX)
    run = document["runs"][0]
    for rule in run["tool"]["driver"]["rules"]:
        code = rule["id"].removeprefix(SARIF_RULE_PREFIX)
        if code in RULES:
            rule["fullDescription"] = {"text": RULES[code].summary}
        elif code == SARIF_NEGATIVE_CASE_RULE:
            rule["fullDescription"] = {"text": "A negative case (expect: invalid) that the spec accepts."}
    run["properties"] = {
        "spec": spec_ref,
        "revisionId": report["spec"].get("revisionId"),
        "profile": report["profile"],
        "mode": report["mode"],
        "verdict": report["verdict"],
    }
    return json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False)


def render_report(report: Mapping[str, Any], fmt: str) -> Tuple[str, str]:
    """Render a report in a format.

    Args:
        report: The check report.
        fmt: One of :data:`REPORT_FORMATS`.

    Returns:
        ``(text, media type)``.
    """
    if fmt == GATE_FORMAT_JUNIT:
        return render_junit(report), media_type_for_format(fmt)
    if fmt == GATE_FORMAT_MARKDOWN:
        return render_markdown(report), media_type_for_format(fmt)
    if fmt == GATE_FORMAT_SARIF:
        return render_sarif(report), media_type_for_format(fmt)
    return json.dumps(report, ensure_ascii=False), "application/json"
