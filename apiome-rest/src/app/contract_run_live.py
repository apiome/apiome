"""A contract's live run: send each case's request and check the answer — SCT-8.4 (#7421).

A saved case stores a request and the response its consumer got on the day the case was written. A
plain run (:mod:`app.contract_run_service`) checks both against a version. A **live run** sends the
stored request to a verification target (ECA-1.2) — a deployment, or the hosted mock registered as
a ``mock`` target — and checks *today's* answer instead:

1. **against the spec**, with the check engine (:func:`app.contract_check_service.check_exchanges`)
   reading the stored request beside the live response, and
2. **against the stored response**, in the consumer reading
   (:func:`app.contract_live_compare.compare_responses`): the status and every field the stored
   response carries must still be there.

Both give findings of one entry, judged under the run's profile and ignore rules.

The requests are sent by the shared ECA-2.1 runner (:func:`app.contract_runner.run_suite`) — the
suite is the user's cases instead of one compiled from the spec — so a live run has the runner's
guarantees: the target's guarded client (SSRF policy, TLS and redirect rules), its timeout, retries
and concurrency, and its credential applied by reference, never stored.

What is sent, and what is not
-----------------------------
* **HTTP and GraphQL cases** whose request resolves to an operation of the version. The path sent
  is the one the resolver matched, after the spec's server base path was removed, joined onto the
  target's base URL. A GraphQL case is posted to a ``graphql`` target's URL itself.
* **Credentials come from the target.** A stored case holds placeholders where its credentials
  were (SCT-3.7); credential headers and query values of the stored request are left out and the
  target's own credential is applied.
* **A request that changes data needs an opt-in** (the CTG-4.3 rule): a ``POST``, ``PUT``,
  ``PATCH`` or ``DELETE`` — or a GraphQL mutation — is sent only when the run says
  ``allow_mutating`` *and* the target's policy allows mutating methods. Without the opt-in the case
  is refused (``unchecked``, ``mutating-refused``). A run that opts in against a ``production``
  target is refused whole, before anything is sent (:func:`refuse_live`).
* **Not sent**, each ``unchecked`` with the reason: gRPC calls, event messages and workflow
  traces; a case with no request; a request that resolves to no operation; a case in another
  protocol than the target speaks.

A target that does not answer
-----------------------------
A case whose request got no answer (connection refused, timeout) is ``unchecked``, never
``failed``. When the *first* request a run sends gets no answer, the run stops there with
:class:`LiveNoAnswerError`: it ends *could not connect* (state ``error``, ``live.outcome`` =
``could-not-connect``), not failed — one probe instead of a timeout per case.

Evidence
--------
Every entry carries a ``live`` block. For an answered case it holds **both responses**: ``response``
(the live answer, redacted with the contract store's redactor before it is stored) and
``storedResponse`` (the case's own). A body over :data:`EVIDENCE_BODY_BYTES` is left out of the
evidence with its size; the check still read all of it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

import httpx

from .contract_check_graphql import graphql_checker, is_graphql_exchange
from .contract_check_policy import CheckPolicy
from .contract_check_resolve import OperationIndex, Resolution, resolve_exchanges
from .contract_check_service import CheckSpec, check_exchanges
from .contract_credentials import is_credential_header, is_credential_query, mask_target, query_pairs
from .contract_exchange import (
    PROTOCOL_GRAPHQL,
    PROTOCOL_GRPC,
    PROTOCOL_HTTP,
    PROTOCOL_MESSAGE,
    ExchangeParseError,
    body_bytes,
    make_body,
)
from .contract_live_compare import compare_responses
from .contract_model import KIND_TRACE, ContractInvalidError, Redactor
from .contract_runner import MUTATING_METHODS, run_suite
from .contract_suite import (
    ContractCase,
    ContractCaseExpectation,
    ContractCaseRequest,
    ContractGraphqlRequest,
    ContractRequestParameter,
    ContractSuiteManifest,
    SuiteApiInfo,
)
from .verification_evidence import OPERATION_OUTCOME_ERRORED, OPERATION_OUTCOME_SKIPPED
from .verification_target import ENVIRONMENT_PRODUCTION, ResolvedTarget

__all__ = [
    "CASE_SOURCE_CONTRACT",
    "CODE_LIVE_MUTATING_PRODUCTION",
    "CODE_LIVE_PROTOCOL",
    "EVIDENCE_BODY_BYTES",
    "LIVE_OUTCOME_COULD_NOT_CONNECT",
    "LIVE_PROTOCOLS",
    "OUTCOME_ANSWERED",
    "OUTCOME_MUTATING_BLOCKED",
    "OUTCOME_MUTATING_REFUSED",
    "OUTCOME_NO_ANSWER",
    "OUTCOME_NOT_SENT",
    "LiveNoAnswerError",
    "LivePlan",
    "LiveRefusedError",
    "LiveState",
    "check_live_cases",
    "live_out",
    "refuse_live",
    "trace_entry",
]

log = logging.getLogger(__name__)

Json = Dict[str, Any]

#: The target protocols a live run can send to.
LIVE_PROTOCOLS = (PROTOCOL_HTTP, PROTOCOL_GRAPHQL)

#: ``contracts-run-live-protocol`` (422): the target speaks a protocol live mode does not send.
CODE_LIVE_PROTOCOL = "contracts-run-live-protocol"
#: ``contracts-run-live-mutating-production`` (422): ``allow_mutating`` against a production target.
CODE_LIVE_MUTATING_PRODUCTION = "contracts-run-live-mutating-production"

#: ``live.outcome`` of a run whose target never answered.
LIVE_OUTCOME_COULD_NOT_CONNECT = "could-not-connect"

#: A case whose request was answered (its ``live`` block holds both responses).
OUTCOME_ANSWERED = "answered"
#: A case whose request was sent and got no answer.
OUTCOME_NO_ANSWER = "no-answer"
#: A case that changes data, in a run without ``allow_mutating``.
OUTCOME_MUTATING_REFUSED = "mutating-refused"
#: A case that changes data, held back by the target's own policy.
OUTCOME_MUTATING_BLOCKED = "mutating-blocked"
#: A case live mode cannot send (its protocol, no request, no operation).
OUTCOME_NOT_SENT = "not-sent"

#: ``case_source`` of the runner cases built from a contract's cases.
CASE_SOURCE_CONTRACT = "contract_case"

#: The largest response body kept in a run's evidence, in bytes; a larger one is named by its size.
EVIDENCE_BODY_BYTES = 256 * 1024

#: Headers of a stored request that describe one connection, not the request: never replayed.
_CONNECTION_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "content-encoding",
        "connection",
        "keep-alive",
        "upgrade",
        "te",
        "trailer",
        "accept-encoding",
        "proxy-connection",
    }
)

#: The runner accepts any status: a live run judges the answer itself.
_ANY_STATUS = ["1XX", "2XX", "3XX", "4XX", "5XX"]

#: The longest request path the runner's evidence record takes.
_MAX_PATH = 2000


class LiveRefusedError(Exception):
    """A live run that may not start.

    Attributes:
        status_code: 422.
        code: :data:`CODE_LIVE_PROTOCOL` or :data:`CODE_LIVE_MUTATING_PRODUCTION`.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = 422
        self.code = code

    def detail(self) -> Json:
        """The HTTP error detail: ``code``, ``message`` and ``location``."""
        return {"code": self.code, "message": str(self), "location": "live"}


