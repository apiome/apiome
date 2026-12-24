"""``apiome contract check`` — inputs, request body, report rendering and exit code (SCT-5.1, #7396).

The command checks recorded HTTP exchanges against one version through
``POST /v1/tenants/{tenant}/contracts/check`` (SCT-2.5). The CLI **validates nothing**: this module
only

* reads each input (a file or stdin) into the ``apiome.contract.exchange/v1`` document with the
  SCT-1.3 readers — the same code the server runs (:mod:`apiome_cli.contract_exchange_sources`) —
  so several files, HAR entry filters and a body on its own can be sent as one batch, and a file
  that cannot be read is named before anything is sent;
* builds the request body (:func:`build_request_body`);
* prints the report the server returned (:func:`render_report_text`) and picks the exit code
  (:func:`exit_code_for_report`).

**Credentials.** The readers keep headers as they were sent (they are the server's own code); the
command masks credential header values with :func:`apiome_cli.credential_mask.mask_exchanges`
before the batch is sent, unless ``--keep-credentials`` is given. Nothing read from an input is printed: the human output repeats only the report,
whose request targets the server masks (SCT-3.7), and a refusal names the file, the entry and the
reason — never a header or a body.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from apiome_cli.contract_exchange import (
    PROTOCOL_HTTP,
    ExchangeParseError,
    build_document,
    exchange_from_body,
    normalize_exchange,
)
from apiome_cli.contract_exchange_har import HarFilters
from apiome_cli.contract_exchange_sources import SOURCES, detect_source, parse_exchange_input
from apiome_cli.exit_codes import (
    EXIT_CONTRACT_FAILED,
    EXIT_CONTRACT_UNCHECKED,
    EXIT_ERROR,
    EXIT_SUCCESS,
    EXIT_USAGE,
)

__all__ = [
    "FORMATS",
    "MODES",
    "PROFILES",
    "CheckInput",
    "CheckInputError",
    "build_request_body",
    "exit_code_for_refusal",
    "exit_code_for_report",
    "format_finding",
    "is_bare_json",
    "operation_hint",
    "parse_har_filters",
    "parse_ignore_rules",
    "read_body_exchange",
    "read_inputs",
    "refusal_message",
    "render_report_text",
    "spec_reference",
]

#: Strictness profiles the check route accepts (``profile``).
PROFILES = ("strict", "balanced", "lenient")

#: Readings of a response the check route accepts (``mode``).
MODES = ("provider", "consumer")

#: ``--format`` value → the ``Accept`` media type that asks the route for that rendering.
FORMATS: Dict[str, str] = {
    "junit": "application/junit+xml",
    "md": "text/markdown",
    "sarif": "application/sarif+json",
}

#: The ``--har-filter`` keys and the :class:`HarFilters` field each one fills.
_HAR_FILTER_KEYS = {"url": "urls", "method": "methods", "status": "statuses"}

#: The reason an ``--ignore CODE`` without ``:reason`` is sent with (the route requires one).
DEFAULT_IGNORE_REASON = "Ignored on the command line (apiome contract check --ignore)."

#: Verdict words in the order the summary line lists them.
_VERDICTS = ("passed", "failed", "unchecked")


class CheckInputError(ValueError):
    """An input or an option that cannot be turned into a check request (exit 2).

    The message names the input (a path or ``stdin``) and where in it the problem is, never the
    value it found there, so a credential in a HAR is not repeated.
    """


@dataclass(frozen=True)
class CheckInput:
    """One input of the command.

    Attributes:
        label: Where it came from, for messages: a path, or ``stdin``.
        data: Its bytes.
    """

    label: str
    data: bytes


@dataclass
class ReadResult:
    """What :func:`read_inputs` read.

    Attributes:
        exchanges: Canonical exchanges, in input order.
        sources: ``(label, source, count)`` per input, for the heading.
    """

    exchanges: List[Dict[str, Any]] = field(default_factory=list)
    sources: List[Tuple[str, str, int]] = field(default_factory=list)


# ------------------------------------------------------------------------------------------ options


def spec_reference(*, project: Optional[str], catalog: Optional[str], version: str) -> str:
    """Build the route's ``spec`` reference from ``--project`` / ``--catalog`` and ``--version``.

    Args:
        project: A project slug or id, or ``None``.
        catalog: A Library item slug or id, or ``None``.
        version: A version label, a revision id, ``latest`` or ``latest-published``.

    Returns:
        ``project/{slug}/{version}`` or ``catalog/{item}/{version}``.

    Raises:
        CheckInputError: Neither or both of ``project`` and ``catalog``, or an empty part.
    """
    if bool(project) == bool(catalog):
        raise CheckInputError("Give exactly one of --project and --catalog.")
    version = (version or "").strip()
    if not version:
        raise CheckInputError("--version must not be empty.")
    if project:
        return f"project/{project.strip()}/{version}"
    return f"catalog/{str(catalog).strip()}/{version}"


def operation_hint(value: Optional[str]) -> Optional[Dict[str, str]]:
    """Read ``--operation`` into an exchange's ``operation`` hint.

    Args:
        value: An ``operationId`` (``getPet``) or a method and path template
            (``GET /pets/{petId}``), or ``None``.

    Returns:
        ``{"operationId": …}``, ``{"method": …, "path": …}`` or ``None``.

    Raises:
        CheckInputError: An empty value, or a method followed by something that is not a path.
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise CheckInputError("--operation must not be empty.")
    method, sep, path = text.partition(" ")
    if not sep:
        return {"operationId": text}
    path = path.strip()
    if not path.startswith("/"):
        raise CheckInputError(
            f"--operation {value!r}: give an operationId, or a method and a path template such as 'GET /pets/{{petId}}'."
        )
    return {"method": method.upper(), "path": path}


