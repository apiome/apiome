"""HTTP contract runner — ECA-2.1 (#4732).

Takes a compiled ECA-1.1 suite and an ECA-1.2 resolved target, executes each case against the
target with the target's policy bounds, validates status codes and response schemas, and returns
the ECA-1.3 operation records a caller persists as evidence.

Guarantees
----------
* **Bounded.** Concurrency and per-case timeouts come from the target policy, not the caller.
* **Honest about retries.** ``retry_attempts`` applies only to *transport* failures
  (connect/timeout/network). A status or schema mismatch is never retried — a flaky pass must
  not mask a real incompatibility.
* **Secret-free evidence.** Auth material is applied to the request and never written into
  failure messages beyond what :mod:`app.verification_evidence` already redacts.
* **Read-only by default.** Mutating methods are skipped unless the target policy allows them.
* **Every schema violation is located.** A failed response-schema check records one assertion per
  :class:`~app.schema_instance_validation.InstanceFinding`, carrying the JSON Pointer into the
  response body, so a drift report can say *where* the deployment disagreed with the contract
  rather than only that it did (CTG-4.3, #4489).
* **GraphQL is judged by its envelope (XPC-1.2, #5730).** A ``graphql`` case is posted to the
  target URL itself, not joined onto it. A success case passes only with ``errors`` absent and
  ``data`` satisfying the selection's schema (pointers are into ``data``); a negative case passes
  only with a non-empty ``errors`` array. A mutation is held back by the mutating-method gate
  exactly as a ``POST`` is; a query, although also sent as ``POST``, is not.
* **gRPC-family suites run over the target's transport (XPC-3.2, #5742).** A ``grpc`` case is
  executed by :mod:`app.contract_runner_rpc` — over Connect (JSON through this module's httpx
  client) for a ``connect`` target, over a native ``grpcio`` channel for a ``grpc`` one — and
  judged by its status code, then by its decoded message. A method is mutating unless it declares
  ``idempotency_level = NO_SIDE_EFFECTS``.

* **A pact case is judged by the pact (PFX-3.2, #6932).** A case compiled from a pact interaction
  carries no response schema; after its status matches, its headers and body are compared with the
  response the consumer recorded, under the pact's matching rules
  (:func:`app.pact_value_match.match_response`). Each mismatch is one assertion naming the field
  (a JSON Pointer into the body, or the header), the rule that failed and both values.

This module is pure relative to the platform store: it takes a manifest, a resolved target, an
httpx client (or builds one), and optional auth headers. Compiling, resolving, and recording
live in :mod:`app.contract_runner_service`.

A caller that needs finer control than "run every case" passes ``decisions`` to :func:`run_suite`
— a per-case :class:`CaseDecision` that can skip a case with its own reason code or substitute a
different request for it. Omitting the argument is exactly the ECA-2.1 behaviour; the provider
verification layer (CTG-4.3) uses it to hold mutating cases back until a tenant supplies a fixture.

A caller that must do something around each request passes ``hooks`` (:class:`CaseHooks`): the
pact verifier uses it to put the provider into the state an interaction assumes. A run with hooks
executes its cases one at a time, because a state set up for one case must not leak into another.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urljoin

import httpx

from .contract_protocols import PROTOCOL_GRAPHQL, PROTOCOL_GRPC
from .contract_suite import (
    OUTCOME_CLIENT_ERROR,
    OUTCOME_SUCCESS,
    ContractCase,
    ContractSuiteManifest,
    PactResponseExpectation,
)
from .pact_value_match import PART_HEADER, Mismatch, match_response
from .schema_instance_validation import validate_json_instance
from .ssrf_guard import build_guarded_client
from .verification_evidence import (
    ASSERTION_KIND_CUSTOM,
    ASSERTION_KIND_HEADER,
    ASSERTION_KIND_RESPONSE_SCHEMA,
    ASSERTION_KIND_STATUS_CODE,
    ASSERTION_OUTCOME_FAILED,
    ASSERTION_OUTCOME_PASSED,
    ASSERTION_OUTCOME_SKIPPED,
    OPERATION_OUTCOME_ERRORED,
    OPERATION_OUTCOME_FAILED,
    OPERATION_OUTCOME_PASSED,
    OPERATION_OUTCOME_SKIPPED,
    AssertionInput,
    OperationResultInput,
)
from .verification_target import (
    AUTH_KIND_ENV,
    AUTH_KIND_NONE,
    AUTH_KIND_SECRET,
    AUTH_KIND_STORED,
    AUTH_SCHEME_BASIC,
    AUTH_SCHEME_BEARER,
    AUTH_SCHEME_HEADER,
    NETWORK_CLASS_PRIVATE,
    ResolvedTarget,
    TargetAuthReference,
    VerificationPolicy,
)

logger = logging.getLogger(__name__)

__all__ = [
    "FAILURE_AUTH_UNAVAILABLE",
    "FAILURE_CASE_HOOK_FAILED",
    "FAILURE_GRAPHQL_ENVELOPE_INVALID",
    "FAILURE_GRAPHQL_ERRORS_MISSING",
    "FAILURE_GRAPHQL_ERRORS_PRESENT",
    "FAILURE_MUTATING_METHOD_BLOCKED",
    "FAILURE_PACT_BODY_MISMATCH",
    "FAILURE_PACT_HEADER_MISMATCH",
    "pact_graphql_envelope",
    "pact_mismatch_assertions",
    "FAILURE_RESPONSE_SCHEMA_MISMATCH",
    "FAILURE_STATUS_MISMATCH",
    "FAILURE_TIMEOUT",
    "FAILURE_TRANSPORT_ERROR",
    "MUTATING_METHODS",
    "RUNNER_NAME",
    "RUNNER_VERSION",
    "SAFE_METHODS",
    "SCHEMA_FINDING_LIMIT",
    "AuthResolutionError",
    "CaseDecision",
    "CaseHooks",
    "SuiteRunResult",
    "is_mutating_case",
    "materialize_auth_headers",
    "run_suite",
    "skipped_operation",
    "status_code_matches",
]

RUNNER_NAME = "apiome-contract-runner"
RUNNER_VERSION = "1"

FAILURE_STATUS_MISMATCH = "status-mismatch"
FAILURE_RESPONSE_SCHEMA_MISMATCH = "response-schema-mismatch"
FAILURE_TRANSPORT_ERROR = "transport-error"
FAILURE_TIMEOUT = "timeout"
FAILURE_AUTH_UNAVAILABLE = "auth-unavailable"
FAILURE_MUTATING_METHOD_BLOCKED = "mutating-method-blocked"
#: A GraphQL success case was answered with an ``errors`` array.
FAILURE_GRAPHQL_ERRORS_PRESENT = "graphql-errors-present"
#: A GraphQL negative case was answered without the ``errors`` it must carry.
FAILURE_GRAPHQL_ERRORS_MISSING = "graphql-errors-missing"
#: A GraphQL case was answered with something that is not a JSON object.
FAILURE_GRAPHQL_ENVELOPE_INVALID = "graphql-envelope-invalid"

#: A pact case's response carries a header that is missing or does not match the pact.
FAILURE_PACT_HEADER_MISMATCH = "pact-header-mismatch"
#: A pact case's response body does not match the pact under its matching rules.
FAILURE_PACT_BODY_MISMATCH = "pact-body-mismatch"
#: A :class:`CaseHooks` ``before`` hook raised, so the case was not sent.
FAILURE_CASE_HOOK_FAILED = "case-hook-failed"

#: ``Accept`` sent with every GraphQL case: the GraphQL-over-HTTP media type, then plain JSON.
GRAPHQL_ACCEPT = "application/graphql-response+json, application/json"

#: Methods that a contract run may exercise against a live deployment without changing it. A
#: verification that only sends these is safe to point at production.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: Methods that can change the target's state. Never executed unless something explicitly says so
#: — the ECA-1.2 target policy, and (CTG-4.3) a per-run opt-in carrying a fixture.
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Cap on the per-violation assertions a single failed response-schema check records. A response
#: that disagrees with its schema in a hundred places is one drift, not a hundred reports, and
#: evidence rows are storage.
SCHEMA_FINDING_LIMIT = 20

#: Bounds matching :mod:`app.verification_evidence`'s own field limits. The evidence models apply
#: their length *constraints* before their redacting validators run, so an over-long value would be
#: refused outright rather than trimmed. A schema violation deep in a large response body can
#: produce exactly that — a 50-level JSON Pointer, or a rendered value the size of the payload — so
#: everything written into an assertion is bounded here first. A drift report that crashed on the
#: pathological response would be worse than one that trims it and says so.
_SUBJECT_LIMIT = 500
_FIELD_LIMIT = 1000
_MESSAGE_LIMIT = 2000


def _bounded(text: Optional[str], limit: int) -> Optional[str]:
    """Trim ``text`` to ``limit`` characters, marking it when anything was cut.

    Args:
        text: The value to bound; ``None`` passes through.
        limit: Maximum length of the result, inclusive of the ellipsis.

    Returns:
        The text, trimmed and suffixed with ``…`` when it did not fit.
    """
    if text is None or len(text) <= limit:
        return text
    return text[: limit - 1] + "\u2026"


class AuthResolutionError(RuntimeError):
    """The target's credential reference could not be turned into request headers.

    Raised before any case runs when ``auth.kind`` is ``env`` or ``stored`` and the secret is
    missing or unusable. The message is secret-free.
    """


@dataclass(frozen=True)
class CaseDecision:
    """What a caller wants done with one compiled case, ahead of execution.

    :func:`run_suite` executes every case by default. A caller that must narrow or reshape the
    run supplies one of these per case id instead of reimplementing the runner: the provider
    verification layer (CTG-4.3) uses it to hold a mutating case back until a tenant supplies a
    fixture, and to substitute that fixture's request for the compiled one.

    A decision can only make a run **narrower or more specific**, never wider: it cannot lift the
    target policy's own mutating-method gate, which is re-checked for every case that runs.

    Attributes:
        run: Whether to execute the case at all. ``False`` records it as ``skipped``.
        skip_code: Stable failure code for a skipped case. Required when ``run`` is ``False`` —
            evidence refuses a non-passing case that does not say why.
        skip_message: Human explanation for the skip.
        case: A replacement case to execute instead of the compiled one. ``None`` executes the
            case as compiled. The replacement keeps the compiled case's identity (its ``case_id``
            and ``operation_key``), so evidence still traces back to the suite.
    """

    run: bool = True
    skip_code: Optional[str] = None
    skip_message: Optional[str] = None
    case: Optional[ContractCase] = None


@dataclass(frozen=True)
class CaseHooks:
    """What a caller wants done around each case that is sent.

    Hooks exist for work that must surround one request: the pact verifier (PFX-3.2) sets up the
    provider state an interaction assumes before the request, and tears it down after. A run with
    hooks executes one case at a time, whatever the target's ``max_concurrency``.

    Attributes:
        before: Called with the case about to be sent (after any :class:`CaseDecision`
            substitution). Returning a decision with ``run=False`` records the case as ``skipped``
            with that decision's code and message instead of sending it; ``None`` sends it. A hook
            that raises skips the case with ``case-hook-failed``. It cannot widen anything: the
            target policy's mutating-method gate is still checked afterwards.
        after: Called with the case and its evidence record once the case has been sent (not for
            a case ``before`` held back). An exception is logged and otherwise ignored — the
            observation has already been made.
    """

    before: Optional[Callable[[ContractCase], Optional[CaseDecision]]] = None
    after: Optional[Callable[[ContractCase, OperationResultInput], None]] = None


def skipped_operation(
    case: ContractCase, *, code: str, message: str, started_at: Optional[datetime] = None
) -> OperationResultInput:
    """Build the evidence record for a case that was deliberately not executed.

    Args:
        case: The compiled case that was held back.
        code: Stable failure code saying why (``mutating-method-blocked``, …).
        message: Human explanation.
        started_at: When the decision was taken; defaults to now.

    Returns:
        A ``skipped`` :class:`OperationResultInput` with no assertions — nothing was observed, so
        nothing is asserted.
    """
    moment = started_at or datetime.now(timezone.utc)
    return OperationResultInput(
        case_id=case.case_id,
        operation_key=case.operation_key,
        operation_name=case.operation_name,
        case_source=case.source,
        http_method=case.request.method.upper(),
        http_path=case.request.path,
        outcome=OPERATION_OUTCOME_SKIPPED,
        failure_code=code,
        failure_message=message,
        expected_status=_expected_status_label(case.expect.status_codes),
        started_at=moment,
        finished_at=moment,
        duration_ms=0,
        attempts=1,
        assertions=[],
    )


class SuiteRunResult:
    """What :func:`run_suite` returns — timing plus one operation record per case.

    Attributes:
        started_at: When the run began (UTC).
        finished_at: When the run finished (UTC).
        operations: Per-case evidence inputs, in suite case order.
    """

    __slots__ = ("started_at", "finished_at", "operations")

    def __init__(
        self,
        *,
        started_at: datetime,
        finished_at: datetime,
        operations: List[OperationResultInput],
    ) -> None:
        self.started_at = started_at
        self.finished_at = finished_at
        self.operations = operations


def status_code_matches(actual: int, expected_tokens: Sequence[str]) -> bool:
    """Return whether ``actual`` satisfies any of the contract's status tokens.

    Tokens are either exact codes (``"200"``) or class wildcards (``"2XX"``, ``"4XX"``).

    Args:
        actual: The HTTP status the implementation returned.
        expected_tokens: Tokens from ``ContractCaseExpectation.status_codes``.

    Returns:
        ``True`` when at least one token matches.
    """
    for token in expected_tokens:
        text = (token or "").strip().upper()
        if not text:
            continue
        if text.endswith("XX") and len(text) == 3 and text[0].isdigit():
            if actual // 100 == int(text[0]):
                return True
            continue
        try:
            if actual == int(text):
                return True
        except ValueError:
            continue
    return False


def materialize_auth_headers(
    auth: TargetAuthReference,
    *,
    environ: Optional[Mapping[str, str]] = None,
    stored_headers: Optional[Mapping[str, str]] = None,
    secret_value: Optional[str] = None,
) -> Dict[str, str]:
    """Turn a secret-free auth reference into request headers.

    Args:
        auth: The target's credential reference.
        environ: Environment map for ``kind=env`` (defaults to ``os.environ``).
        stored_headers: Already-unsealed headers for ``kind=stored`` (the service loads them
            via the credential vault; this module never opens ciphertext).
        secret_value: The already-opened workspace secret for ``kind=secret`` (PFX-6.5;
            :func:`app.target_credentials.target_auth_headers` opens it), presented with
            ``auth.scheme`` exactly as an ``env`` value is.

    Returns:
        Headers to attach to every case request — empty for ``kind=none``.

    Raises:
        AuthResolutionError: When a required secret is missing or the reference is unusable.
    """
    if auth.kind == AUTH_KIND_NONE:
        return {}

    if auth.kind == AUTH_KIND_STORED:
        if not stored_headers:
            raise AuthResolutionError(
                "stored credential could not be resolved for this target; "
                "check the vault reference and encryption keys"
            )
        return dict(stored_headers)

    if auth.kind == AUTH_KIND_SECRET:
        if not secret_value:
            raise AuthResolutionError(
                f"workspace secret {auth.ref!r} could not be resolved for this target; "
                "check that it exists and the encryption keys"
            )
        value = secret_value
    elif auth.kind != AUTH_KIND_ENV:
        raise AuthResolutionError(f"unsupported auth.kind {auth.kind!r}")
    else:
        env = environ if environ is not None else os.environ
        ref = (auth.ref or "").strip()
        if not ref:
            raise AuthResolutionError("env auth reference has no variable name")
        value = env.get(ref)
        if value is None or not str(value).strip():
            raise AuthResolutionError(
                f"environment variable {ref!r} is unset or empty; the runner cannot authorize"
            )

    scheme = (auth.scheme or "").strip().lower()
    if scheme == AUTH_SCHEME_BEARER:
        return {"Authorization": f"Bearer {value}"}
    if scheme == AUTH_SCHEME_HEADER:
        name = (auth.header_name or "").strip()
        if not name:
            raise AuthResolutionError("header auth requires auth.header_name")
        return {name: value}
    if scheme == AUTH_SCHEME_BASIC:
        token = value
        if ":" in value and not value.strip().endswith("="):
            token = base64.b64encode(value.encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}"}
    raise AuthResolutionError(f"unsupported auth.scheme {scheme!r}")


def is_mutating_case(case: ContractCase) -> bool:
    """Return whether executing a case can change the target's state.

    An HTTP case is mutating when its method is. A GraphQL case is always sent as ``POST``, so
    the verb says nothing; its operation type does — a ``mutation`` is mutating, a ``query`` is
    not. A gRPC-family case is mutating unless its method declares ``idempotency_level =
    NO_SIDE_EFFECTS``: protobuf's default (``IDEMPOTENCY_UNKNOWN``) promises nothing, and an
    ``IDEMPOTENT`` method may still write. A pact case replaying a GraphQL-over-HTTP interaction
    (PFX-3.7) carries its operation too and is gated by it the same way.

    Args:
        case: The compiled case.

    Returns:
        ``True`` when the mutating-method gate applies to the case.
    """
    if case.graphql is not None:
        return case.graphql.operation_type == "mutation"
    if case.protocol == PROTOCOL_GRPC and case.rpc is not None:
        return case.rpc.idempotency_level != "no_side_effects"
    return case.request.method.upper() in MUTATING_METHODS


def _join_url(base_url: str, path: str) -> str:
    """Join a target base URL with a case's resolved path."""
    base = base_url if base_url.endswith("/") else base_url + "/"
    rel = path[1:] if path.startswith("/") else path
    return urljoin(base, rel)