class LiveNoAnswerError(Exception):
    """The first request of a live run got no answer: the run ends *could not connect*."""


@dataclass
class LiveState:
    """What a live run has seen so far, across its chunks.

    Attributes:
        sent: Requests sent.
        answered: Requests answered.
    """

    sent: int = 0
    answered: int = 0


@dataclass(frozen=True)
class LivePlan:
    """The ``live`` option of a run, resolved.

    Attributes:
        target: The resolved verification target (its policy and credential reference).
        auth_headers: The target's credential as request headers
            (:func:`app.target_credentials.target_auth_headers`); never stored.
        allow_mutating: The run's opt-in to requests that change data.
        redact: Redacts a live exchange before its response is stored; ``None`` stores it as
            answered (tests).
        client: An HTTP client to send with instead of the target's guarded one (tests).
        state: The run's progress (shared by its chunks).
    """

    target: ResolvedTarget
    auth_headers: Mapping[str, str] = field(default_factory=dict)
    allow_mutating: bool = False
    redact: Optional[Redactor] = None
    client: Optional[httpx.Client] = None
    state: LiveState = field(default_factory=LiveState, compare=False)


def live_out(target: ResolvedTarget, *, allow_mutating: bool) -> Json:
    """What a run stores about its live option (``contract_run.live``): no credential, no policy.

    Args:
        target: The resolved target.
        allow_mutating: The run's opt-in.

    Returns:
        ``{target: {id, slug, name, environment, protocol, base_url}, allow_mutating}``.
    """
    return {
        "target": {
            "id": target.target_id,
            "slug": target.slug,
            "name": target.name,
            "environment": target.environment,
            "protocol": target.protocol,
            "base_url": target.base_url,
        },
        "allow_mutating": bool(allow_mutating),
    }


