"""``apiome contract test`` — the suite model, case selection, renderings and exit code (SCT-5.2, #7397).

``apiome contract test`` runs many contracts at once and reports them as one suite: a directory of
``apiome.contract/v1`` files checked locally (nothing stored), or saved contracts run on the server
(stored runs). This module is **pure** — no HTTP, no files — so every rule is unit-tested:

* **What to check**: :func:`policy_version` turns a file's ``versionPolicy`` into the version a
  check names (as the server's ``policy_reference`` does), :func:`select_cases` applies
  ``--tag`` / ``--case`` and leaves disabled cases out, :func:`exchange_batch`,
  :func:`payload_batch` and :func:`trace_body` build the check requests.
* **What came back**: every answer — a check report entry, a trace report, a stored run's report
  entry — becomes a :class:`CaseResult`; a contract's cases form a :class:`ContractResult`; all of
  them a :class:`SuiteResult`.
* **How it is shown**: :func:`render_text` (the terminal), :func:`render_markdown` (a pull-request
  comment), :func:`render_junit` (CI test reports; test names depend only on the contract and the
  case, never on time or order of execution, so they are stable across runs) and
  :func:`suite_json` (``apiome.contract.test-report/v1``).
* **How it ends**: :func:`exit_code_for_suite` — the SCT-5.1 codes.

**Credentials.** Findings are printed as the server wrote them (it masks credential values,
SCT-3.7); nothing is read from a case to be printed except its name.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree

from apiome_cli.contract_check import format_finding
from apiome_cli.exit_codes import (
    EXIT_CONTRACT_FAILED,
    EXIT_CONTRACT_UNCHECKED,
    EXIT_ERROR,
    EXIT_SUCCESS,
    EXIT_USAGE,
)

__all__ = [
    "REPORT_FORMAT",
    "CaseResult",
    "ContractResult",
    "SelectedCase",
    "SuiteResult",
    "case_from_entry",
    "case_from_trace_report",
    "detect_build_url",
    "exchange_batch",
    "exit_code_for_suite",
    "payload_batch",
    "policy_version",
    "record_message",
    "render_junit",
    "render_markdown",
    "render_text",
    "select_cases",
    "suite_json",
    "trace_body",
]

#: The ``format`` of the ``--json`` document.
REPORT_FORMAT = "apiome.contract.test-report/v1"

#: Case verdicts that were checked, in the order summaries list them.
VERDICTS = ("passed", "failed", "unchecked")

#: The verdict of a case that is in the contract but disabled (counted, not checked).
DISABLED = "disabled"

#: Contract verdicts beyond the case verdicts: ``error`` (it could not run) and ``skipped``
#: (no case was selected).
ERROR = "error"
SKIPPED = "skipped"

#: Keys of a resolved contract-file case the check request does not take.
_CASE_ONLY_KEYS = ("tags", "enabled")

#: The longest ``message`` a run keeps (``ContractRunBody.message``).
MAX_MESSAGE_CHARS = 1000


# --------------------------------------------------------------------------------------- results


@dataclass
class CaseResult:
    """One checked (or disabled) case.

    Attributes:
        position: The case's place in its contract, from 0 (stable: it names the JUnit test).
        name: The case's name.
        kind: ``exchange``, ``trace`` or ``schema``.
        verdict: ``passed``, ``failed``, ``unchecked`` or ``disabled``.
        findings: The findings as the server reported them.
        unchecked: The parts that could not be checked, as reported.
        reason: Why the verdict is what it is, when the server says.
        operation: ``GET /pets/{petId}``, when the case resolved to one.
        schema: The name or pointer of the schema a schema case was checked against.
    """

    position: int
    name: str
    kind: str = "exchange"
    verdict: str = "passed"
    findings: list[dict[str, Any]] = field(default_factory=list)
    unchecked: list[dict[str, Any]] = field(default_factory=list)
    reason: str | None = None
    operation: str | None = None
    schema: str | None = None

    @property
    def test_name(self) -> str:
        """The JUnit test name: ``#3 Get one pet`` (position from 1, then the name)."""
        return f"#{self.position + 1} {self.name}"