def parse_ignore_rules(
    values: Optional[Sequence[str]], *, default_reason: str = DEFAULT_IGNORE_REASON
) -> Optional[List[Dict[str, str]]]:
    """Read ``--ignore CODE[:reason]`` values into the route's ignore rules.

    Args:
        values: The repeated option values.
        default_reason: The reason of a value without one, naming the command.

    Returns:
        ``[{"code", "reason"}, …]`` (a value without a reason gets ``default_reason``),
        or ``None`` when there are none.

    Raises:
        CheckInputError: A value with no code.
    """
    if not values:
        return None
    rules: List[Dict[str, str]] = []
    for value in values:
        code, _, reason = value.partition(":")
        code = code.strip()
        if not code:
            raise CheckInputError(f"--ignore {value!r}: give a rule code, e.g. request.header.undeclared:the gateway adds it.")
        rules.append({"code": code, "reason": reason.strip() or default_reason})
    return rules


def parse_har_filters(values: Optional[Sequence[str]]) -> Optional[HarFilters]:
    """Read ``--har-filter KEY=VALUE`` values into HAR entry filters.

    Keys are ``url`` (a glob with ``*`` / ``?``, otherwise a substring), ``method`` and ``status``
    (``200`` or ``2xx``). Values of one key keep an entry when any matches; keys together keep it
    when all do.

    Args:
        values: The repeated option values.

    Returns:
        The filters, or ``None`` when there are none.

    Raises:
        CheckInputError: An unknown key, a missing value or a malformed status.
    """
    if not values:
        return None
    collected: Dict[str, List[str]] = {name: [] for name in _HAR_FILTER_KEYS.values()}
    for value in values:
        key, sep, item = value.partition("=")
        key = key.strip().lower()
        item = item.strip()
        if not sep or key not in _HAR_FILTER_KEYS or not item:
            raise CheckInputError(
                f"--har-filter {value!r}: use url=PATTERN, method=GET or status=2xx."
            )
        collected[_HAR_FILTER_KEYS[key]].append(item)
    filters = HarFilters(**{name: tuple(items) for name, items in collected.items()})
    try:
        filters.validate()
    except ExchangeParseError as exc:
        raise CheckInputError(f"--har-filter: {exc}") from exc
    return filters


# ------------------------------------------------------------------------------------------- inputs


def _parse_error(label: str, exc: ExchangeParseError) -> CheckInputError:
    """Turn a reader's refusal into one message naming the input and where in it.

    Only the reader's message and its location are used; the readers never put a header value or
    a body in either.
    """
    where = []
    if exc.line is not None:
        where.append(f"line {exc.line}")
    if exc.index is not None:
        where.append(f"entry {exc.index}")
    if exc.location:
        where.append(exc.location)
    suffix = f" ({', '.join(where)})" if where else ""
    return CheckInputError(f"{label}: {exc}{suffix} [{exc.code}]")


#: Keys that mark a JSON object as an exchange (or a document of them) rather than a payload.
_EXCHANGE_KEYS = frozenset({"exchanges", "request", "response", "format", "protocol", "log"})

#: What to run for a payload that has no request or response around it (SCT-9.4).
PAYLOAD_HINT = (
    "To check a payload on its own against a schema, run: "
    "apiome schema test --schema project/PROJECT/VERSION/SCHEMA --payload {file}"
)