def refuse_live(target: ResolvedTarget, *, allow_mutating: bool) -> None:
    """Refuse a live run that may not start, before anything is sent.

    Args:
        target: The resolved target.
        allow_mutating: The run's opt-in to requests that change data.

    Raises:
        LiveRefusedError: :data:`CODE_LIVE_PROTOCOL` for a target live mode cannot send to (gRPC,
            Connect); :data:`CODE_LIVE_MUTATING_PRODUCTION` for an opt-in against a production
            target — whatever the target's own policy says, a contract's ``POST``, ``PUT``,
            ``PATCH`` or ``DELETE`` is never sent to production.
    """
    if target.protocol not in LIVE_PROTOCOLS:
        raise LiveRefusedError(
            CODE_LIVE_PROTOCOL,
            f"Live mode sends HTTP and GraphQL cases; target '{target.slug}' speaks {target.protocol}.",
        )
    if allow_mutating and target.environment == ENVIRONMENT_PRODUCTION:
        raise LiveRefusedError(
            CODE_LIVE_MUTATING_PRODUCTION,
            "Requests that change data are never sent to a production target. Turn allow_mutating off, "
            "or run against a target of another environment.",
        )


# ------------------------------------------------------------------------------- building requests


@dataclass(frozen=True)
class _Planned:
    """One exchange case of a chunk, planned.

    Attributes:
        case: The run case (``RunCase``).
        send: The runner case to send, or ``None`` when it is not sent.
        outcome: Why it is not sent (an ``OUTCOME_*``), when ``send`` is ``None``.
        reason: The sentence that goes with ``outcome``.
        resolution: Where its request landed, when it was resolved.
    """

    case: Any
    send: Optional[ContractCase] = None
    outcome: str = OUTCOME_NOT_SENT
    reason: str = ""
    resolution: Optional[Resolution] = None


def _request_path(request: Mapping[str, Any], resolution: Resolution) -> str:
    """The path to send, relative to the target's base URL: the resolver's, else the request's own."""
    if resolution.path:
        return resolution.path  # Still percent-encoded, as it was sent.
    target = str(request.get("url") or request.get("path") or "/")
    return urlsplit(target).path or "/"


def _parameters(request: Mapping[str, Any]) -> List[ContractRequestParameter]:
    """The stored request's query values and headers the runner sends (credentials left out)."""
    out: List[ContractRequestParameter] = []
    pairs: List[Tuple[str, str]] = [
        (str(item.get("name")), str(item.get("value", ""))) for item in request.get("query") or []
    ]
    if request.get("url") or request.get("path"):
        pairs = query_pairs(str(request.get("url") or request.get("path"))) + pairs
    for name, value in pairs:
        if not is_credential_query(name):
            out.append(ContractRequestParameter(name=name, location="query", value=value, origin="contract_case"))
    for header in request.get("headers") or []:
        name = str(header.get("name") or "")
        lowered = name.lower()
        if not name or lowered in _CONNECTION_HEADERS or lowered == "content-type" or is_credential_header(name):
            continue
        out.append(
            ContractRequestParameter(
                name=name, location="header", value=str(header.get("value", "")), origin="contract_case"
            )
        )
    return out


def _body(request: Mapping[str, Any]) -> Tuple[bool, Any, Optional[str]]:
    """``(has_body, body, media_type)`` of a stored request, as the runner sends it."""
    body = request.get("body")
    if not body:
        return False, None, None
    media = body.get("contentType")
    if "json" in body:
        return True, body_bytes(body), media or "application/json"
    if "text" in body:
        return True, str(body["text"]), media or "text/plain"
    return True, body_bytes(body), media or "application/octet-stream"