@dataclass
class ContractResult:
    """One contract of the suite: a file checked locally, or a saved contract's run.

    Attributes:
        label: The file's path (local) or the contract's handle (stored run).
        name: The contract's name.
        source: ``file`` or ``saved``.
        spec: The version reference checked (``project/petstore/latest-published``).
        version_label: The version label the server resolved, when known.
        cases: The checked and disabled cases, by position.
        error: Why the contract could not be checked, or ``None``.
        error_exit: The exit code ``error`` stands for (1 could not run, 2 refused).
        run: The stored run (``number``, ``state``, ``verdict``…) for a saved contract; ``live``
            (the target and the opt-in) when it was a live run.
        recorded: What ``--record`` did for a file (``slug``, ``run``, ``state``, ``warning``…).
    """

    label: str
    name: str
    source: str = "file"
    spec: str = ""
    version_label: str | None = None
    cases: list[CaseResult] = field(default_factory=list)
    error: str | None = None
    error_exit: int = EXIT_ERROR
    run: dict[str, Any] | None = None
    recorded: dict[str, Any] | None = None

    @property
    def counts(self) -> dict[str, int]:
        """Cases by verdict (``passed``, ``failed``, ``unchecked``, ``disabled``)."""
        counts = {verdict: 0 for verdict in (*VERDICTS, DISABLED)}
        for case in self.cases:
            counts[case.verdict] = counts.get(case.verdict, 0) + 1
        return counts

    @property
    def verdict(self) -> str:
        """``error``, ``failed``, ``unchecked``, ``passed`` — or ``skipped`` with no checked case."""
        if self.error:
            return ERROR
        counts = self.counts
        for verdict in ("failed", "unchecked"):
            if counts[verdict]:
                return verdict
        return "passed" if counts["passed"] else SKIPPED


@dataclass
class SuiteResult:
    """Every contract of one ``apiome contract test``.

    Attributes:
        contracts: The contracts, in the order they ran (sorted by path or handle).
    """

    contracts: list[ContractResult] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        """Cases by verdict across the suite."""
        total = {verdict: 0 for verdict in (*VERDICTS, DISABLED)}
        for contract in self.contracts:
            for verdict, count in contract.counts.items():
                total[verdict] = total.get(verdict, 0) + count
        return total

    @property
    def verdict(self) -> str:
        """``failed``, ``error``, ``unchecked``, else ``passed`` (``skipped`` when nothing ran)."""
        verdicts = {contract.verdict for contract in self.contracts}
        for verdict in ("failed", ERROR, "unchecked", "passed"):
            if verdict in verdicts:
                return verdict
        return SKIPPED


# ------------------------------------------------------------------------------------- selection


def policy_version(version_policy: str, override: str | None = None) -> str:
    """The version a check names for a contract's ``versionPolicy``.

    Mirrors ``app.contract_service.policy_reference``: ``pinned:<v>`` checks ``<v>``,
    ``every-version`` the newest version (``latest``), anything else ``latest-published``.

    Args:
        version_policy: The file's ``versionPolicy``.
        override: ``--version``, which wins when given.

    Returns:
        A version label, ``latest`` or ``latest-published``.
    """
    if override and override.strip():
        return override.strip()
    policy = (version_policy or "").strip()
    if policy.startswith("pinned:"):
        return policy[len("pinned:"):].strip()
    if policy == "every-version":
        return "latest"
    return "latest-published"


@dataclass(frozen=True)
class SelectedCase:
    """A case chosen to run.

    Attributes:
        position: Its place in the contract, from 0.
        name: Its name (``case 3`` when it has none).
        case: The resolved case (an exchange with ``tags`` / ``enabled``, a trace case or a schema
            case).
    """

    position: int
    name: str
    case: Mapping[str, Any]

    @property
    def kind(self) -> str:
        """``trace`` for a trace case, ``schema`` for a schema case, else ``exchange``."""
        kind = self.case.get("kind")
        return str(kind) if kind in ("trace", "schema") else "exchange"