def is_bare_json(data: bytes) -> bool:
    """Whether an input is a JSON value with nothing of an exchange in it: a payload on its own.

    Args:
        data: The input.

    Returns:
        True for a scalar, an object without any exchange key, or a list that holds no object with one.
    """
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        return False
    items = value if isinstance(value, list) else [value]
    return not any(isinstance(item, dict) and _EXCHANGE_KEYS & item.keys() for item in items)


def read_inputs(
    inputs: Sequence[CheckInput],
    *,
    source: Optional[str] = None,
    har_filters: Optional[HarFilters] = None,
    operation: Optional[Mapping[str, str]] = None,
) -> ReadResult:
    """Read every input into canonical exchanges.

    Args:
        inputs: The files (or stdin), in order.
        source: ``--from`` (one of :data:`SOURCES`), or ``None`` to detect each input's source.
        har_filters: ``--har-filter``; applied to HAR inputs only.
        operation: ``--operation``; set as the hint of every exchange that names none.

    Returns:
        The exchanges and, per input, its source and count.

    Raises:
        CheckInputError: An unreadable input (named), filters with no HAR input, or a batch over
            5,000 exchanges.
    """
    if source is not None and source not in SOURCES:
        raise CheckInputError(f"--from must be one of {', '.join(SOURCES)}.")
    result = ReadResult()
    for item in inputs:
        try:
            item_source = source or detect_source(item.data)
            filters = har_filters if item_source == "har" else None
            document = parse_exchange_input(item.data, source=item_source, har_filters=filters)
        except ExchangeParseError as exc:
            error = _parse_error(item.label, exc)
            if source in (None, "json") and is_bare_json(item.data):
                file = "-" if item.label == "stdin" else shlex.quote(item.label)
                error = CheckInputError(f"{error}\n{PAYLOAD_HINT.format(file=file)}")
            raise error from exc
        exchanges = list(document["exchanges"])
        result.sources.append((item.label, item_source, len(exchanges)))
        result.exchanges.extend(exchanges)
    if har_filters is not None and not any(src == "har" for _, src, _ in result.sources):
        raise CheckInputError("--har-filter applies to HAR captures, and no input is one.")
    if operation:
        for exchange in result.exchanges:
            # A message names its channel, a GraphQL document its fields, a gRPC call its method: the hint is for HTTP.
            if exchange.get("protocol", PROTOCOL_HTTP) == PROTOCOL_HTTP:
                exchange.setdefault("operation", dict(operation))
    try:
        build_document(result.exchanges)
    except ExchangeParseError as exc:
        raise CheckInputError(f"{exc} [{exc.code}]") from exc
    return result


def read_body_exchange(
    *,
    operation: Optional[Mapping[str, str]],
    request_body: Optional[CheckInput],
    response_body: Optional[CheckInput],
    status: Optional[int],
) -> Dict[str, Any]:
    """Build one exchange from ``--request-body`` and / or ``--response-body``.

    A body says nothing about where it was sent, so ``--operation`` is required, and a response
    body needs ``--status``. Given both, the exchange carries the request and the response.

    Args:
        operation: The ``--operation`` hint.
        request_body: The request body input, or ``None``.
        response_body: The response body input, or ``None``.
        status: ``--status``.

    Returns:
        A canonical exchange.

    Raises:
        CheckInputError: No operation, a response body without a status, a status without a
            response body, or a body over the limit.
    """
    if not operation:
        raise CheckInputError("--request-body / --response-body need --operation (an operationId, or 'METHOD /path').")
    if response_body is None and status is not None:
        raise CheckInputError("--status goes with --response-body.")
    if response_body is not None and status is None:
        raise CheckInputError("--response-body needs --status, e.g. --status 200.")
    exchange: Dict[str, Any] = {"operation": dict(operation)}
    sides = (("request", request_body), ("response", response_body))
    for direction, body in sides:
        if body is None:
            continue
        try:
            built = exchange_from_body(body.data, direction=direction, operation=operation, status=status)
        except ExchangeParseError as exc:
            raise _parse_error(body.label, exc) from exc
        exchange[direction] = built[direction]
    return normalize_exchange(exchange)