def _runner_case(
    case: Any,
    resolution: Resolution,
    *,
    method: str,
    path: str,
    protocol: str = PROTOCOL_HTTP,
    graphql: Optional[ContractGraphqlRequest] = None,
) -> ContractCase:
    """Build the ECA-2.1 runner case that sends one contract case's stored request.

    Args:
        case: The run case.
        resolution: Where its request landed.
        method: The HTTP method to send.
        path: The path to send, relative to the target's base URL.
        protocol: ``http`` or ``graphql``.
        graphql: The GraphQL document, for a GraphQL case.

    Returns:
        A case whose expectation accepts any status: the live run judges the answer itself.
    """
    request = case.exchange.get("request") or {}
    has_body, body, media = _body(request)
    operation = resolution.operation
    key = f"{operation.method.upper()} {operation.path}" if operation is not None else f"{method} {path}"
    return ContractCase(
        case_id=f"case-{case.position}",
        operation_key=key[:500],
        operation_name=str((operation.operation_id if operation is not None else None) or case.name)[:300],
        source=CASE_SOURCE_CONTRACT,
        title=case.name[:300],
        description="A saved contract case, sent as stored.",
        synthetic=False,
        protocol=protocol,
        request=ContractCaseRequest(
            method=method,
            path_template=operation.path if operation is not None else path,
            path=path,
            parameters=_parameters(request),
            has_body=has_body,
            body=body,
            media_type=media,
        ),
        graphql=graphql,
        expect=ContractCaseExpectation(
            outcome="success",
            status_codes=list(_ANY_STATUS),
            status_declared=False,
            reason="A live run judges the answer itself.",
        ),
    )


def _wrong_target(live: LivePlan, needs: str) -> str:
    """Why a case is not sent to a target that speaks another protocol than the case."""
    return f"Not sent: target '{live.target.slug}' speaks {live.target.protocol}; {needs}."


def _plan_http(case: Any, resolution: Resolution, live: LivePlan) -> _Planned:
    """Plan one HTTP case: refuse, hold back or build its request."""
    request = case.exchange.get("request") or {}
    if not resolution.resolved:
        return _Planned(case, reason=f"Not sent: {resolution.reason}", resolution=resolution)
    if live.target.protocol != PROTOCOL_HTTP:
        return _Planned(
            case,
            reason=_wrong_target(live, "an HTTP case needs an http target"),
            resolution=resolution,
        )
    method = str(request.get("method") or (resolution.operation.method if resolution.operation else "GET")).upper()
    if method in MUTATING_METHODS and not live.allow_mutating:
        return _Planned(
            case,
            outcome=OUTCOME_MUTATING_REFUSED,
            reason=f"Refused: {method} changes data, and this run did not allow requests that change data.",
            resolution=resolution,
        )
    path = _request_path(request, resolution)
    if len(path) > _MAX_PATH:
        return _Planned(
            case, reason="Not sent: the request path is longer than 2,000 characters.", resolution=resolution
        )
    return _Planned(case, send=_runner_case(case, resolution, method=method, path=path), resolution=resolution)


def _plan_graphql(case: Any, resolution: Optional[Resolution], live: LivePlan) -> _Planned:
    """Plan one GraphQL case: refuse, hold back or build its request."""
    request = case.exchange.get("request") or {}
    if resolution is None or not resolution.resolved or resolution.operation is None:
        why = resolution.reason if resolution is not None else "This version has no GraphQL schema."
        return _Planned(case, reason=f"Not sent: {why}", resolution=resolution)
    if live.target.protocol != PROTOCOL_GRAPHQL:
        return _Planned(
            case,
            reason=_wrong_target(live, "a GraphQL case needs a graphql target"),
            resolution=resolution,
        )
    document = (request.get("body") or {}).get("json")
    if str(request.get("method") or "POST").upper() != "POST" or not isinstance(document, dict):
        return _Planned(
            case,
            reason="Not sent: live mode posts a GraphQL call as a JSON body; this case is not one.",
            resolution=resolution,
        )
    kind = str(resolution.operation.method).lower()
    if kind == "subscription":
        return _Planned(case, reason="Not sent: a subscription is a stream, not one request.", resolution=resolution)
    if kind == "mutation" and not live.allow_mutating:
        return _Planned(
            case,
            outcome=OUTCOME_MUTATING_REFUSED,
            reason="Refused: a GraphQL mutation changes data, and this run did not allow requests that change data.",
            resolution=resolution,
        )
    variables = document.get("variables")
    graphql = ContractGraphqlRequest(
        query=str(document.get("query") or ""),
        variables=variables if isinstance(variables, dict) else {},
        operationName=str(document.get("operationName") or ""),
        operation_type="mutation" if kind == "mutation" else "query",
        field="",
    )
    send = _runner_case(case, resolution, method="POST", path="/", protocol=PROTOCOL_GRAPHQL, graphql=graphql)
    return _Planned(case, send=send, resolution=resolution)