def case_name(case: Mapping[str, Any], position: int) -> str:
    """A case's name, or ``case <n>`` (from 1) when it has none."""
    name = case.get("name")
    return name.strip() if isinstance(name, str) and name.strip() else f"case {position + 1}"


def select_cases(
    cases: Sequence[Mapping[str, Any]],
    *,
    tags: Sequence[str] = (),
    names: Sequence[str] = (),
) -> tuple[list[SelectedCase], list[SelectedCase]]:
    """Choose the cases to check.

    A case is chosen when it carries any of ``tags`` (or no ``--tag`` was given) and its name is
    one of ``names`` (or no ``--case`` was given). A chosen case that is disabled
    (``enabled: false``) is not checked but listed, so the report counts it.

    Args:
        cases: The contract's resolved cases, in order (each may carry ``tags`` / ``enabled``).
        tags: ``--tag`` values.
        names: ``--case`` values (case names, compared exactly).

    Returns:
        ``(to_check, disabled)``, both in contract order.
    """
    wanted_tags = set(tags)
    wanted_names = set(names)
    to_check: list[SelectedCase] = []
    disabled: list[SelectedCase] = []
    for position, case in enumerate(cases):
        name = case_name(case, position)
        if wanted_tags and not wanted_tags.intersection(case.get("tags") or ()):
            continue
        if wanted_names and name not in wanted_names:
            continue
        selected = SelectedCase(position=position, name=name, case=case)
        (to_check if case.get("enabled", True) is not False else disabled).append(selected)
    return to_check, disabled


def exchange_batch(selected: Sequence[SelectedCase]) -> list[dict[str, Any]]:
    """The exchange cases as the check route's ``exchanges`` (without ``tags`` / ``enabled``).

    Args:
        selected: Exchange cases only, in the order the report's entries will come back.

    Returns:
        The exchanges, each named (``case <n>`` when it had no name) so the report names it too.
    """
    batch: list[dict[str, Any]] = []
    for item in selected:
        exchange = {key: value for key, value in item.case.items() if key not in _CASE_ONLY_KEYS}
        exchange["name"] = item.name
        batch.append(exchange)
    return batch


def payload_batch(selected: Sequence[SelectedCase]) -> list[dict[str, Any]]:
    """The schema cases as the check route's ``payloads`` (SCT-9.7).

    Args:
        selected: Schema cases only, in the order the report's entries will come back.

    Returns:
        One ``apiome.contract.payload/v1`` document per case.
    """
    return [
        {"name": item.name, **{key: item.case[key] for key in ("schema", "body", "expect")}} for item in selected
    ]


