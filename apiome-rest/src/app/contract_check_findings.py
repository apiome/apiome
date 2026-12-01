"""Findings of a contract check — the model SCT-2.2 / 2.3 report in (SCT-2.4, #7381). Pure.

A contract check (SCT-EPIC-2) compares one recorded exchange with one operation of a spec and
reports what does not fit as **findings**. Every finding carries:

* ``code`` — stable and namespaced (``request.query.undeclared``); a pipeline may parse it, so a
  code never changes meaning once released. Every code is registered in :data:`RULES`.
* ``severity`` — ``error`` | ``warning`` | ``info``. Each rule has a default (the ``balanced``
  severity); the strictness profiles of SCT-2.4 map a code to another severity.
* ``part`` — the part of the exchange it is about (``query``, ``header``, ``body``, …).
* ``exchangePointer`` — a JSON Pointer into the exchange document (SCT-1.3).
* ``specPointer`` — a JSON Pointer into the spec, where the rule that was broken is written.
* ``expected`` / ``actual`` — what the spec asked for and what was sent, rendered short. A
  credential is never rendered: ``actual`` is left out for any value that carries one.
* ``message`` — one sentence a person can act on.

What could not be checked is not a finding: it is an :class:`Unchecked` entry with its reason,
so a body the engine cannot parse is ``unchecked``, never ``failed`` and never ``passed``.

Verdict (:func:`verdict_of`): ``failed`` when any finding is an ``error``; otherwise ``passed``
when anything was checked; otherwise ``unchecked``. Never guessed.

SCT-2.4 builds the strictness profiles and ignore rules on top of this model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

__all__ = [
    "RULES",
    "SEVERITIES",
    "SEVERITY_ERROR",
    "SEVERITY_INFO",
    "SEVERITY_WARNING",
    "VERDICTS",
    "VERDICT_FAILED",
    "VERDICT_PASSED",
    "VERDICT_UNCHECKED",
    "Finding",
    "Rule",
    "Unchecked",
    "render_value",
    "rule_table",
    "sort_findings",
    "verdict_of",
]

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"
SEVERITY_INFO = "info"
#: Every severity, most severe first.
SEVERITIES = (SEVERITY_ERROR, SEVERITY_WARNING, SEVERITY_INFO)

VERDICT_PASSED = "passed"
VERDICT_FAILED = "failed"
VERDICT_UNCHECKED = "unchecked"
#: Every verdict an exchange (or one side of it) can get.
VERDICTS = (VERDICT_PASSED, VERDICT_FAILED, VERDICT_UNCHECKED)

#: The longest rendering of ``expected`` / ``actual``, in characters.
_MAX_RENDERED = 200


@dataclass(frozen=True)
class Rule:
    """One registered rule code.

    Attributes:
        code: The stable code (``request.query.undeclared``).
        part: The part of the exchange it is about.
        severity: Its default (``balanced``) severity.
        summary: What it means, in one sentence (the docs page lists the same text).
    """

    code: str
    part: str
    severity: str
    summary: str


def _rules(*rules: Rule) -> Dict[str, Rule]:
    """Index rules by code, refusing a duplicate.

    Args:
        rules: The rules.

    Returns:
        Code → rule, in the order given.
    """
    out: Dict[str, Rule] = {}
    for rule in rules:
        if rule.code in out:  # pragma: no cover - a programming error caught by the tests
            raise ValueError(f"duplicate rule code {rule.code}")
        out[rule.code] = rule
    return out


#: Every rule code a check can report. The request rules are SCT-2.2's; SCT-2.3 adds the
#: response rules. A test fails when a code is used without being registered here, or when a
#: registered code is missing from the docs page (``ship/contracts/contract-findings.mdx``).
RULES: Dict[str, Rule] = _rules(
    Rule("request.path.schema", "path", SEVERITY_ERROR, "A path parameter does not satisfy its schema."),
    Rule("request.query.required", "query", SEVERITY_ERROR, "A required query parameter is missing."),
    Rule("request.query.schema", "query", SEVERITY_ERROR, "A query parameter does not satisfy its schema."),
    Rule(
        "request.query.undeclared",
        "query",
        SEVERITY_WARNING,
        "The request sends a query parameter the operation does not declare.",
    ),
    Rule(
        "request.query.reserved",
        "query",
        SEVERITY_WARNING,
        "A query value carries a reserved character unencoded, and the parameter does not set allowReserved.",
    ),
    Rule("request.header.required", "header", SEVERITY_ERROR, "A required header is missing."),
    Rule("request.header.schema", "header", SEVERITY_ERROR, "A header does not satisfy its schema."),
    Rule(
        "request.header.undeclared",
        "header",
        SEVERITY_WARNING,
        "The request sends a header the operation does not declare (standard HTTP headers excepted).",
    ),
    Rule("request.cookie.required", "cookie", SEVERITY_ERROR, "A required cookie is missing."),
    Rule("request.cookie.schema", "cookie", SEVERITY_ERROR, "A cookie does not satisfy its schema."),
    Rule(
        "request.security.missing",
        "security",
        SEVERITY_ERROR,
        "No credential the operation's security requires is present where the spec says it goes.",
    ),
    Rule("request.body.required", "body", SEVERITY_ERROR, "The operation requires a request body and none was sent."),
    Rule(
        "request.body.undeclared",
        "body",
        SEVERITY_ERROR,
        "The request sends a body, but the operation declares no request body.",
    ),
    Rule(
        "request.content-type.missing",
        "body",
        SEVERITY_WARNING,
        "The request sends a body without a Content-Type.",
    ),
    Rule(
        "request.content-type.undeclared",
        "body",
        SEVERITY_ERROR,
        "The request's Content-Type is not one the operation declares, directly or by a range.",
    ),
    Rule("request.body.schema", "body", SEVERITY_ERROR, "The request body does not satisfy its schema."),
    Rule(
        "request.body.read-only",
        "body",
        SEVERITY_ERROR,
        "The request body sends a property the schema marks readOnly.",
    ),
    Rule(
        "request.body.encoding",
        "body",
        SEVERITY_ERROR,
        "A multipart part's Content-Type is not one its encoding allows.",
    ),
    Rule(
        "response.status.undeclared",
        "status",
        SEVERITY_ERROR,
        "The response's status is not declared by the operation: no exact code, no range (2XX) and no default.",
    ),
    Rule(
        "response.header.required",
        "header",
        SEVERITY_ERROR,
        "A header the response declares as required is missing (provider reading only).",
    ),
    Rule("response.header.schema", "header", SEVERITY_ERROR, "A response header does not satisfy its schema."),
    Rule(
        "response.body.undeclared",
        "body",
        SEVERITY_ERROR,
        "The response carries a body, but its status declares none (or its status, or HEAD, never has one).",
    ),
    Rule(
        "response.body.missing",
        "body",
        SEVERITY_ERROR,
        "The response's status declares a body and none was returned (provider reading only).",
    ),
    Rule(
        "response.content-type.missing",
        "body",
        SEVERITY_WARNING,
        "The response carries a body without a Content-Type.",
    ),
    Rule(
        "response.content-type.undeclared",
        "body",
        SEVERITY_ERROR,
        "The response's Content-Type is not one its status declares, directly or by a range.",
    ),
    Rule("response.body.schema", "body", SEVERITY_ERROR, "The response body does not satisfy its schema."),
    Rule(
        "response.body.write-only",
        "body",
        SEVERITY_ERROR,
        "The response body carries a property the schema marks writeOnly.",
    ),
)


def render_value(value: Any) -> Any:
    """Render ``expected`` / ``actual`` short enough for a report.

    Args:
        value: Any JSON value.

    Returns:
        The value itself when its JSON is at most 200 characters; otherwise its JSON text cut to
        200 characters and ending in ``…``.
    """
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        text = repr(value)
    if len(text) <= _MAX_RENDERED:
        return value
    return text[: _MAX_RENDERED - 1] + "…"


@dataclass(frozen=True)
class Finding:
    """One way an exchange does not fit its operation.

    Attributes:
        code: A code registered in :data:`RULES`.
        severity: ``error`` | ``warning`` | ``info``.
        part: The part of the exchange (``path``, ``query``, ``header``, ``cookie``,
            ``security``, ``body`` — and ``status`` on the response side).
        exchange_pointer: JSON Pointer into the exchange document.
        spec_pointer: JSON Pointer into the spec.
        message: One sentence a person can act on.
        expected: What the spec asked for (rendered short), or ``None``.
        actual: What was sent (rendered short), or ``None`` — always ``None`` for a credential.
        keyword: The JSON Schema keyword that failed, for schema findings.
    """

    code: str
    severity: str
    part: str
    exchange_pointer: str
    spec_pointer: str
    message: str
    expected: Any = None
    actual: Any = None
    keyword: Optional[str] = None

    @classmethod
    def of(
        cls,
        code: str,
        message: str,
        *,
        exchange_pointer: str,
        spec_pointer: str,
        expected: Any = None,
        actual: Any = None,
        keyword: Optional[str] = None,
    ) -> "Finding":
        """A finding for a registered code, with the code's part and default severity.

        Args:
            code: A code registered in :data:`RULES`.
            message: One sentence a person can act on.
            exchange_pointer: JSON Pointer into the exchange document.
            spec_pointer: JSON Pointer into the spec.
            expected: What the spec asked for.
            actual: What was sent (pass ``None`` for a credential).
            keyword: The failing JSON Schema keyword, for schema findings.

        Returns:
            The finding, with ``expected`` / ``actual`` rendered short.

        Raises:
            KeyError: When ``code`` is not registered.
        """
        rule = RULES[code]
        return cls(
            code=code,
            severity=rule.severity,
            part=rule.part,
            exchange_pointer=exchange_pointer,
            spec_pointer=spec_pointer,
            message=message,
            expected=None if expected is None else render_value(expected),
            actual=None if actual is None else render_value(actual),
            keyword=keyword,
        )

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``code``, ``severity``, ``part``, ``exchangePointer``, ``specPointer`` and
            ``message`` always; ``expected``, ``actual`` and ``keyword`` when set.
        """
        data: Dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "part": self.part,
            "exchangePointer": self.exchange_pointer,
            "specPointer": self.spec_pointer,
            "message": self.message,
        }
        if self.expected is not None:
            data["expected"] = self.expected
        if self.actual is not None:
            data["actual"] = self.actual
        if self.keyword is not None:
            data["keyword"] = self.keyword
        return data