def build_request_body(
    *,
    spec: Optional[str],
    exchanges: Sequence[Mapping[str, Any]],
    profile: str,
    mode: str,
    ignore: Optional[List[Dict[str, str]]],
    base_path: Optional[str],
    spec_document: Optional[Mapping[str, Any]] = None,
    payloads: Sequence[Mapping[str, Any]] = (),
) -> Dict[str, Any]:
    """The body of ``POST …/contracts/check``.

    Args:
        spec: The reference from :func:`spec_reference`, or ``None`` with ``spec_document``.
        exchanges: Canonical exchanges.
        profile: One of :data:`PROFILES`.
        mode: One of :data:`MODES`.
        ignore: Rules from :func:`parse_ignore_rules`, or ``None``.
        base_path: ``--base-path``, or ``None``.
        spec_document: ``--spec FILE`` read by
            :func:`apiome_cli.contract_local_spec.read_local_document` (SCT-5.7), sent instead of
            ``spec``.
        payloads: Payload documents to check against schemas of the spec (SCT-9.7). Without exchanges
            they are the whole request.

    Returns:
        The JSON body; optional fields are left out when not given.
    """
    body: Dict[str, Any] = (
        {"spec_document": dict(spec_document)} if spec_document is not None else {"spec": spec}
    )
    if exchanges or not payloads:
        body["exchanges"] = build_document(exchanges)
    if payloads:
        body["payloads"] = [dict(payload) for payload in payloads]
    body.update({"profile": profile, "mode": mode})
    if ignore:
        body["ignore"] = list(ignore)
    if base_path:
        body["base_path"] = base_path
    return body


# ------------------------------------------------------------------------------------------- report


def exit_code_for_report(report: Mapping[str, Any], *, fail_on_unchecked: bool) -> int:
    """Pick the exit code for a report.

    Args:
        report: The route's JSON report.
        fail_on_unchecked: ``--fail-on-unchecked``.

    Returns:
        :data:`EXIT_CONTRACT_FAILED` (9) when any exchange failed; otherwise
        :data:`EXIT_CONTRACT_UNCHECKED` (8) when any was unchecked and ``fail_on_unchecked``;
        otherwise :data:`EXIT_SUCCESS`.
    """
    counts = _verdict_counts(report)
    if counts["failed"] or report.get("verdict") == "failed":
        return EXIT_CONTRACT_FAILED
    if fail_on_unchecked and (counts["unchecked"] or report.get("verdict") == "unchecked"):
        return EXIT_CONTRACT_UNCHECKED
    return EXIT_SUCCESS


def _verdict_counts(report: Mapping[str, Any]) -> Dict[str, int]:
    """Counts by verdict, from the summary or, failing that, from the exchanges."""
    summary = report.get("summary") or {}
    by_verdict = summary.get("byVerdict") if isinstance(summary, Mapping) else None
    if isinstance(by_verdict, Mapping):
        return {verdict: int(by_verdict.get(verdict) or 0) for verdict in _VERDICTS}
    counts = {verdict: 0 for verdict in _VERDICTS}
    for exchange in report.get("exchanges") or []:
        verdict = exchange.get("verdict")
        if verdict in counts:
            counts[verdict] += 1
    return counts


def _short(value: Any, limit: int = 80) -> str:
    """A value as one short line: strings quoted, long text cut with an ellipsis."""
    text = f'"{value}"' if isinstance(value, str) else str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_finding(finding: Mapping[str, Any]) -> str:
    """One finding as *expected … but got … at …*, or its message when it states no expectation.

    Args:
        finding: A finding of the report.

    Returns:
        ``expected integer but got "two" at /response/body/json/id``, or the message followed by
        ``at <pointer>``.
    """
    pointer = finding.get("exchangePointer")
    where = f" at {pointer}" if pointer else ""
    if "expected" in finding:
        expected = finding["expected"]
        # The expectation is a description (``integer``), not a value, so it is not quoted; any
        # keyword but ``type`` is named, since ``expected 1`` alone does not say 1 of what.
        text = " ".join(str(expected).split()) if isinstance(expected, str) else _short(expected)
        keyword = finding.get("keyword")
        if keyword and keyword != "type":
            text = f"{keyword} {text}"
        got = f" but got {_short(finding['actual'])}" if "actual" in finding else ""
        return f"expected {text}{got}{where}"
    return f"{finding.get('message') or finding.get('code')}{where}"


def _operation_label(exchange: Mapping[str, Any]) -> str:
    """``GET /pets/{petId} (getPet)``, ``schema Order`` for a schema case, or ``unresolved (no-path)``."""
    if exchange.get("kind") == "schema":
        target = exchange.get("target") or {}
        return f"schema {target.get('name') or target.get('pointer') or '?'}"
    resolution = exchange.get("resolution") or {}
    operation = resolution.get("operation") or {}
    if operation.get("method") and operation.get("path"):
        label = f"{operation['method']} {operation['path']}"
        if operation.get("operationId"):
            label += f" ({operation['operationId']})"
        return label
    outcome = resolution.get("outcome")
    return f"unresolved ({outcome})" if outcome else "unresolved"