def _plan(cases: Sequence[Any], spec: CheckSpec, live: LivePlan) -> List[_Planned]:
    """Plan every exchange case of a chunk, in order.

    Args:
        cases: The chunk's exchange cases (no trace cases).
        spec: The version checked.
        live: The run's live option.

    Returns:
        One :class:`_Planned` per case.
    """
    http = [case for case in cases if case.exchange.get("protocol", PROTOCOL_HTTP) == PROTOCOL_HTTP]
    resolved = iter(
        resolve_exchanges(OperationIndex.from_document(spec.document), [case.exchange for case in http]) if http else []
    )
    checker = graphql_checker(spec.graphql_sdl()) if any(is_graphql_exchange(c.exchange) for c in cases) else None
    planned: List[_Planned] = []
    for case in cases:
        protocol = case.exchange.get("protocol", PROTOCOL_HTTP)
        if protocol == PROTOCOL_HTTP:
            resolution = next(resolved)
            if not case.exchange.get("request"):
                planned.append(_Planned(case, reason="Not sent: the case stores no request.", resolution=resolution))
            else:
                planned.append(_plan_http(case, resolution, live))
        elif protocol == PROTOCOL_GRAPHQL:
            planned.append(_plan_graphql(case, checker.resolve(case.exchange) if checker else None, live))
        elif protocol == PROTOCOL_GRPC:
            planned.append(_Planned(case, reason="Not sent: live mode does not send gRPC calls."))
        elif protocol == PROTOCOL_MESSAGE:
            planned.append(_Planned(case, reason="Not sent: an event message has no request to send."))
        else:
            planned.append(_Planned(case, reason=f"Not sent: live mode does not send {protocol} cases."))
    return planned


# ------------------------------------------------------------------------------------ the answers


def _live_response(response: httpx.Response) -> Json:
    """An HTTP answer as an exchange ``response`` (headers in order, body decoded and classified).

    Raises:
        ExchangeParseError: The body is over the exchange format's 2 MiB limit.
    """
    headers = [
        {"name": name.decode("latin-1"), "value": value.decode("latin-1")} for name, value in response.headers.raw
    ]
    out: Json = {"status": response.status_code, "headers": headers}
    content = response.content
    if content:
        out["body"] = make_body(content, response.headers.get("content-type"), where="response.body")
    return out


def _evidence_response(response: Optional[Mapping[str, Any]]) -> Optional[Json]:
    """A response as a run's evidence keeps it: whole, or with an oversized body named by its size."""
    if response is None:
        return None
    kept = dict(response)
    body = kept.get("body")
    if body:
        size = len(body_bytes(body))
        if size > EVIDENCE_BODY_BYTES:
            omitted: Json = {"omitted": True, "bytes": size}
            if body.get("contentType"):
                omitted["contentType"] = body["contentType"]
            kept["body"] = omitted
    return kept


def _unsent_entry(planned: _Planned, policy: CheckPolicy, *, sent: bool = False, extra: Optional[Json] = None) -> Json:
    """The report entry of a case that was not sent, or got no answer: ``unchecked``, with the reason."""
    case = planned.case
    exchange = case.exchange
    request = exchange.get("request") or {}
    entry: Json = {"name": case.name}
    protocol = exchange.get("protocol", PROTOCOL_HTTP)
    if protocol != PROTOCOL_HTTP:
        entry["protocol"] = protocol
    if protocol == PROTOCOL_MESSAGE:
        message = exchange.get("message") or {}
        entry["request"] = {"method": "MESSAGE", "target": message.get("channel") or message.get("messageId")}
    elif protocol == PROTOCOL_GRPC:
        called = exchange.get("operation") or {}
        entry["request"] = {"method": "GRPC", "target": f"/{called.get('service')}/{called.get('method')}"}
    elif request:
        entry["request"] = {
            "method": request.get("method"),
            "target": mask_target(request.get("url") or request.get("path")),
        }
    if planned.resolution is not None:
        entry["resolution"] = planned.resolution.to_dict()
    entry.update(
        {
            "verdict": "unchecked",
            "expect": "invalid" if exchange.get("expect") == "invalid" else "valid",
            "profile": policy.profile,
            "findings": [],
            "unchecked": [],
            "expiredIgnores": [],
            "reason": planned.reason,
            "live": {"sent": sent, "outcome": planned.outcome, "reason": planned.reason, **(extra or {})},
        }
    )
    return entry