@dataclass(frozen=True)
class Unchecked:
    """A part of the exchange that could not be checked, and why.

    Attributes:
        part: The part (``body``, ``query``, …).
        exchange_pointer: JSON Pointer into the exchange document.
        reason: One sentence: what was not checked and why.
        spec_pointer: JSON Pointer into the spec, when one is relevant.
    """

    part: str
    exchange_pointer: str
    reason: str
    spec_pointer: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``part``, ``exchangePointer``, ``reason`` and, when set, ``specPointer``.
        """
        data: Dict[str, Any] = {"part": self.part, "exchangePointer": self.exchange_pointer, "reason": self.reason}
        if self.spec_pointer is not None:
            data["specPointer"] = self.spec_pointer
        return data


def _sort_key(finding: Finding) -> Tuple[Any, ...]:
    """The deterministic order of findings: by exchange pointer, then code, then spec pointer.

    Args:
        finding: A finding.

    Returns:
        The sort key.
    """
    return (finding.exchange_pointer, finding.code, finding.spec_pointer, finding.message)


def sort_findings(findings: Iterable[Finding]) -> List[Finding]:
    """Findings in their deterministic order, exact duplicates dropped.

    Args:
        findings: The findings.

    Returns:
        A new, sorted list.
    """
    unique: Dict[str, Finding] = {}
    for finding in findings:
        unique.setdefault(json.dumps(finding.to_dict(), sort_keys=True, default=str), finding)
    return sorted(unique.values(), key=_sort_key)


def verdict_of(findings: Iterable[Finding], *, checked: bool) -> str:
    """The verdict of a set of findings — never guessed.

    Args:
        findings: The findings.
        checked: Whether anything was actually checked.

    Returns:
        ``failed`` when any finding is an error, else ``passed`` when something was checked,
        else ``unchecked``.
    """
    if any(finding.severity == SEVERITY_ERROR for finding in findings):
        return VERDICT_FAILED
    return VERDICT_PASSED if checked else VERDICT_UNCHECKED


def rule_table(rules: Mapping[str, Rule] = RULES) -> List[Dict[str, str]]:
    """The registered rules as rows, for the docs and for tooling.

    Args:
        rules: The registry (defaults to :data:`RULES`).

    Returns:
        ``{"code", "part", "severity", "summary"}`` rows, in registry order.
    """
    return [
        {"code": rule.code, "part": rule.part, "severity": rule.severity, "summary": rule.summary}
        for rule in rules.values()
    ]