def trace_body(
    case: Mapping[str, Any],
    *,
    spec: str,
    profile: str,
    mode: str,
    ignore: Sequence[Mapping[str, Any]] | None,
    spec_document: Mapping[str, Any] | None = None,
    workflow_document: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The body of ``POST …/contracts/check-trace`` for one trace case.

    The workflow is read where the trace says it is stored (``trace.workflow.revision``) or, as a
    saved run does, from the version checked.

    Args:
        case: The trace case (``kind: trace``, ``trace``).
        spec: The version reference checked.
        profile: The contract's profile.
        mode: The contract's mode.
        ignore: The contract's ignore rules.
        spec_document: ``--spec FILE`` (SCT-5.7): the steps are checked against this file instead of
            ``spec``.
        workflow_document: ``--arazzo FILE`` (SCT-5.7): the workflow is read from this file instead of
            a stored version.

    Returns:
        The JSON body.
    """
    trace = dict(case.get("trace") or {})
    workflow = trace.get("workflow") if isinstance(trace.get("workflow"), Mapping) else {}
    body: dict[str, Any] = (
        {"workflow_document": dict(workflow_document)}
        if workflow_document is not None
        else {"workflow": str(workflow.get("revision") or spec)}
    )
    body["trace"] = trace
    if spec_document is not None:
        body["spec_document"] = dict(spec_document)
    else:
        body["spec"] = spec
    body.update({"profile": profile, "mode": mode})
    if ignore:
        body["ignore"] = [dict(rule) for rule in ignore]
    return body


# ------------------------------------------------------------------------------------ conversion


def _operation(entry: Mapping[str, Any]) -> str | None:
    """``GET /pets/{petId}`` from a report entry's resolution, or ``None``."""
    operation = (entry.get("resolution") or {}).get("operation") or {}
    if operation.get("method") and operation.get("path"):
        return f"{operation['method']} {operation['path']}"
    return None


def _schema(entry: Mapping[str, Any]) -> str | None:
    """The schema of a ``kind: schema`` entry — its name, else its pointer — or ``None``."""
    target = entry.get("target") or {}
    return target.get("name") or target.get("pointer") if entry.get("kind") == "schema" else None


def case_from_entry(entry: Mapping[str, Any], *, position: int, name: str) -> CaseResult:
    """A check-report (or stored-run) entry as a case result.

    Args:
        entry: One entry of a report's ``exchanges``.
        position: The case's place in its contract.
        name: The case's name (used when the entry has none).

    Returns:
        The case result.
    """
    return CaseResult(
        position=position,
        name=str(entry.get("name") or name),
        kind=str(entry.get("kind") or "exchange"),
        verdict=str(entry.get("verdict") or "unchecked"),
        findings=[dict(finding) for finding in entry.get("findings") or []],
        unchecked=[dict(part) for part in entry.get("unchecked") or []],
        reason=entry.get("reason"),
        operation=_operation(entry),
        schema=_schema(entry),
    )


def case_from_trace_report(report: Mapping[str, Any], *, position: int, name: str) -> CaseResult:
    """A trace report (``apiome.contract.trace-report/v1``) as one case result.

    Its findings are every step's and the order section's, as a saved run lists a trace case's.

    Args:
        report: The check-trace route's JSON report.
        position: The case's place in its contract.
        name: The case's name.

    Returns:
        The case result.
    """
    findings: list[dict[str, Any]] = []
    unchecked: list[dict[str, Any]] = []
    for step in report.get("steps") or []:
        findings.extend(dict(finding) for finding in step.get("findings") or [])
        unchecked.extend(dict(part) for part in step.get("unchecked") or [])
    order = report.get("order") or {}
    findings.extend(dict(finding) for finding in order.get("findings") or [])
    unchecked.extend(dict(part) for part in order.get("unchecked") or [])
    return CaseResult(
        position=position,
        name=name,
        kind="trace",
        verdict=str(report.get("verdict") or "unchecked"),
        findings=findings,
        unchecked=unchecked,
    )


def disabled_case(selected: SelectedCase) -> CaseResult:
    """A disabled case, listed with verdict ``disabled``."""
    return CaseResult(position=selected.position, name=selected.name, kind=selected.kind, verdict=DISABLED)


# -------------------------------------------------------------------------------------- findings


def _counts_against(finding: Mapping[str, Any]) -> bool:
    """Whether a finding is one that fails a case: an error that no rule ignores."""
    return finding.get("severity") == "error" and not finding.get("ignored")


def finding_line(finding: Mapping[str, Any]) -> str:
    """``response.body.schema: expected integer but got "two" at /response/body/json/id``."""
    step = finding.get("step")
    prefix = f"step {step}: " if step else ""
    return f"{finding.get('code') or 'finding'}: {prefix}{format_finding(finding)}"


def failure_lines(case: CaseResult) -> list[str]:
    """Why a failed case failed: its counting findings, else its reason."""
    lines = [finding_line(finding) for finding in case.findings if _counts_against(finding)]
    if not lines:
        lines = [case.reason or "the case did not get the verdict it expects"]
    return lines


def _unchecked_lines(case: CaseResult) -> list[str]:
    """Why an unchecked case could not be checked."""
    lines = []
    for part in case.unchecked:
        reason = str(part.get("reason") or part.get("message") or "")
        lines.append(f"{part.get('part') or 'unchecked'}: {reason}".rstrip(": "))
    if not lines and case.reason:
        lines.append(case.reason)
    return lines or ["the case could not be checked"]


# ---------------------------------------------------------------------------------- renderings


def _summary_line(suite: SuiteResult) -> str:
    """``Summary: 3 contracts · 60 cases: 58 passed · 2 failed · 0 unchecked`` (+ disabled / errors)."""
    counts = suite.counts
    checked = sum(counts[verdict] for verdict in VERDICTS)
    parts = [f"{counts[verdict]} {verdict}" for verdict in VERDICTS]
    if counts[DISABLED]:
        parts.append(f"{counts[DISABLED]} disabled")
    errors = sum(1 for contract in suite.contracts if contract.error)
    if errors:
        parts.append(f"{errors} could not run")
    contracts = len(suite.contracts)
    return (
        f"Summary: {contracts} contract{'s' if contracts != 1 else ''} · {checked} case"
        f"{'s' if checked != 1 else ''}: " + " · ".join(parts)
    )


def _heading(contract: ContractResult) -> str:
    """``contracts/pets.contract.yaml — Pets against project/petstore/1.0.0 (version 1.0.0): failed``."""
    text = f"{contract.label} — {contract.name}"
    if contract.spec:
        text += f" against {contract.spec}"
    if contract.version_label and not contract.spec.endswith(f"/{contract.version_label}"):
        text += f" (version {contract.version_label})"
    if contract.run and contract.run.get("number") is not None:
        text += f", run #{contract.run['number']}"
    live = ((contract.run or {}).get("live") or {}).get("target") or {}
    if live.get("slug"):
        text += f", live against {live['slug']}"
    return f"{text}: {contract.verdict}"


def _recorded_line(contract: ContractResult) -> str | None:
    """What ``--record`` did for a file, as one line."""
    recorded = contract.recorded
    if not recorded:
        return None
    if recorded.get("run") is None:
        return f"    not recorded: {recorded.get('warning') or 'no saved contract matches this file'}"
    line = f"    recorded as run #{recorded['run']} of {recorded.get('slug')} ({recorded.get('state') or '?'})"
    if recorded.get("warning"):
        line += f" — {recorded['warning']}"
    return line


def render_text(suite: SuiteResult) -> str:
    """The terminal report: per contract a heading and one row per case, then failures and a summary.

    Args:
        suite: The suite.

    Returns:
        The text, newline-terminated.
    """
    lines: list[str] = []
    for contract in suite.contracts:
        lines.append(_heading(contract))
        if contract.error:
            lines.append(f"    could not run: {contract.error}")
        for case in contract.cases:
            against = case.operation or (f"schema {case.schema}" if case.schema else None)
            lines.append(f"    [{case.verdict}] {case.test_name}" + (f" — {against}" if against else ""))
            if case.verdict == "failed":
                lines.extend(f"        {line}" for line in failure_lines(case))
            elif case.verdict == "unchecked":
                lines.extend(f"        {line}" for line in _unchecked_lines(case))
        recorded = _recorded_line(contract)
        if recorded:
            lines.append(recorded)
        lines.append("")
    failures = _failures(suite)
    if failures:
        lines.append("Failures:")
        lines.extend(f"  {label} › {test} › {line}" for label, test, line in failures)
        lines.append("")
    lines.append(_summary_line(suite))
    lines.append(f"Verdict: {suite.verdict}")
    return "\n".join(lines) + "\n"


def _failures(suite: SuiteResult) -> list[tuple[str, str, str]]:
    """``(contract label, test name, finding)`` for every failing finding, in suite order."""
    out: list[tuple[str, str, str]] = []
    for contract in suite.contracts:
        for case in contract.cases:
            if case.verdict == "failed":
                out.extend((contract.label, case.test_name, line) for line in failure_lines(case))
    return out


def _md(text: Any) -> str:
    """Text safe inside a Markdown table cell: pipes escaped, newlines flattened."""
    return " ".join(str(text).split()).replace("|", "\\|")


def render_markdown(suite: SuiteResult) -> str:
    """The report as Markdown for a pull-request comment: a table of contracts, then failures.

    Args:
        suite: The suite.

    Returns:
        The Markdown, newline-terminated.
    """
    lines = [
        f"### Contract tests: {suite.verdict}",
        "",
        _summary_line(suite).removeprefix("Summary: "),
        "",
        "| Contract | Version | Verdict | Passed | Failed | Unchecked | Disabled |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for contract in suite.contracts:
        counts = contract.counts
        version = contract.version_label or (contract.spec.rsplit("/", 1)[-1] if contract.spec else "")
        lines.append(
            f"| `{_md(contract.label)}` {_md(contract.name)} | {_md(version)} | **{contract.verdict}** | "
            f"{counts['passed']} | {counts['failed']} | {counts['unchecked']} | {counts[DISABLED]} |"
        )
    errors = [contract for contract in suite.contracts if contract.error]
    if errors:
        lines += ["", "**Could not run**", ""]
        lines += [f"- `{_md(contract.label)}`: {_md(contract.error)}" for contract in errors]
    failures = _failures(suite)
    if failures:
        lines += ["", "**Failures**", ""]
        lines += [f"- `{_md(label)}` › {_md(test)} › {_md(line)}" for label, test, line in failures]
    recorded = [contract for contract in suite.contracts if contract.recorded and contract.recorded.get("run")]
    if recorded:
        lines += ["", "**Recorded runs**", ""]
        lines += [
            f"- `{_md(contract.label)}` → run #{contract.recorded['run']} of `{_md(contract.recorded.get('slug'))}`"
            for contract in recorded
            if contract.recorded
        ]
    return "\n".join(lines) + "\n"


def render_junit(suite: SuiteResult) -> str:
    """The report as JUnit XML: a ``testsuite`` per contract, a ``testcase`` per case.

    Test names are ``#<position> <case name>`` under the contract's path or handle (``classname``)
    and carry no time, so the same suite gives the same names on every run. A failed case has a
    ``failure`` naming each finding; an unchecked or disabled case is ``skipped``; a contract that
    could not run has one ``error`` test case.

    Args:
        suite: The suite.

    Returns:
        The XML document, newline-terminated.
    """
    root = ElementTree.Element("testsuites", {"name": "apiome contract test"})
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for contract in suite.contracts:
        element = ElementTree.SubElement(root, "testsuite", {"name": contract.label})
        counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        if contract.error:
            case_element = ElementTree.SubElement(
                element, "testcase", {"classname": contract.label, "name": "(contract)"}
            )
            ElementTree.SubElement(case_element, "error", {"message": contract.error, "type": "could-not-run"})
            counts["tests"] += 1
            counts["errors"] += 1
        for case in contract.cases:
            case_element = ElementTree.SubElement(
                element, "testcase", {"classname": contract.label, "name": case.test_name}
            )
            counts["tests"] += 1
            if case.verdict == "failed":
                lines = failure_lines(case)
                failure = ElementTree.SubElement(case_element, "failure", {"message": lines[0], "type": "contract"})
                failure.text = "\n".join(lines)
                counts["failures"] += 1
            elif case.verdict in ("unchecked", DISABLED):
                message = "disabled" if case.verdict == DISABLED else "; ".join(_unchecked_lines(case))
                ElementTree.SubElement(case_element, "skipped", {"message": message})
                counts["skipped"] += 1
        for key, value in counts.items():
            element.set(key, str(value))
            totals[key] += value
    for key, value in totals.items():
        root.set(key, str(value))
    ElementTree.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="unicode") + "\n"


def suite_json(suite: SuiteResult) -> dict[str, Any]:
    """The report as ``apiome.contract.test-report/v1`` (the ``--json`` output).

    Args:
        suite: The suite.

    Returns:
        ``{format, verdict, summary, contracts[]}``; each contract has its cases with the findings
        as the server reported them.
    """
    counts = suite.counts
    contracts = []
    for contract in suite.contracts:
        contracts.append(
            {
                "label": contract.label,
                "name": contract.name,
                "source": contract.source,
                "spec": contract.spec,
                "versionLabel": contract.version_label,
                "verdict": contract.verdict,
                "counts": contract.counts,
                "error": contract.error,
                "run": contract.run,
                "recorded": contract.recorded,
                "cases": [
                    {
                        "position": case.position,
                        "test": case.test_name,
                        "name": case.name,
                        "kind": case.kind,
                        "verdict": case.verdict,
                        "operation": case.operation,
                        "schema": case.schema,
                        "reason": case.reason,
                        "findings": case.findings,
                        "unchecked": case.unchecked,
                    }
                    for case in contract.cases
                ],
            }
        )
    return {
        "format": REPORT_FORMAT,
        "verdict": suite.verdict,
        "summary": {
            "contracts": len(suite.contracts),
            "cases": sum(counts[verdict] for verdict in VERDICTS),
            "byVerdict": {verdict: counts[verdict] for verdict in VERDICTS},
            "disabled": counts[DISABLED],
            "errors": sum(1 for contract in suite.contracts if contract.error),
        },
        "contracts": contracts,
    }


# ------------------------------------------------------------------------------------- exit code


def exit_code_for_suite(suite: SuiteResult, *, fail_on_unchecked: bool) -> int:
    """The exit code of a suite, as SCT-5.1's.

    Args:
        suite: The suite.
        fail_on_unchecked: ``--fail-on-unchecked``.

    Returns:
        9 when a case failed; else the worst error of a contract that could not run (2 refused,
        1 could not run); else 8 when a case was unchecked and ``fail_on_unchecked``; else 0.
    """
    if suite.counts["failed"]:
        return EXIT_CONTRACT_FAILED
    errors = [contract.error_exit for contract in suite.contracts if contract.error]
    if errors:
        return EXIT_USAGE if EXIT_USAGE in errors else EXIT_ERROR
    if fail_on_unchecked and suite.counts["unchecked"]:
        return EXIT_CONTRACT_UNCHECKED
    return EXIT_SUCCESS


# ------------------------------------------------------------------------------------ CI context


def detect_build_url(environ: Mapping[str, str]) -> str | None:
    """The URL of the CI build this runs in, from the CI's own variables.

    Args:
        environ: The environment.

    Returns:
        The build's URL (GitHub Actions, GitLab, Jenkins, Buildkite, CircleCI, Bitbucket, Azure
        Pipelines), or ``None`` outside CI.
    """

    def get(name: str) -> str:
        """The variable's value, trimmed; empty when it is not set."""
        return (environ.get(name) or "").strip()

    if get("GITHUB_SERVER_URL") and get("GITHUB_REPOSITORY") and get("GITHUB_RUN_ID"):
        return f"{get('GITHUB_SERVER_URL')}/{get('GITHUB_REPOSITORY')}/actions/runs/{get('GITHUB_RUN_ID')}"
    for name in ("CI_JOB_URL", "BUILDKITE_BUILD_URL", "CIRCLE_BUILD_URL", "BUILD_URL"):
        if get(name):
            return get(name)
    if get("BITBUCKET_GIT_HTTP_ORIGIN") and get("BITBUCKET_BUILD_NUMBER"):
        return f"{get('BITBUCKET_GIT_HTTP_ORIGIN')}/pipelines/results/{get('BITBUCKET_BUILD_NUMBER')}"
    if get("SYSTEM_COLLECTIONURI") and get("SYSTEM_TEAMPROJECT") and get("BUILD_BUILDID"):
        base = get("SYSTEM_COLLECTIONURI").rstrip("/")
        return f"{base}/{get('SYSTEM_TEAMPROJECT')}/_build/results?buildId={get('BUILD_BUILDID')}"
    return None


def record_message(*, commit: str | None, build_url: str | None, source: str | None = None) -> str:
    """The ``message`` a CLI run is stored with: where it came from, the commit and the build.

    Args:
        commit: The commit, or ``None``.
        build_url: The CI build's URL, or ``None``.
        source: The contract file recorded, or ``None`` for a stored run.

    Returns:
        ``apiome contract test · contracts/pets.contract.yaml · commit 1a2b3c · build https://…``,
        at most :data:`MAX_MESSAGE_CHARS` characters.
    """
    parts = ["apiome contract test"]
    if source:
        parts.append(source.replace(os.sep, "/"))
    if commit:
        parts.append(f"commit {commit}")
    if build_url:
        parts.append(f"build {build_url}")
    return " · ".join(parts)[:MAX_MESSAGE_CHARS]