def trace_entry(case: Any) -> Json:
    """The report entry of a workflow trace case in a live run: ``unchecked``, not sent.

    Args:
        case: The trace run case.

    Returns:
        A trace entry (``kind: trace``, no steps) with the reason and a ``live`` block.
    """
    reason = "Not sent: live mode does not replay a workflow trace."
    workflow = (case.exchange.get("workflow") or {}).get("id")
    return {
        "name": case.name,
        "kind": KIND_TRACE,
        "workflow": {"id": str(workflow) if workflow is not None else None},
        "verdict": "unchecked",
        "reason": reason,
        "steps": [],
        "order": {},
        "findings": [],
        "summary": {},
        "live": {"sent": False, "outcome": OUTCOME_NOT_SENT, "reason": reason},
    }


def _send(planned: Sequence[_Planned], live: LivePlan) -> Tuple[Dict[str, httpx.Response], Dict[str, Any]]:
    """Send some planned cases through the shared runner.

    Args:
        planned: Cases with a request to send.
        live: The run's live option.

    Returns:
        ``(answers, records)`` by runner case id: the answer of each case that got one, and each
        case's ECA-1.3 operation record (its outcome, attempts and duration).
    """
    answers: Dict[str, httpx.Response] = {}
    manifest = ContractSuiteManifest(
        protocol=live.target.protocol,
        api=SuiteApiInfo(name="contract cases", format="apiome.contract/v1", paradigm="rest"),
        cases=[item.send for item in planned if item.send is not None],
    )
    result = run_suite(
        manifest,
        live.target,
        auth_headers=live.auth_headers,
        client=live.client,
        on_response=lambda case, response: answers.__setitem__(case.case_id, response),
    )
    return answers, {record.case_id: record for record in result.operations}


def _send_all(planned: Sequence[_Planned], live: LivePlan) -> Tuple[Dict[str, httpx.Response], Dict[str, Any]]:
    """Send a chunk's cases; while the target has not answered yet, the first one goes alone.

    Raises:
        LiveNoAnswerError: The first request the run sent got no answer.
    """
    to_send = [item for item in planned if item.send is not None]
    answers: Dict[str, httpx.Response] = {}
    records: Dict[str, Any] = {}
    if to_send and live.state.answered == 0:
        probe, to_send = to_send[0], to_send[1:]
        answers, records = _send([probe], live)
        record = records.get(probe.send.case_id)  # type: ignore[union-attr]
        if record is not None and record.outcome != OPERATION_OUTCOME_SKIPPED:
            live.state.sent += 1
            if not answers:
                raise LiveNoAnswerError(
                    f"Could not connect to target '{live.target.slug}' ({live.target.base_url}): the first request, "
                    f"of case '{probe.case.name}', got no answer ({record.failure_message or 'no answer'})."
                )
            live.state.answered += 1
    if to_send:
        more_answers, more_records = _send(to_send, live)
        live.state.sent += sum(1 for r in more_records.values() if r.outcome != OPERATION_OUTCOME_SKIPPED)
        live.state.answered += len(more_answers)
        answers.update(more_answers)
        records.update(more_records)
    return answers, records


