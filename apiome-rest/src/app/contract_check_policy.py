"""Strictness profile, ignore rules and the verdict of one exchange (SCT-2.4, #7381). Pure.

A contract check (SCT-2.2 / 2.3) reports findings at their ``balanced`` severity. A
:class:`CheckPolicy` then decides what they mean for one exchange:

1. **Profile.** Every finding is re-read under the policy's strictness profile
   (:func:`app.contract_check_findings.apply_profile`): only ``severity`` changes.
2. **Ignore rules.** An :class:`IgnoreRule` selects findings by ``code``, by exchange pointer
   glob (``pointer``), by ``operation`` and by ``schema``; every selector it gives must match. Each rule has a
   required ``reason`` and an optional ``expires`` date. A finding a live rule matches stays in
   the report, marked ``ignored`` with the rule's reason, and no longer counts toward the verdict.
   A rule whose date has passed **stops ignoring** and is reported in ``expiredIgnores`` of every
   exchange it would have matched.
3. **Verdict** (:func:`judge_exchange`): ``failed`` when a finding that is not ignored is an
   ``error``; otherwise ``passed`` when anything was checked; otherwise ``unchecked``. An exchange
   whose operation did not resolve is always ``unchecked``. Never guessed.
4. **Negative cases.** An exchange with ``expect: invalid`` says the spec must reject it: it
   passes only when at least one error (not ignored) is found, and ``rejectedBy`` names those
   errors; with none it fails, and with nothing checked it is ``unchecked``.

Ignore rules in JSON (the form a saved contract and the check route accept)::

    {"code": "request.header.undeclared", "pointer": "/request/headers/*",
     "operation": "GET /pets/{petId}", "reason": "Gateway adds X-Trace", "expires": "2027-03-31"}

``pointer`` globs: ``*`` matches within one pointer segment, ``**`` across segments, ``?`` one
character. ``code`` is a registered code or a glob over codes (``request.query.*``) that matches at
least one. ``operation`` is an ``operationId`` or ``METHOD /path/template``; it never matches
a finding of a schema check (SCT-9.2). ``schema`` is the component name or the JSON Pointer of the
schema a payload was checked against; it never matches a finding of an exchange. ``expires`` is the last
day the rule ignores (``YYYY-MM-DD``, read in UTC).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable, List, Mapping, Optional, Pattern, Sequence, Tuple

from .contract_check_findings import (
    DEFAULT_PROFILE,
    PROFILES,
    RULES,
    SEVERITY_ERROR,
    SEVERITY_OFF,
    VERDICT_FAILED,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    Finding,
    Ignored,
    Unchecked,
    apply_profile,
    severity_for,
    sort_findings,
    verdict_of,
)
from .contract_check_resolve import OperationRef, Resolution, verdict_after_checks

__all__ = [
    "EXPECT_INVALID",
    "EXPECT_VALID",
    "CheckPolicy",
    "ExchangeVerdict",
    "IgnoreRule",
    "PolicyError",
    "PolicyResult",
    "SchemaRef",
    "judge_exchange",
    "judge_schema",
    "parse_ignore_rules",
    "parse_policy",
]

#: The exchange's payload must fit the spec (SCT-1.3 ``expect`` default).
EXPECT_VALID = "valid"
#: A negative case: the spec must reject the exchange.
EXPECT_INVALID = "invalid"

#: The keys an ignore rule's JSON form may hold.
_RULE_KEYS = ("code", "pointer", "operation", "schema", "reason", "expires")
#: The longest ignore-rule reason, in characters.
_MAX_REASON = 500


class PolicyError(ValueError):
    """A strictness profile or ignore rule that cannot be used, with a message naming where."""


def _pointer_pattern(glob: str) -> Pattern[str]:
    """Compile an exchange-pointer glob.

    Args:
        glob: The glob (``/request/headers/*``, ``/response/body/json/**``).

    Returns:
        A full-match pattern: ``**`` spans segments, ``*`` stays inside one, ``?`` is one
        character other than ``/``; everything else is literal.
    """
    parts: List[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def _operation_matches(selector: str, operation: Optional[OperationRef]) -> bool:
    """Whether an ``operation`` selector names an operation.

    Args:
        selector: An ``operationId`` or ``METHOD /path/template``.
        operation: The exchange's operation, or ``None`` when it did not resolve.

    Returns:
        True when the selector is the operation's id, or its method (any case) and template.
    """
    if operation is None:
        return False
    method, _, path = selector.partition(" ")
    if path:
        return method.lower() == operation.method.lower() and path.strip() == operation.path
    return operation.operation_id is not None and selector == operation.operation_id


@dataclass(frozen=True)
class SchemaRef:
    """The schema a payload was checked against, as ignore rules and reports name it (SCT-9.2).

    Attributes:
        pointer: JSON Pointer of the schema in the document the user wrote.
        name: Its component name, or ``None`` for an inline schema.
    """

    pointer: str
    name: Optional[str] = None

    @property
    def label(self) -> str:
        """How messages name the schema: its component name, else its pointer."""
        return self.name if self.name is not None else self.pointer

    def matches(self, selector: str) -> bool:
        """Whether an ignore rule's ``schema`` selector names this schema.

        Args:
            selector: A component name or a JSON Pointer.

        Returns:
            True when it is the schema's name or its pointer.
        """
        return selector in (self.name, self.pointer)


@dataclass(frozen=True)
class IgnoreRule:
    """One ignore rule. Every selector it gives must match a finding; at least one is required.

    Attributes:
        reason: Why the finding is accepted — required, shown on every finding it ignores.
        code: A rule code or a glob over codes.
        pointer: A glob over the finding's exchange pointer.
        operation: An ``operationId`` or ``METHOD /path/template``.
        schema: The component name or JSON Pointer of a schema (schema checks only).
        expires: The last day the rule ignores, or ``None`` for no expiry.
        index: The rule's position in its policy (0-based), for reports.
    """

    reason: str
    code: Optional[str] = None
    pointer: Optional[str] = None
    operation: Optional[str] = None
    expires: Optional[date] = None
    index: int = 0
    schema: Optional[str] = None
    _pointer: Optional[Pattern[str]] = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Compile the pointer glob once."""
        if self.pointer is not None:
            object.__setattr__(self, "_pointer", _pointer_pattern(self.pointer))

    def expired(self, today: date) -> bool:
        """Whether the rule has stopped ignoring.

        Args:
            today: The day of the check.

        Returns:
            True when the rule has an expiry date and ``today`` is after it.
        """
        return self.expires is not None and today > self.expires

    def matches(
        self, finding: Finding, operation: Optional[OperationRef], schema: Optional[SchemaRef] = None
    ) -> bool:
        """Whether every selector of the rule matches a finding.

        Args:
            finding: The finding.
            operation: The operation of the finding's exchange (``None`` when unresolved,
                and for a schema check).
            schema: The schema of a schema check, or ``None`` for an exchange.

        Returns:
            True when the code, pointer, operation and schema selectors that are set all match.
        """
        if self.code is not None and not fnmatchcase(finding.code, self.code):
            return False
        if self._pointer is not None and not self._pointer.match(finding.exchange_pointer):
            return False
        if self.operation is not None and not _operation_matches(self.operation, operation):
            return False
        if self.schema is not None and (schema is None or not schema.matches(self.schema)):
            return False
        return True

    def marker(self) -> Ignored:
        """The marker a matched finding carries.

        Returns:
            The rule's reason, index and expiry date.
        """
        return Ignored(
            reason=self.reason,
            rule=self.index,
            expires=None if self.expires is None else self.expires.isoformat(),
        )

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form (the same keys :func:`parse_ignore_rules` reads, plus ``rule``).

        Returns:
            ``rule`` and ``reason`` always; ``code``, ``pointer``, ``operation``, ``schema`` and
            ``expires`` when set.
        """
        data: Dict[str, Any] = {"rule": self.index, "reason": self.reason}
        for key in ("code", "pointer", "operation", "schema"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        if self.expires is not None:
            data["expires"] = self.expires.isoformat()
        return data


def _optional_text(value: Mapping[str, Any], key: str, where: str) -> Optional[str]:
    """Read an optional, non-empty string selector.

    Args:
        value: The rule's JSON object.
        key: The key.
        where: Where the rule is, for messages (``ignore[2]``).

    Returns:
        The trimmed string, or ``None`` when the key is absent or null.

    Raises:
        PolicyError: When the value is not a non-empty string.
    """
    raw = value.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise PolicyError(f"{where}.{key} must be a non-empty string")
    return raw.strip()


def _parse_date(value: Any) -> Optional[date]:
    """Read a ``YYYY-MM-DD`` date.

    Args:
        value: Anything.

    Returns:
        The date, or ``None`` when the value is not a string in exactly that form.
    """
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _parse_rule(value: Any, index: int) -> IgnoreRule:
    """Read one ignore rule from its JSON form.

    Args:
        value: The JSON object.
        index: Its position in the list.

    Returns:
        The rule.

    Raises:
        PolicyError: On an unknown key, a missing reason, no selector, a code glob that matches no
            registered code, a pointer glob that does not start with ``/`` or a bad date.
    """
    where = f"ignore[{index}]"
    if not isinstance(value, Mapping):
        raise PolicyError(f"{where} must be an object")
    unknown = sorted(set(value) - set(_RULE_KEYS))
    if unknown:
        raise PolicyError(f"{where} has unknown key(s) {', '.join(unknown)}: use {', '.join(_RULE_KEYS)}")
    reason = value.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise PolicyError(f"{where}.reason is required: say why these findings are accepted")
    if len(reason) > _MAX_REASON:
        raise PolicyError(f"{where}.reason is longer than {_MAX_REASON} characters")
    code = _optional_text(value, "code", where)
    pointer = _optional_text(value, "pointer", where)
    operation = _optional_text(value, "operation", where)
    schema = _optional_text(value, "schema", where)
    if code is None and pointer is None and operation is None and schema is None:
        raise PolicyError(f"{where} needs at least one of code, pointer, operation or schema")
    if code is not None and not any(fnmatchcase(known, code) for known in RULES):
        raise PolicyError(f"{where}.code {code!r} matches no rule code")
    if pointer is not None and not pointer.startswith("/"):
        raise PolicyError(f"{where}.pointer must be a JSON Pointer glob starting with '/'")
    expires: Optional[date] = None
    raw_expires = value.get("expires")
    if raw_expires is not None:
        expires = _parse_date(raw_expires)
        if expires is None:
            raise PolicyError(f"{where}.expires must be a date written YYYY-MM-DD")
    return IgnoreRule(
        reason=reason.strip(),
        code=code,
        pointer=pointer,
        operation=operation,
        schema=schema,
        expires=expires,
        index=index,
    )


def parse_ignore_rules(value: Any) -> Tuple[IgnoreRule, ...]:
    """Read a list of ignore rules from JSON.

    Args:
        value: A list of rule objects, or ``None`` for none.

    Returns:
        The rules, each with its position as ``index``.

    Raises:
        PolicyError: When the value is not a list or a rule is not usable.
    """
    if value is None:
        return ()
    if not isinstance(value, list):
        raise PolicyError("ignore must be a list of rules")
    return tuple(_parse_rule(item, index) for index, item in enumerate(value))


@dataclass(frozen=True)
class PolicyResult:
    """Findings after a policy was applied.

    Attributes:
        findings: Every finding, in deterministic order, under the policy's profile; matched
            ones carry ``ignored``.
        expired: The expired rules that would have matched one of the findings, in rule order.
    """

    findings: List[Finding]
    expired: List[IgnoreRule]


@dataclass(frozen=True)
class CheckPolicy:
    """A strictness profile and the ignore rules that go with it.

    Attributes:
        profile: One of :data:`app.contract_check_findings.PROFILES`.
        ignore: The ignore rules, in order.
    """

    profile: str = DEFAULT_PROFILE
    ignore: Tuple[IgnoreRule, ...] = ()

    def __post_init__(self) -> None:
        """Refuse an unknown profile.

        Raises:
            PolicyError: When ``profile`` is not one of the profiles.
        """
        if self.profile not in PROFILES:
            raise PolicyError(f"profile must be one of {', '.join(PROFILES)}, not {self.profile!r}")

    def expired_rules(self, today: date) -> List[IgnoreRule]:
        """The rules that no longer ignore anything, for a run-level notice.

        Args:
            today: The day of the check.

        Returns:
            The expired rules, in rule order.
        """
        return [rule for rule in self.ignore if rule.expired(today)]

    def apply(
        self,
        findings: Iterable[Finding],
        operation: Optional[OperationRef],
        *,
        today: Optional[date] = None,
        schema: Optional[SchemaRef] = None,
    ) -> PolicyResult:
        """Apply the profile, then the ignore rules, to the findings of one exchange or payload.

        A finding the profile does not report (``off``) is dropped.

        The first live rule that matches a finding ignores it. An expired rule never ignores; it
        is reported when it would have matched.

        Args:
            findings: The exchange's findings (any profile).
            operation: The exchange's operation, or ``None`` when it did not resolve.
            today: The day of the check (default: today in UTC).
            schema: The schema of a schema check, or ``None`` for an exchange.

        Returns:
            The findings in deterministic order, and the expired rules that matched.
        """
        day = today or datetime.now(timezone.utc).date()
        out: List[Finding] = []
        expired: Dict[int, IgnoreRule] = {}
        for finding in sort_findings(apply_profile(findings, self.profile)):
            if finding.severity == SEVERITY_OFF:
                continue
            marker: Optional[Ignored] = None
            for rule in self.ignore:
                if not rule.matches(finding, operation, schema):
                    continue
                if rule.expired(day):
                    expired.setdefault(rule.index, rule)
                    continue
                marker = rule.marker()
                break
            out.append(finding if marker is None else replace(finding, ignored=marker))
        return PolicyResult(findings=out, expired=[expired[key] for key in sorted(expired)])


def parse_policy(value: Any) -> CheckPolicy:
    """Read a policy from JSON: ``{"profile": "balanced", "ignore": [...]}``.

    Args:
        value: The JSON object, or ``None`` for the default policy.

    Returns:
        The policy.

    Raises:
        PolicyError: On an unknown key, an unknown profile or an unusable ignore rule.
    """
    if value is None:
        return CheckPolicy()
    if not isinstance(value, Mapping):
        raise PolicyError("policy must be an object")
    unknown = sorted(set(value) - {"profile", "ignore"})
    if unknown:
        raise PolicyError(f"policy has unknown key(s) {', '.join(unknown)}: use profile, ignore")
    profile = value.get("profile", DEFAULT_PROFILE)
    if not isinstance(profile, str):
        raise PolicyError(f"profile must be one of {', '.join(PROFILES)}")
    return CheckPolicy(profile=profile, ignore=parse_ignore_rules(value.get("ignore")))


@dataclass(frozen=True)
class ExchangeVerdict:
    """The judged outcome of one exchange.

    Attributes:
        verdict: ``passed``, ``failed`` or ``unchecked``.
        expect: ``valid`` or ``invalid`` (a negative case).
        profile: The strictness profile used.
        findings: Every finding of the request and the response, in deterministic order.
        unchecked: The parts that could not be checked.
        expired_ignores: Expired ignore rules that would have matched a finding.
        rejected_by: For a negative case, the error findings that reject the exchange.
        reason: One sentence explaining a negative case's verdict, or an unresolved exchange's.
    """

    verdict: str
    expect: str
    profile: str
    findings: List[Finding]
    unchecked: List[Unchecked]
    expired_ignores: List[IgnoreRule]
    rejected_by: List[Finding]
    reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``verdict``, ``expect``, ``profile``, ``findings``, ``unchecked`` and
            ``expiredIgnores`` always; ``rejectedBy`` (code and exchange pointer of each error)
            for a negative case; ``reason`` when set.
        """
        data: Dict[str, Any] = {
            "verdict": self.verdict,
            "expect": self.expect,
            "profile": self.profile,
            "findings": [finding.to_dict() for finding in self.findings],
            "unchecked": [entry.to_dict() for entry in self.unchecked],
            "expiredIgnores": [rule.to_dict() for rule in self.expired_ignores],
        }
        if self.expect == EXPECT_INVALID:
            data["rejectedBy"] = [
                {"code": finding.code, "exchangePointer": finding.exchange_pointer} for finding in self.rejected_by
            ]
        if self.reason is not None:
            data["reason"] = self.reason
        return data


def _side(check: Any) -> Tuple[List[Finding], List[Unchecked], bool]:
    """Read one side's check (a ``RequestCheck`` / ``ResponseCheck``, or ``None``).

    Args:
        check: The check, or ``None`` when that side was not checked.

    Returns:
        Its findings, its unchecked parts and whether it checked anything.
    """
    if check is None:
        return [], [], False
    return list(check.findings), list(check.unchecked), bool(check.checked)


def judge_exchange(
    exchange: Mapping[str, Any],
    resolution: Resolution,
    checks: Sequence[Any],
    policy: Optional[CheckPolicy] = None,
    *,
    today: Optional[date] = None,
) -> ExchangeVerdict:
    """The verdict of one exchange, from its resolution, its checks and a policy.

    Args:
        exchange: The normalized exchange (only its ``expect`` is read).
        resolution: Its resolution (SCT-2.1).
        checks: Its request and response checks (SCT-2.2 / 2.3); ``None`` entries are skipped.
        policy: The profile and ignore rules (default: ``balanced``, no rules).
        today: The day of the check, for ignore-rule expiry (default: today in UTC).

    Returns:
        The verdict. For ``expect: valid``: ``failed`` on any error that is not ignored, else
        ``passed`` when anything was checked, else ``unchecked``. For ``expect: invalid``:
        ``passed`` only when at least one error that is not ignored was found (named in
        ``rejected_by``), ``failed`` when the exchange was checked and none was, ``unchecked``
        otherwise. An unresolved exchange is always ``unchecked``.
    """
    active = policy or CheckPolicy()
    expect = EXPECT_INVALID if exchange.get("expect") == EXPECT_INVALID else EXPECT_VALID
    findings: List[Finding] = []
    unchecked: List[Unchecked] = []
    checked = False
    for check in checks:
        side_findings, side_unchecked, side_checked = _side(check)
        findings.extend(side_findings)
        unchecked.extend(side_unchecked)
        checked = checked or side_checked
    result = active.apply(findings, resolution.operation if resolution.resolved else None, today=today)
    if not resolution.resolved:
        return _verdict(active, expect, result, unchecked, VERDICT_UNCHECKED, resolution.reason)
    verdict, reason = _outcome(result, expect, checked, "exchange")
    if expect == EXPECT_VALID:
        verdict = verdict_after_checks(resolution, verdict)
    return _verdict(active, expect, result, unchecked, verdict, reason)


def judge_schema(
    check: Any,
    policy: Optional[CheckPolicy] = None,
    *,
    expect: str = EXPECT_VALID,
    today: Optional[date] = None,
) -> ExchangeVerdict:
    """The verdict of one payload checked against a schema (SCT-9.2), from its check and a policy.

    Args:
        check: The :class:`app.contract_check_schema.SchemaCheck`.
        policy: The profile and ignore rules (default: ``balanced``, no rules). A rule with an
            ``operation`` never matches here; one with a ``schema`` may.
        expect: ``valid``, or ``invalid`` for a negative case.
        today: The day of the check, for ignore-rule expiry (default: today in UTC).

    Returns:
        The verdict, as :func:`judge_exchange` gives it. A negative case whose schema the version no
        longer has (``payload.target``) fails: nothing rejected the payload. A schema that could not
        be used is ``unchecked``, with the reason.
    """
    active = policy or CheckPolicy()
    expected = EXPECT_INVALID if expect == EXPECT_INVALID else EXPECT_VALID
    findings, unchecked, checked = _side(check)
    if severity_for("payload.undeclared", active.profile) != SEVERITY_OFF:
        unchecked.extend(check.undeclared_unchecked)
    result = active.apply(findings, None, today=today, schema=check.schema)
    if not check.found and expected == EXPECT_INVALID:
        missing = any(finding.ignored is None for finding in result.findings)
        reason = "This negative case could not be checked: the version does not have its schema."
        verdict = VERDICT_FAILED if missing else VERDICT_UNCHECKED
        judged = _verdict(active, expected, result, unchecked, verdict, reason)
        return replace(judged, rejected_by=[])
    verdict, why = _outcome(result, expected, checked, "payload")
    if verdict == VERDICT_UNCHECKED and why is None and unchecked:
        why = unchecked[0].reason
    return _verdict(active, expected, result, unchecked, verdict, why)


def _errors(result: PolicyResult) -> List[Finding]:
    """The findings that count: errors no ignore rule matched."""
    return [f for f in result.findings if f.severity == SEVERITY_ERROR and f.ignored is None]


def _outcome(result: PolicyResult, expect: str, checked: bool, subject: str) -> Tuple[str, Optional[str]]:
    """The verdict of findings a policy was applied to.

    Args:
        result: The findings.
        expect: ``valid`` or ``invalid``.
        checked: Whether anything was checked.
        subject: What was checked, for messages (``exchange`` or ``payload``).

    Returns:
        The verdict, and for a negative case one sentence explaining it.
    """
    if expect == EXPECT_VALID:
        return verdict_of(result.findings, checked=checked), None
    errors = _errors(result)
    if errors:
        codes = ", ".join(sorted({finding.code for finding in errors}))
        return VERDICT_PASSED, f"The spec rejects this negative case, as expected: {codes}."
    if checked:
        return (
            VERDICT_FAILED,
            f"This negative case expects the spec to reject the {subject}, but no error was found.",
        )
    return (
        VERDICT_UNCHECKED,
        "This negative case could not be checked, so whether the spec rejects it is unknown.",
    )


def _verdict(
    policy: CheckPolicy,
    expect: str,
    result: PolicyResult,
    unchecked: List[Unchecked],
    verdict: str,
    reason: Optional[str],
) -> ExchangeVerdict:
    """Assemble an :class:`ExchangeVerdict` from its parts."""
    return ExchangeVerdict(
        verdict=verdict,
        expect=expect,
        profile=policy.profile,
        findings=result.findings,
        unchecked=unchecked,
        expired_ignores=result.expired,
        rejected_by=_errors(result) if expect == EXPECT_INVALID else [],
        reason=reason,
    )
