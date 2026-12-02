"""``apiome contract trace`` — the trace input, the request body and the step table (SCT-5.4, #7399).

The command checks a recorded run of an Arazzo workflow (a trace document or a HAR capture) against
the stored workflow through ``POST /v1/tenants/{tenant}/contracts/check-trace`` (SCT-4.3). Like
``contract check`` the CLI **validates nothing**: this module only

* decides how the input is read (:func:`resolve_source`) and builds the request body
  (:func:`build_trace_request`) — a trace document is sent as ``trace``, a HAR as raw ``input``
  with the workflow id, its inputs and its entry filters;
* prints the report the server returned as a step table (:func:`render_trace_text`) and picks the
  exit code (:func:`exit_code_for_trace_report`, the rule of ``contract check``).

``apiome contract trace`` only **checks** what was recorded. ``apiome arazzo run`` *executes* a
workflow; its ``--save-trace FILE`` writes the trace this command checks.

Credentials: a trace or HAR is sent as it is read and the server masks credential targets in the
report; nothing read from the input is printed here beyond the report.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from apiome_cli.contract_check import (
    CheckInputError,
    exit_code_for_report,
    format_finding,
    parse_har_filters,
)

__all__ = [
    "TRACE_SOURCES",
    "build_trace_request",
    "read_inputs_file",
    "exit_code_for_trace_report",
    "render_trace_text",
    "resolve_source",
    "trace_reference",
]

#: ``--from`` values: a trace document, or a HAR capture.
TRACE_SOURCES = ("trace", "har")

#: The ``format`` a trace document carries.
TRACE_FORMAT = "apiome.contract.trace/v1"

_EM_DASH = "—"


def trace_reference(*, project: Optional[str], catalog: Optional[str], version: str) -> str:
    """Build the ``workflow`` reference from ``--project`` / ``--catalog`` and ``--version``.

    Args:
        project: A project slug or id, or ``None``.
        catalog: A Catalog item slug or id, or ``None``.
        version: A version label, a revision id, ``latest`` or ``latest-published``.

    Returns:
        ``project/{slug}/{version}`` or ``catalog/{item}/{version}``.

    Raises:
        CheckInputError: Neither or both of ``project`` and ``catalog``, or an empty version.
    """
    if bool(project) == bool(catalog):
        raise CheckInputError("Give exactly one of --project and --catalog.")
    version = (version or "").strip()
    if not version:
        raise CheckInputError("--version must not be empty.")
    if project:
        return f"project/{project.strip()}/{version}"
    return f"catalog/{str(catalog).strip()}/{version}"


def resolve_source(label: str, data: bytes, source: Optional[str]) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Decide whether the input is a trace document or a HAR and, for a trace, parse it.

    Detection (without ``--from``): JSON whose top level has a ``log`` member is a HAR, any other
    JSON is a trace document. Only the shape is looked at; the server reads and checks the content.

    Args:
        label: The input's path or ``stdin``, for messages.
        data: The input's bytes.
        source: ``--from`` (``trace`` or ``har``), or ``None`` to detect.

    Returns:
        ``("trace", document)`` or ``("har", None)``.

    Raises:
        CheckInputError: An unknown ``--from``, input that is not JSON, or a document that is not
            of the kind ``--from`` names.
    """
    if source is not None and source not in TRACE_SOURCES:
        raise CheckInputError(f"--from must be one of {', '.join(TRACE_SOURCES)}.")
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CheckInputError(f"{label}: not JSON (a trace document or a HAR capture is expected).") from exc
    if not isinstance(parsed, dict):
        raise CheckInputError(f"{label}: a JSON object is expected (a trace document or a HAR capture).")
    detected = "har" if "log" in parsed else "trace"
    chosen = source or detected
    if chosen != detected:
        raise CheckInputError(f"{label}: --from {chosen} was given, but the file reads as a {detected}.")
    if chosen == "har":
        return "har", None
    if parsed.get("format") not in (None, TRACE_FORMAT):
        raise CheckInputError(f"{label}: format must be {TRACE_FORMAT}.")
    return "trace", parsed


def read_inputs_file(label: str, data: bytes) -> Dict[str, Any]:
    """Read ``--inputs FILE``: the workflow inputs of a HAR, a JSON object.

    Args:
        label: The file's path, for messages.
        data: Its bytes.

    Returns:
        The inputs.

    Raises:
        CheckInputError: Not a JSON object.
    """
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CheckInputError(f"{label}: not JSON.") from exc
    if not isinstance(parsed, dict):
        raise CheckInputError(f"{label}: a JSON object of workflow inputs is expected.")
    return parsed