def check_live_cases(
    cases: Sequence[Any],
    spec: CheckSpec,
    live: LivePlan,
    *,
    policy: CheckPolicy,
    mode: str,
    today: Any,
) -> List[Json]:
    """Send a chunk's exchange cases to the live target and check the answers.

    Args:
        cases: The exchange cases to send (``RunCase``; no trace cases), in order.
        spec: The version the answers are checked against.
        live: The run's live option.
        policy: The run's profile and ignore rules.
        mode: The run's reading mode for the spec check (``provider`` or ``consumer``).
        today: The day ignore-rule expiry is judged on.

    Returns:
        One report entry per case, in order. An answered case's entry is the check engine's —
        the stored request beside the live response, with the ``live.*`` findings of the
        comparison among its findings — plus ``live`` (``sent``, ``outcome: answered``, ``status``,
        ``durationMs``, ``attempts``, ``response``, ``storedResponse``, ``redactions``). Every
        other case is ``unchecked`` with a ``reason`` and a ``live`` block saying why.

    Raises:
        LiveNoAnswerError: The first request the run sent got no answer.
    """
    planned = _plan(cases, spec, live)
    answers, records = _send_all(planned, live)

    entries: List[Optional[Json]] = [None] * len(planned)
    answered: List[Tuple[int, _Planned, Json, Any]] = []
    for position, item in enumerate(planned):
        if item.send is None:
            entries[position] = _unsent_entry(item, policy)
            continue
        record = records.get(item.send.case_id)
        response = answers.get(item.send.case_id)
        timing = {"attempts": getattr(record, "attempts", 1), "durationMs": getattr(record, "duration_ms", 0)}
        if record is not None and record.outcome == OPERATION_OUTCOME_SKIPPED:
            held = _Planned(
                item.case,
                outcome=OUTCOME_MUTATING_BLOCKED,
                reason=f"Not sent: {record.failure_message or 'the target policy held the request back'}.",
                resolution=item.resolution,
            )
            entries[position] = _unsent_entry(held, policy)
        elif response is None:
            why = getattr(record, "failure_message", None) or "no answer"
            failed = _Planned(
                item.case,
                outcome=OUTCOME_NO_ANSWER
                if record is None or record.outcome == OPERATION_OUTCOME_ERRORED
                else OUTCOME_NOT_SENT,
                reason=f"The target did not answer this request ({why}).",
                resolution=item.resolution,
            )
            entries[position] = _unsent_entry(failed, policy, sent=True, extra=timing)
        else:
            try:
                answered.append((position, item, _live_response(response), timing))
            except ExchangeParseError as exc:
                large = _Planned(
                    item.case,
                    outcome=OUTCOME_NOT_SENT,
                    reason=f"The target's answer could not be checked: {exc}",
                    resolution=item.resolution,
                )
                entries[position] = _unsent_entry(
                    large, policy, sent=True, extra={**timing, "status": response.status_code}
                )

    if answered:
        exchanges = [{**item.case.exchange, "response": response} for _, item, response, _ in answered]
        comparisons = [
            compare_responses(
                item.case.exchange.get("response"), response, protocol=item.case.exchange.get("protocol", PROTOCOL_HTTP)
            )
            for _, item, response, _ in answered
        ]
        report = check_exchanges(spec, exchanges, policy=policy, mode=mode, today=today, extra_checks=comparisons)
        for (position, item, response, timing), exchange, comparison, entry in zip(
            answered, exchanges, comparisons, report["exchanges"]
        ):
            entry["live"] = {
                "sent": True,
                "outcome": OUTCOME_ANSWERED,
                "status": response.get("status"),
                **timing,
                **_evidence(exchange, item.case.exchange.get("response"), live),
            }
            if comparison.truncated:
                entry["live"]["comparisonTruncated"] = True
            entries[position] = entry
    return [entry for entry in entries if entry is not None]


def _evidence(exchange: Json, stored: Optional[Mapping[str, Any]], live: LivePlan) -> Json:
    """Both responses of an answered case, as the run's evidence keeps them.

    The live response is redacted first (fail closed: when the redactor cannot make it safe, the
    response is left out and ``responseOmitted`` says why).

    Args:
        exchange: The stored request beside the live response.
        stored: The case's stored response, or ``None``.
        live: The run's live option (its redactor).

    Returns:
        ``{response, storedResponse, redactions}`` — or ``{responseOmitted, storedResponse}``.
    """
    out: Json = {"storedResponse": _evidence_response(stored)}
    response: Mapping[str, Any] = exchange["response"]
    pointers: List[str] = []
    if live.redact is not None:
        try:
            redacted, found = live.redact(dict(exchange))
        except ContractInvalidError as exc:
            log.warning("a live response was left out of a contract run's evidence: %s", exc)
            out["responseOmitted"] = (
                "The answer holds something that looks like a credential and could not be redacted."
            )
            return out
        response = redacted.get("response") or {}
        pointers = [pointer for pointer in found if pointer.startswith("/response")]
    out["response"] = _evidence_response(response)
    out["redactions"] = pointers
    return out