def _exchange_lines(exchange: Mapping[str, Any]) -> List[str]:
    """The block of one exchange: a heading row, then one row per finding or unchecked part."""
    number = int(exchange.get("index") or 0) + 1
    verdict = str(exchange.get("verdict") or "?")
    request = exchange.get("request") or {}
    target = " ".join(str(part) for part in (request.get("method"), request.get("target")) if part)
    name = exchange.get("name") or target or "(response only)"
    lines = [f"[{verdict}] #{number} {name}"]
    route = f"{target} → " if target and name != target else ""
    lines.append(f"    {route}{_operation_label(exchange)}")
    rows: List[Tuple[str, str, str]] = []
    for finding in exchange.get("findings") or []:
        severity = "ignored" if finding.get("ignored") else str(finding.get("severity") or "")
        rows.append((severity, str(finding.get("code") or ""), format_finding(finding)))
    for part in exchange.get("unchecked") or []:
        pointer = part.get("exchangePointer")
        reason = str(part.get("reason") or "")
        rows.append(("unchecked", str(part.get("part") or ""), f"{reason} at {pointer}" if pointer else reason))
    if rows:
        width_severity = max(len(row[0]) for row in rows)
        width_code = max(len(row[1]) for row in rows)
        for severity, code, text in rows:
            lines.append(f"    {severity.ljust(width_severity)}  {code.ljust(width_code)}  {text}")
    reason = exchange.get("reason")
    if reason and (verdict != "passed" or exchange.get("expect") == "invalid"):
        lines.append(f"    {reason}")
    return lines


def render_report_text(report: Mapping[str, Any]) -> str:
    """The human-readable report: a heading, one block per exchange, a summary and coverage.

    Args:
        report: The route's JSON report (``apiome.contract.check-report/v1``).

    Returns:
        The text, newline-terminated.
    """
    spec = report.get("spec") or {}
    version = spec.get("versionLabel")
    heading = f"Contract check against {spec.get('ref') or '?'}"
    if version:
        heading += f" (version {version})"
    lines = [
        f"{heading}: {report.get('verdict') or '?'}",
        f"Profile {report.get('profile') or '?'} · {report.get('mode') or '?'} reading",
        "",
    ]
    for exchange in report.get("exchanges") or []:
        lines.extend(_exchange_lines(exchange))
        lines.append("")
    counts = _verdict_counts(report)
    lines.append("Summary: " + " · ".join(f"{counts[verdict]} {verdict}" for verdict in _VERDICTS))
    coverage = report.get("coverage") or {}
    if coverage.get("total"):
        ratio = float(coverage.get("ratio") or 0)
        lines.append(
            f"Coverage: {coverage.get('touched', 0)} of {coverage['total']} operations ({round(ratio * 100)}%)"
        )
    for rule in report.get("expiredIgnores") or []:
        lines.append(
            f"Expired ignore rule {rule.get('rule')} ({rule.get('code') or 'any code'}, "
            f"expired {rule.get('expires')}): {rule.get('reason')}"
        )
    return "\n".join(lines) + "\n"


def refusal_message(response: Any) -> str:
    """One line (or a few) for a refused check: ``[code] message`` and where in the input.

    The route answers ``{"detail": {"code", "message", …}}``; anything else falls back to the
    status and the body text.

    Args:
        response: The non-2xx response (an ``httpx.Response``).

    Returns:
        The message for stderr.
    """
    try:
        payload = response.json()
    except ValueError:
        payload = None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        line = f"HTTP {response.status_code} [{detail.get('code') or 'error'}] {detail.get('message') or ''}".rstrip()
        where = [f"{key} {detail[key]}" for key in ("reason", "index", "line", "location") if detail.get(key) is not None]
        return line + (f"\n  {', '.join(where)}" if where else "")
    if isinstance(detail, str):
        return f"HTTP {response.status_code}: {detail}"
    return f"HTTP {response.status_code}: {response.text.strip() or response.reason_phrase}"


#: HTTP statuses that mean "the check could not run" (exit 1) rather than "the request was wrong"
#: (exit 2): a batch over the size or time budget, the rate limit, and any server error.
_COULD_NOT_RUN = frozenset({413, 429})


def exit_code_for_refusal(status: int) -> int:
    """The exit code of a refused request.

    Args:
        status: The HTTP status.

    Returns:
        ``1`` when the check could not run (413, 429, 5xx), ``2`` for any other refusal (a bad
        reference, an unreadable input, a rejected credential).
    """
    return EXIT_ERROR if status in _COULD_NOT_RUN or status >= 500 else EXIT_USAGE