def build_trace_request(
    *,
    workflow: Optional[str],
    workflow_id: Optional[str],
    kind: str,
    trace: Optional[Dict[str, Any]],
    raw: bytes,
    inputs: Optional[Dict[str, Any]],
    har_filter: Optional[Sequence[str]],
    spec: Optional[str],
    profile: str,
    mode: str,
    ignore: Optional[List[Dict[str, str]]],
    base_path: Optional[str],
    workflow_document: Optional[Mapping[str, Any]] = None,
    spec_document: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """The body of ``POST …/contracts/check-trace``.

    Args:
        workflow: The reference from :func:`trace_reference`, or ``None`` with ``workflow_document``.
        workflow_id: ``--workflow``, or ``None`` (a trace document names its own).
        kind: ``trace`` or ``har`` (from :func:`resolve_source`).
        trace: The parsed trace document, for ``kind == "trace"``.
        raw: The input's bytes, sent as ``input`` for a HAR.
        inputs: ``--inputs`` (a HAR only).
        har_filter: ``--har-filter`` values (a HAR only).
        spec: ``--spec``: the OpenAPI version to check the steps against, or ``None``.
        profile: A strictness profile.
        mode: ``provider`` or ``consumer``.
        ignore: Rules from :func:`apiome_cli.contract_check.parse_ignore_rules`.
        base_path: ``--base-path``.
        workflow_document: ``--arazzo FILE`` read by
            :func:`apiome_cli.contract_local_spec.read_local_document` (SCT-5.7), sent instead of
            ``workflow``.
        spec_document: ``--spec FILE`` read the same way, sent instead of ``spec``.

    Returns:
        The JSON body; optional fields are left out when not given.

    Raises:
        CheckInputError: A HAR without ``--workflow``, or ``--inputs`` / ``--har-filter`` with a
            trace document, or a malformed ``--har-filter``.
    """
    body: Dict[str, Any] = (
        {"workflow_document": dict(workflow_document)} if workflow_document is not None else {"workflow": workflow}
    )
    body.update({"profile": profile, "mode": mode})
    if kind == "har":
        if not workflow_id:
            raise CheckInputError("A HAR capture needs --workflow ID (the workflowId its calls ran).")
        body["input"] = raw.decode("utf-8")
        if inputs:
            body["inputs"] = inputs
        filters = parse_har_filters(har_filter)
        if filters is not None:
            for key, values in (
                ("har_urls", filters.urls),
                ("har_methods", filters.methods),
                ("har_statuses", filters.statuses),
            ):
                if values:
                    body[key] = list(values)
    else:
        if inputs is not None or har_filter:
            raise CheckInputError("--inputs and --har-filter apply to HAR captures; a trace document holds its own inputs.")
        body["trace"] = trace
    if workflow_id:
        body["workflow_id"] = workflow_id
    if spec_document is not None:
        body["spec_document"] = dict(spec_document)
    elif spec:
        body["spec"] = spec
    if ignore:
        body["ignore"] = list(ignore)
    if base_path:
        body["base_path"] = base_path
    return body


def exit_code_for_trace_report(report: Mapping[str, Any], *, fail_on_unchecked: bool) -> int:
    """Pick the exit code for a trace report, with the rule of ``apiome contract check``.

    Args:
        report: The route's JSON report (``apiome.contract.trace-report/v1``).
        fail_on_unchecked: ``--fail-on-unchecked``.

    Returns:
        9 when a step failed (or the report's verdict is ``failed``, which includes the order
        section), 8 when something was unchecked and ``fail_on_unchecked``, else 0.
    """
    return exit_code_for_report(report, fail_on_unchecked=fail_on_unchecked)


def _operation(step: Mapping[str, Any]) -> str:
    """``POST /carts``, or the resolution outcome when the call matched no operation."""
    resolution = step.get("resolution") or {}
    operation = resolution.get("operation") or {}
    if operation.get("method") and operation.get("path"):
        return f"{operation['method']} {operation['path']}"
    outcome = resolution.get("outcome")
    return f"unresolved ({outcome})" if outcome else "unresolved"


def _criteria(step: Mapping[str, Any]) -> str:
    """The criteria verdict with how many of the step's criteria held: ``passed 2/2``."""
    verdict = (step.get("checks") or {}).get("criteria")
    if not verdict:
        return _EM_DASH
    items = step.get("criteria") or []
    if not items:
        return str(verdict)
    held = sum(1 for item in items if item.get("outcome") == "passed")
    return f"{verdict} {held}/{len(items)}"


def _finding_text(finding: Mapping[str, Any]) -> str:
    """A finding's message (workflow findings explain themselves) and where it is; the
    expected / actual form of ``contract check`` when it has no message."""
    message = finding.get("message")
    if not message:
        return format_finding(finding)
    pointer = finding.get("exchangePointer")
    return f"{message} at {pointer}" if pointer else str(message)


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> List[str]:
    """Left-aligned columns separated by two spaces, indented by two."""
    widths = [max(len(str(cell)) for cell in column) for column in zip(headers, *rows)]
    lines = ["  " + "  ".join(str(h).ljust(w) for h, w in zip(headers, widths)).rstrip()]
    for row in rows:
        lines.append("  " + "  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip())
    return lines


def render_trace_text(report: Mapping[str, Any]) -> str:
    """The human-readable trace report: a heading, the step table, findings and a summary.

    The table has one row per checked call: call number, step (with the attempt of a retry),
    operation, criteria passed, data-flow verdict and the step's verdict.

    Args:
        report: The route's JSON report.

    Returns:
        The text, newline-terminated.
    """
    workflow = report.get("workflow") or {}
    spec = report.get("spec") or {}
    heading = f"Trace check of workflow {workflow.get('id') or '?'} ({workflow.get('ref') or '?'})"
    lines = [f"{heading}: {report.get('verdict') or '?'}"]
    if spec.get("ref"):
        version = f" (version {spec['versionLabel']})" if spec.get("versionLabel") else ""
        lines.append(f"Steps checked against {spec['ref']}{version}")
    lines.append(f"Profile {report.get('profile') or '?'} · {report.get('mode') or '?'} reading")
    lines.append("")
    steps = report.get("steps") or []
    rows: List[List[str]] = []
    for step in steps:
        name = str(step.get("stepId") or "?")
        if int(step.get("attempt") or 1) > 1:
            name += f" (attempt {step['attempt']})"
        verdict = "superseded" if step.get("superseded") else str(step.get("verdict") or "?")
        rows.append(
            [
                f"#{int(step.get('exchange') or 0) + 1}",
                name,
                _operation(step),
                _criteria(step),
                str((step.get("checks") or {}).get("dataflow") or _EM_DASH),
                verdict,
            ]
        )
    if rows:
        lines.extend(_table(["Call", "Step", "Operation", "Criteria", "Data flow", "Verdict"], rows))
        lines.append("")
    order = report.get("order") or {}
    problems: List[Tuple[str, str, str]] = []
    for step in steps:
        if step.get("superseded"):
            continue
        for finding in step.get("findings") or []:
            problems.append((str(step.get("stepId") or "?"), str(finding.get("code") or ""), _finding_text(finding)))
    for finding in order.get("findings") or []:
        problems.append(("order", str(finding.get("code") or ""), _finding_text(finding)))
    if problems:
        lines.append("Findings:")
        width_where = max(len(row[0]) for row in problems)
        width_code = max(len(row[1]) for row in problems)
        for where, code, text in problems:
            lines.append(f"  {where.ljust(width_where)}  {code.ljust(width_code)}  {text}")
        lines.append("")
    for step in steps:
        for item in step.get("unchecked") or []:
            lines.append(f"  unchecked  {step.get('stepId')}  {item.get('part')}: {item.get('reason')}")
    summary = report.get("summary") or {}
    by_verdict = summary.get("byVerdict") or {}
    parts = [f"{by_verdict.get(v, 0)} {v}" for v in ("passed", "failed", "unchecked")]
    if summary.get("superseded"):
        parts.append(f"{summary['superseded']} superseded by a retry")
    lines.append(f"Summary: {summary.get('exchanges', len(steps))} calls · " + " · ".join(parts))
    for rule in report.get("expiredIgnores") or []:
        lines.append(
            f"Expired ignore rule {rule.get('rule')} ({rule.get('code') or 'any code'}, "
            f"expired {rule.get('expires')}): {rule.get('reason')}"
        )
    return "\n".join(lines) + "\n"