def _expected_status_label(tokens: Sequence[str]) -> Optional[str]:
    """Compact expected-status string that fits evidence field bounds."""
    if not tokens:
        return None
    joined = ",".join(tokens)
    return joined[:20]


def _query_and_headers(
    case: ContractCase,
) -> Tuple[List[Tuple[str, str]], Dict[str, str]]:
    """Split case parameters into query pairs and request headers."""
    query: List[Tuple[str, str]] = []
    headers: Dict[str, str] = {}
    for param in case.request.parameters:
        location = (param.location or "").strip().lower()
        if location == "query":
            query.append((param.name, param.value))
        elif location == "header":
            headers[param.name] = param.value
    return query, headers


def _build_request(
    case: ContractCase,
    *,
    base_url: str,
    auth_headers: Mapping[str, str],
) -> httpx.Request:
    """Build the outbound httpx request for one case.

    A GraphQL case is posted to the target URL as declared — the endpoint *is* the target — so
    its recorded ``/`` path is never joined onto it.
    """
    graphql = case.protocol == PROTOCOL_GRAPHQL
    url = base_url if graphql else _join_url(base_url, case.request.path)
    query, headers = _query_and_headers(case)
    headers = {**headers, **auth_headers}
    if graphql:
        headers.setdefault("Accept", GRAPHQL_ACCEPT)
    content: Optional[bytes] = None
    if case.request.has_body:
        media = case.request.media_type or "application/json"
        headers.setdefault("Content-Type", media)
        if isinstance(case.request.body, (dict, list)):
            content = json.dumps(case.request.body, separators=(",", ":"), ensure_ascii=False).encode(
                "utf-8"
            )
        elif isinstance(case.request.body, (bytes, bytearray)):
            # A body that is not text (a contract case stored as base64, SCT-8.4) is sent as it is.
            content = bytes(case.request.body)
        elif case.request.body is None:
            content = b"null"
        elif isinstance(case.request.body, str):
            content = case.request.body.encode("utf-8")
        else:
            content = json.dumps(case.request.body, separators=(",", ":"), ensure_ascii=False).encode(
                "utf-8"
            )
    return httpx.Request(
        case.request.method.upper(),
        url,
        params=query or None,
        headers=headers,
        content=content,
    )


def _assert_status(case: ContractCase, actual: int) -> AssertionInput:
    """Build the status_code assertion for a case."""
    expected = list(case.expect.status_codes)
    matched = status_code_matches(actual, expected)
    return AssertionInput(
        kind=ASSERTION_KIND_STATUS_CODE,
        outcome=ASSERTION_OUTCOME_PASSED if matched else ASSERTION_OUTCOME_FAILED,
        subject="status",
        expected=",".join(expected) if expected else None,
        actual=str(actual),
        code=None if matched else FAILURE_STATUS_MISMATCH,
        message=None if matched else f"expected status in [{', '.join(expected)}], got {actual}",
    )


def _render(value: Any) -> Optional[str]:
    """Render a finding's ``expected``/``actual`` for an evidence text column.

    Args:
        value: Whatever the validator reported — a scalar, a list, or a mapping.

    Returns:
        A compact string, or ``None`` when the validator reported nothing.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return str(value)


def _violation_assertions(findings: Sequence[Any]) -> List[AssertionInput]:
    """Turn located schema violations into one assertion each.

    This is what makes drift *addressable*: ``subject`` carries the RFC 6901 JSON Pointer into
    the response body, so a report can say "``/items/0/price`` should be a number and was a
    string" instead of only "the body does not satisfy the schema".

    Args:
        findings: :class:`~app.schema_instance_validation.InstanceFinding` values, already
            ordered by the validator.

    Returns:
        At most :data:`SCHEMA_FINDING_LIMIT` assertions, in finding order.
    """
    assertions: List[AssertionInput] = []
    for finding in list(findings)[:SCHEMA_FINDING_LIMIT]:
        pointer = finding.pointer or "/"
        assertions.append(
            AssertionInput(
                kind=ASSERTION_KIND_RESPONSE_SCHEMA,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject=_bounded(pointer, _SUBJECT_LIMIT),
                expected=_bounded(_render(finding.expected), _FIELD_LIMIT),
                actual=_bounded(_render(finding.actual), _FIELD_LIMIT),
                code=FAILURE_RESPONSE_SCHEMA_MISMATCH,
                message=_bounded(f"{finding.keyword}: {finding.message}", _MESSAGE_LIMIT),
            )
        )
    return assertions


def _response_schema_assertions(
    case: ContractCase,
    *,
    schemas: Mapping[str, Dict[str, Any]],
    body: Any,
) -> List[AssertionInput]:
    """Validate the response body against the case's response schema, when declared.

    The first assertion is always the headline verdict on the schema as a whole (its ``subject``
    is the schema id). When the body fails, it is followed by one assertion per located
    violation, whose ``subject`` is the JSON Pointer into the body — that is what CTG-4.3's
    drift report reads.

    Args:
        case: The case whose response is being judged.
        schemas: The manifest's schema map.
        body: The parsed response body.

    Returns:
        The assertions to record, in order. Empty when the contract declares no response schema.
    """
    schema_id = case.expect.response_schema_id
    if not schema_id:
        return []
    # Negative cases expect a client error; schema of a success response does not apply.
    if case.expect.outcome == OUTCOME_CLIENT_ERROR:
        return [
            AssertionInput(
                kind=ASSERTION_KIND_RESPONSE_SCHEMA,
                outcome=ASSERTION_OUTCOME_SKIPPED,
                subject=schema_id,
                expected="success response schema",
                actual="skipped for client_error expectation",
            )
        ]
    schema = schemas.get(schema_id)
    if schema is None:
        return [
            AssertionInput(
                kind=ASSERTION_KIND_RESPONSE_SCHEMA,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject=schema_id,
                expected=schema_id,
                actual="schema missing from suite",
                code=FAILURE_RESPONSE_SCHEMA_MISMATCH,
                message=f"suite has no schema for id {schema_id!r}",
            )
        ]
    result = validate_json_instance(schema, body)
    if result.valid is True:
        return [
            AssertionInput(
                kind=ASSERTION_KIND_RESPONSE_SCHEMA,
                outcome=ASSERTION_OUTCOME_PASSED,
                subject=schema_id,
                expected=schema_id,
                actual="conforming",
            )
        ]
    finding = next(iter(result.findings), None)
    if finding is not None:
        detail = finding.message
    elif result.diagnostics:
        detail = result.diagnostics[0].message
    else:
        detail = "response body does not satisfy schema"
    headline = AssertionInput(
        kind=ASSERTION_KIND_RESPONSE_SCHEMA,
        outcome=ASSERTION_OUTCOME_FAILED,
        subject=_bounded(schema_id, _SUBJECT_LIMIT),
        expected=_bounded(schema_id, _FIELD_LIMIT),
        actual=_bounded(detail, _FIELD_LIMIT),
        code=FAILURE_RESPONSE_SCHEMA_MISMATCH,
        message=_bounded(detail, _MESSAGE_LIMIT),
    )
    return [headline, *_violation_assertions(result.findings)]


def _graphql_assertions(
    case: ContractCase,
    *,
    schemas: Mapping[str, Dict[str, Any]],
    body: Any,
) -> List[AssertionInput]:
    """Judge a GraphQL response envelope.

    A negative case passes on a non-empty ``errors`` array and nothing else is checked: a server
    that refused the operation owes no ``data``. A success case fails on any ``errors`` entry,
    then has its ``data`` validated against the selection's schema — so a violation's pointer is
    into ``data`` (``/user/email``).

    Args:
        case: The GraphQL case whose response is being judged.
        schemas: The manifest's schema map.
        body: The parsed response body.

    Returns:
        The assertions to record, in order — the first failed one decides the case.
    """
    if not isinstance(body, dict):
        return [
            AssertionInput(
                kind=ASSERTION_KIND_CUSTOM,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject="envelope",
                expected="a GraphQL response object",
                actual=_bounded(_render(type(body).__name__), _FIELD_LIMIT),
                code=FAILURE_GRAPHQL_ENVELOPE_INVALID,
                message="the response body is not a JSON object, so it is not a GraphQL response",
            )
        ]

    errors = body.get("errors")
    has_errors = isinstance(errors, list) and len(errors) > 0
    if case.expect.outcome == OUTCOME_CLIENT_ERROR:
        if has_errors:
            return [
                AssertionInput(
                    kind=ASSERTION_KIND_CUSTOM,
                    outcome=ASSERTION_OUTCOME_PASSED,
                    subject="errors",
                    expected="non-empty errors[]",
                    actual=f"{len(errors)} error(s)",
                )
            ]
        return [
            AssertionInput(
                kind=ASSERTION_KIND_CUSTOM,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject="errors",
                expected="non-empty errors[]",
                actual="no errors",
                code=FAILURE_GRAPHQL_ERRORS_MISSING,
                message=(
                    "the server accepted an operation the schema forbids; a conforming server "
                    "answers it with a non-empty errors array"
                ),
            )
        ]

    if errors is not None:
        first = errors[0] if has_errors else errors
        detail = first.get("message") if isinstance(first, dict) else _render(first)
        return [
            AssertionInput(
                kind=ASSERTION_KIND_CUSTOM,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject="errors",
                expected="errors absent",
                actual=_bounded(_render(detail), _FIELD_LIMIT),
                code=FAILURE_GRAPHQL_ERRORS_PRESENT,
                message=_bounded(f"the server answered with errors: {detail}", _MESSAGE_LIMIT),
            )
        ]
    passed = AssertionInput(
        kind=ASSERTION_KIND_CUSTOM,
        outcome=ASSERTION_OUTCOME_PASSED,
        subject="errors",
        expected="errors absent",
        actual="errors absent",
    )
    return [passed, *_response_schema_assertions(case, schemas=schemas, body=body.get("data"))]


def _pact_assertions(case: ContractCase, response: httpx.Response) -> List[AssertionInput]:
    """Judge a pact case's response against the response the consumer recorded.

    Args:
        case: A case compiled from a pact interaction (``case.pact`` is set).
        response: The provider's response, whose status already matched.

    Returns:
        One failed assertion per mismatch — its ``subject`` the header name or the JSON Pointer
        into the body (``$`` for the whole body), its ``message`` naming the rule — or, when
        everything matches, one passed assertion for the headers and one for the body the pact
        records. Empty when the pact records neither.
    """
    assert case.pact is not None
    expectation = case.pact.response
    if case.graphql is not None:
        envelope = pact_graphql_envelope(case, _parse_json_body(response))
        if envelope is not None:
            return [envelope]
    mismatches = match_response(expectation, headers=dict(response.headers), content=response.content)
    return pact_mismatch_assertions(expectation, mismatches)


def pact_graphql_envelope(case: ContractCase, body: Any) -> Optional[AssertionInput]:
    """Check the GraphQL envelope of a pact case replaying a GraphQL operation (PFX-3.7).

    A GraphQL server answers a failed operation with ``200`` and an ``errors`` array, and a pact
    body match lets members the consumer did not record through — so a reply carrying ``errors``
    the consumer never expected is failed here, before the body is compared.

    Args:
        case: A pact case with ``case.graphql`` set.
        body: The parsed response body.

    Returns:
        A failed ``graphql-errors-present`` assertion, or ``None`` when the consumer recorded
        ``errors`` itself (the matching rules then judge them) or the reply carries none.
    """
    assert case.pact is not None
    recorded = case.pact.response.body
    if isinstance(recorded, dict) and "errors" in recorded:
        return None
    errors = body.get("errors") if isinstance(body, dict) else None
    if not isinstance(errors, list) or not errors:
        return None
    first = errors[0]
    detail = first.get("message") if isinstance(first, dict) else _render(first)
    return AssertionInput(
        kind=ASSERTION_KIND_CUSTOM,
        outcome=ASSERTION_OUTCOME_FAILED,
        subject="/errors",
        expected="errors absent",
        actual=_bounded(_render(detail), _FIELD_LIMIT),
        code=FAILURE_GRAPHQL_ERRORS_PRESENT,
        message=_bounded(
            f"the server answered the GraphQL operation with errors the pact does not record: {detail}",
            _MESSAGE_LIMIT,
        ),
    )


def pact_mismatch_assertions(
    expectation: PactResponseExpectation, mismatches: Sequence[Mismatch]
) -> List[AssertionInput]:
    """Record a pact comparison as assertions — shared by the HTTP and the RPC runner.

    Args:
        expectation: The response the pact expects.
        mismatches: What :mod:`app.pact_value_match` found.

    Returns:
        One failed assertion per mismatch, or the passed headers / body assertions.
    """
    if mismatches:
        return [
            AssertionInput(
                kind=ASSERTION_KIND_HEADER if item.part == PART_HEADER else ASSERTION_KIND_CUSTOM,
                outcome=ASSERTION_OUTCOME_FAILED,
                subject=_bounded(item.path if item.part == PART_HEADER else item.pointer or "$", _SUBJECT_LIMIT),
                expected=_bounded(item.expected, _FIELD_LIMIT),
                actual=_bounded(item.actual, _FIELD_LIMIT),
                code=FAILURE_PACT_HEADER_MISMATCH if item.part == PART_HEADER else FAILURE_PACT_BODY_MISMATCH,
                message=_bounded(item.message, _MESSAGE_LIMIT),
            )
            for item in mismatches
        ]
    passed: List[AssertionInput] = []
    if expectation.headers:
        passed.append(
            AssertionInput(
                kind=ASSERTION_KIND_HEADER,
                outcome=ASSERTION_OUTCOME_PASSED,
                subject="headers",
                expected=", ".join(sorted(expectation.headers)),
            )
        )
    if expectation.has_body:
        passed.append(AssertionInput(kind=ASSERTION_KIND_CUSTOM, outcome=ASSERTION_OUTCOME_PASSED, subject="body"))
    return passed


def _parse_json_body(response: httpx.Response) -> Any:
    """Best-effort JSON parse; returns raw text when the body is not JSON."""
    if not response.content:
        return None
    try:
        return response.json()
    except Exception:  # noqa: BLE001 - non-JSON is a valid observation
        return response.text


def _is_transport_failure(exc: BaseException) -> Tuple[bool, str, str]:
    """Classify an httpx/network exception as transport vs timeout.

    Returns:
        ``(is_transport, failure_code, message)``.
    """
    if isinstance(exc, httpx.TimeoutException):
        return True, FAILURE_TIMEOUT, "request timed out"
    if isinstance(exc, (httpx.TransportError, httpx.NetworkError, httpx.RemoteProtocolError)):
        return True, FAILURE_TRANSPORT_ERROR, f"transport error: {exc.__class__.__name__}"
    if isinstance(exc, httpx.HTTPError):
        return True, FAILURE_TRANSPORT_ERROR, f"http error: {exc.__class__.__name__}"
    return False, FAILURE_TRANSPORT_ERROR, f"unexpected error: {exc.__class__.__name__}"


def _execute_case(
    case: ContractCase,
    *,
    target: ResolvedTarget,
    auth_headers: Mapping[str, str],
    client: httpx.Client,
    schemas: Mapping[str, Dict[str, Any]],
    rpc_transport: Optional[Any] = None,
    on_response: Optional[Callable[[ContractCase, httpx.Response], None]] = None,
) -> OperationResultInput:
    """Execute one case under the target policy and return its evidence record.

    ``rpc_transport`` is the run's :class:`~app.contract_runner_rpc.RpcTransport`, required for
    a ``grpc``-protocol case and ignored for every other one. ``on_response`` is handed the
    answer of an HTTP or GraphQL case as soon as it arrives, before it is judged.
    """
    method = case.request.method.upper()
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    if is_mutating_case(case) and not target.policy.allow_mutating_methods:
        if case.graphql is not None:
            what = "this case is a GraphQL mutation"
        elif case.protocol == PROTOCOL_GRPC:
            what = "this method does not declare idempotency_level = NO_SIDE_EFFECTS"
        else:
            what = f"{method} is a mutating method"
        return skipped_operation(
            case,
            code=FAILURE_MUTATING_METHOD_BLOCKED,
            message=f"{what} and the target policy has allow_mutating_methods=false",
            started_at=started,
        )

    if case.protocol == PROTOCOL_GRPC and case.rpc is not None:
        # Imported here: the RPC runner is built on this module's helpers.
        from .contract_runner_rpc import execute_rpc_case

        if rpc_transport is None:
            raise ValueError("a grpc-protocol case needs the run's RPC transport")
        return execute_rpc_case(
            case, target=target, transport=rpc_transport, schemas=schemas
        )

    policy: VerificationPolicy = target.policy
    max_attempts = 1 + max(0, int(policy.retry_attempts))
    backoff_s = max(0, int(policy.retry_backoff_ms)) / 1000.0
    attempts = 0
    last_error_code = FAILURE_TRANSPORT_ERROR
    last_error_message = "transport error"
    response: Optional[httpx.Response] = None

    request = _build_request(case, base_url=target.base_url, auth_headers=auth_headers)

    while attempts < max_attempts:
        attempts += 1
        try:
            response = client.send(request)
            break
        except Exception as exc:  # noqa: BLE001 - classify per attempt
            is_transport, code, message = _is_transport_failure(exc)
            last_error_code = code
            last_error_message = message
            if not is_transport or attempts >= max_attempts:
                finished = datetime.now(timezone.utc)
                return OperationResultInput(
                    case_id=case.case_id,
                    operation_key=case.operation_key,
                    operation_name=case.operation_name,
                    case_source=case.source,
                    http_method=method,
                    http_path=case.request.path,
                    outcome=OPERATION_OUTCOME_ERRORED,
                    failure_code=last_error_code,
                    failure_message=last_error_message,
                    expected_status=_expected_status_label(case.expect.status_codes),
                    started_at=started,
                    finished_at=finished,
                    duration_ms=int((time.perf_counter() - t0) * 1000),
                    attempts=attempts,
                    assertions=[],
                )
            if backoff_s:
                time.sleep(backoff_s)

    assert response is not None
    if on_response is not None:
        try:
            on_response(case, response)
        except Exception:  # noqa: BLE001 - an observer never changes the run
            logger.exception("contract runner: the response observer failed for case %s", case.case_id)
    status_assertion = _assert_status(case, response.status_code)
    assertions: List[AssertionInput] = [status_assertion]

    # Contract failure: never retry. Status mismatch ends the case immediately.
    if status_assertion.outcome == ASSERTION_OUTCOME_FAILED:
        finished = datetime.now(timezone.utc)
        return OperationResultInput(
            case_id=case.case_id,
            operation_key=case.operation_key,
            operation_name=case.operation_name,
            case_source=case.source,
            http_method=method,
            http_path=case.request.path,
            outcome=OPERATION_OUTCOME_FAILED,
            failure_code=FAILURE_STATUS_MISMATCH,
            failure_message=status_assertion.message,
            expected_status=_expected_status_label(case.expect.status_codes),
            actual_status=response.status_code,
            started_at=started,
            finished_at=finished,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            attempts=attempts,
            assertions=assertions,
        )

    if case.pact is not None:
        judged = _pact_assertions(case, response)
    elif case.protocol == PROTOCOL_GRAPHQL:
        judged = _graphql_assertions(case, schemas=schemas, body=_parse_json_body(response))
    else:
        judged = _response_schema_assertions(case, schemas=schemas, body=_parse_json_body(response))
    if judged:
        assertions.extend(judged)
        # The first failed assertion decides: a schema headline precedes its located
        # violations, and a GraphQL ``errors`` verdict precedes the ``data`` check.
        headline = next(
            (item for item in judged if item.outcome == ASSERTION_OUTCOME_FAILED), None
        )
        if headline is not None:
            finished = datetime.now(timezone.utc)
            return OperationResultInput(
                case_id=case.case_id,
                operation_key=case.operation_key,
                operation_name=case.operation_name,
                case_source=case.source,
                http_method=method,
                http_path=case.request.path,
                outcome=OPERATION_OUTCOME_FAILED,
                failure_code=headline.code or FAILURE_RESPONSE_SCHEMA_MISMATCH,
                failure_message=headline.message,
                expected_status=_expected_status_label(case.expect.status_codes),
                actual_status=response.status_code,
                started_at=started,
                finished_at=finished,
                duration_ms=int((time.perf_counter() - t0) * 1000),
                attempts=attempts,
                assertions=assertions,
            )

    # Success expectation: status matched. Client-error expectation: status matched the 4xx
    # class (or declared codes) — that is a pass for a negative case.
    if case.expect.outcome not in (OUTCOME_SUCCESS, OUTCOME_CLIENT_ERROR):
        finished = datetime.now(timezone.utc)
        return OperationResultInput(
            case_id=case.case_id,
            operation_key=case.operation_key,
            operation_name=case.operation_name,
            case_source=case.source,
            http_method=method,
            http_path=case.request.path,
            outcome=OPERATION_OUTCOME_FAILED,
            failure_code=FAILURE_STATUS_MISMATCH,
            failure_message=f"unknown expectation outcome {case.expect.outcome!r}",
            expected_status=_expected_status_label(case.expect.status_codes),
            actual_status=response.status_code,
            started_at=started,
            finished_at=finished,
            duration_ms=int((time.perf_counter() - t0) * 1000),
            attempts=attempts,
            assertions=assertions,
        )

    finished = datetime.now(timezone.utc)
    return OperationResultInput(
        case_id=case.case_id,
        operation_key=case.operation_key,
        operation_name=case.operation_name,
        case_source=case.source,
        http_method=method,
        http_path=case.request.path,
        outcome=OPERATION_OUTCOME_PASSED,
        expected_status=_expected_status_label(case.expect.status_codes),
        actual_status=response.status_code,
        started_at=started,
        finished_at=finished,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        attempts=attempts,
        assertions=assertions,
    )


def run_suite(
    manifest: ContractSuiteManifest,
    target: ResolvedTarget,
    *,
    auth_headers: Optional[Mapping[str, str]] = None,
    client: Optional[httpx.Client] = None,
    decisions: Optional[Mapping[str, CaseDecision]] = None,
    hooks: Optional[CaseHooks] = None,
    on_result: Optional[Callable[[ContractCase, OperationResultInput], None]] = None,
    on_response: Optional[Callable[[ContractCase, httpx.Response], None]] = None,
) -> SuiteRunResult:
    """Execute every case in ``manifest`` against ``target``.

    Args:
        manifest: The compiled suite (ECA-1.1).
        target: The resolved verification target (ECA-1.2).
        auth_headers: Headers from :func:`materialize_auth_headers` (or empty).
        client: Optional shared httpx client. When omitted, a guarded client is created that
            honours the target's TLS / redirect / private-network policy.
        decisions: Optional per-case-id :class:`CaseDecision`. A case with no entry runs as
            compiled, so omitting this argument is exactly the ECA-2.1 behaviour. A decision can
            skip a case with its own reason code, or substitute a different request for it — but
            never lifts the target policy's mutating-method gate, which every executed case is
            still checked against.
        hooks: Optional :class:`CaseHooks` run around each case that is sent. With hooks the
            cases run one at a time, in suite order.
        on_result: Optional observer called on the calling thread with each compiled case and its
            record as soon as the case is done — sent, held back by a decision or by a hook — so
            a live run (PFX-8.9) can report progress. An exception is logged and otherwise
            ignored: watching a run never changes it.
        on_response: Optional observer called, on the thread that sent the case, with the case
            as sent and the answer of an HTTP or GraphQL case before it is judged — so a caller
            that judges answers itself (a contract's live run, SCT-8.4) can keep them. Not called
            for a case that was held back, got no answer, or is a gRPC call.

    Returns:
        Timing plus one :class:`OperationResultInput` per case, in suite order.
    """
    headers = dict(auth_headers or {})
    started_at = datetime.now(timezone.utc)
    own_client = client is None
    if client is None:
        client = build_guarded_client(
            # Not a private target: APIOME_SSRF_ALLOW_PRIVATE decides, as for every other fetch.
            allow_private=target.network_class == NETWORK_CLASS_PRIVATE or None,
            timeout=httpx.Timeout(target.policy.request_timeout_seconds),
            follow_redirects=target.policy.follow_redirects,
            verify=target.policy.verify_tls,
        )

    cases = list(manifest.cases)
    results: List[Optional[OperationResultInput]] = [None] * len(cases)
    concurrency = max(1, min(int(target.policy.max_concurrency), max(1, len(cases) or 1)))
    if hooks is not None:
        # What a hook sets up for one case must not be seen by another.
        concurrency = 1
    rpc_transport: Optional[Any] = None
    # A pact suite may mix HTTP and gRPC cases (PFX-3.7), so the cases decide, not the stamp.
    if manifest.protocol == PROTOCOL_GRPC or any(case.protocol == PROTOCOL_GRPC for case in cases):
        from .contract_runner_rpc import build_rpc_transport

        rpc_transport = build_rpc_transport(target, client=client, auth_headers=headers)

    try:
        if not cases:
            finished_at = datetime.now(timezone.utc)
            return SuiteRunResult(started_at=started_at, finished_at=finished_at, operations=[])

        plan = dict(decisions or {})

        def _run_one(index: int, case: ContractCase) -> Tuple[int, OperationResultInput]:
            decision = plan.get(case.case_id)
            if decision is not None and not decision.run:
                return index, skipped_operation(
                    case,
                    code=decision.skip_code or FAILURE_MUTATING_METHOD_BLOCKED,
                    message=decision.skip_message or "the caller held this case back",
                )
            chosen = case if decision is None or decision.case is None else decision.case
            if hooks is not None and hooks.before is not None:
                try:
                    verdict = hooks.before(chosen)
                except Exception as exc:  # noqa: BLE001 - a failed setup must not send the case
                    logger.exception("contract runner: the before hook failed for case %s", case.case_id)
                    verdict = CaseDecision(
                        run=False,
                        skip_code=FAILURE_CASE_HOOK_FAILED,
                        skip_message=f"the case was not sent: its setup failed ({exc.__class__.__name__})",
                    )
                if verdict is not None and not verdict.run:
                    return index, skipped_operation(
                        case,
                        code=verdict.skip_code or FAILURE_CASE_HOOK_FAILED,
                        message=verdict.skip_message or "the case's setup held it back",
                    )
            result = _execute_case(
                chosen,
                target=target,
                auth_headers=headers,
                client=client,
                schemas=manifest.schemas,
                rpc_transport=rpc_transport,
                on_response=on_response,
            )
            if hooks is not None and hooks.after is not None:
                try:
                    hooks.after(chosen, result)
                except Exception:  # noqa: BLE001 - the observation is already made
                    logger.exception("contract runner: the after hook failed for case %s", case.case_id)
            return index, result

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(_run_one, i, case) for i, case in enumerate(cases)]
            for future in as_completed(futures):
                index, result = future.result()
                results[index] = result
                if on_result is not None:
                    try:
                        on_result(cases[index], result)
                    except Exception:  # noqa: BLE001 - an observer never changes the run
                        logger.exception(
                            "contract runner: the result observer failed for case %s", cases[index].case_id
                        )
    finally:
        if rpc_transport is not None:
            rpc_transport.close()
        if own_client:
            client.close()

    operations = [op for op in results if op is not None]
    finished_at = datetime.now(timezone.utc)
    return SuiteRunResult(started_at=started_at, finished_at=finished_at, operations=operations)
