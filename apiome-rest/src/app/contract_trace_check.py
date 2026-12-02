"""The trace check engine — SCT-4.2 (#7393).

``apiome arazzo run`` executes a workflow against a live target. This module checks a sequence a
user *already has* — a :mod:`trace <app.contract_trace>` from a test run, production or a partner —
against the workflow the project documents. Nothing is sent.

For each exchange SCT-4.1 mapped to a step, four things are checked:

1. **Operation** — the SCT-EPIC-2 check of the exchange against the step's operation (request and
   response), under the caller's strictness profile and ignore rules.
2. **Success criteria** — each ``successCriteria`` entry evaluated against the *recorded* response
   with the runner's evaluator (:func:`app.arazzo_runtime_expression.evaluate_criterion`); a step
   without criteria gets the implicit 2XX check. A criterion that does not hold is
   ``workflow.criteria.failed``; one that cannot be evaluated is *unchecked* with the reason.
3. **Data flow** — every request value the step declares with a runtime expression (``$inputs.*``,
   ``$steps.<id>.outputs.*``, ``$response.*`` …) is evaluated from the trace so far and compared
   with what was actually sent; a difference is ``workflow.dataflow.mismatch`` with both values.
   The step's declared ``outputs`` are evaluated too and must resolve
   (``workflow.outputs.unresolved``); they feed the steps after it. Every compared value is a row of
   the step's ``dataflow`` — equal ones too (SCT-6.6) — with both values, except a credential's.
4. **Order and completeness** — what SCT-4.1 reported: a call that does not come next, an extra
   call, an unknown ``stepId``, a step no call reached.

**A trace that kept only each call's status** (``recorded: "status"``, rebuilt from the evidence of
an ``apiome arazzo run``, SCT-4.4) is checked for what it kept: the operation check keeps only its
path and status findings, a criterion or output that reads a header, the query or a body is
*unchecked*, and only path parameters are compared. Everything else is *unchecked* with the reason
"not recorded" — never a failure.

Findings are the SCT-2.4 model (:class:`~app.contract_check_findings.Finding`) with ``step`` set;
their ``specPointer`` points into the Arazzo document (``/workflows/0/steps/1/successCriteria/0``).
A step's ``exchangePointer`` is relative to its exchange (``/request/headers/0/value``); an order
finding's is relative to the trace (``/steps/3``).

**Verdicts.** A step is ``failed`` when any of its findings is an error that is not ignored,
``passed`` when something was checked, else ``unchecked``. A step that was retried is judged by its
last attempt, as the runner does: earlier attempts are reported and marked ``superseded``. The
trace is ``failed`` when a step that counts or the order failed, ``passed`` when a step passed,
else ``unchecked``.

The criteria and expression evaluators and the helpers that read a step's values
(:mod:`app.arazzo_step_values`) are the runner's own, shared, not copied. Everything here is pure.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit

from .arazzo_runtime_expression import (
    CRITERION_FAILED,
    CRITERION_PASSED,
    ExpressionContext,
    ExpressionError,
    evaluate_criterion,
    has_expression,
    resolve_json_pointer,
    resolve_value,
)
from .arazzo_step_values import IMPLICIT_CRITERION, inputs_schema, resolve_parameter, wire_value
from .arazzo_workflow_persistence import WorkflowRow, WorkflowStepRow
from .arazzo_workflow_run import apply_input_defaults
from .contract_check_findings import (
    SEVERITY_ERROR,
    VERDICT_FAILED,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    Finding,
    Unchecked,
)
from .contract_check_policy import CheckPolicy, IgnoreRule, judge_exchange
from .contract_check_request import RequestChecker
from .contract_check_resolve import OperationIndex, Resolution
from .contract_check_response import PROVIDER, ResponseChecker
from .contract_credentials import is_credential_header, is_credential_query
from .contract_trace import (
    REASON_AFTER_END,
    REASON_NO_STEP,
    REASON_OUT_OF_ORDER,
    REASON_UNKNOWN_STEP,
    RECORDED_STATUS,
    TraceMapping,
    map_trace,
)

__all__ = [
    "CODE_CRITERIA_FAILED",
    "CODE_DATAFLOW_MISMATCH",
    "CODE_EXTRA_CALL",
    "CODE_OUT_OF_ORDER",
    "CODE_OUTPUTS_UNRESOLVED",
    "CODE_STEP_MISSING",
    "CODE_STEP_OPERATION",
    "CODE_STEP_UNKNOWN",
    "REPORT_FORMAT",
    "check_trace",
]

#: The trace report's ``format``.
REPORT_FORMAT = "apiome.contract.trace-report/v1"

CODE_STEP_OPERATION = "workflow.step.operation"
CODE_STEP_UNKNOWN = "workflow.step.unknown"
CODE_STEP_MISSING = "workflow.step.missing"
CODE_CRITERIA_FAILED = "workflow.criteria.failed"
CODE_DATAFLOW_MISMATCH = "workflow.dataflow.mismatch"
CODE_OUTPUTS_UNRESOLVED = "workflow.outputs.unresolved"
CODE_OUT_OF_ORDER = "workflow.order.out-of-order"
CODE_EXTRA_CALL = "workflow.order.extra-call"

#: Which finding an unmapped exchange becomes; any other reason is *unchecked*, never guessed.
_UNMAPPED_CODES = {
    REASON_OUT_OF_ORDER: CODE_OUT_OF_ORDER,
    REASON_NO_STEP: CODE_EXTRA_CALL,
    REASON_AFTER_END: CODE_EXTRA_CALL,
    REASON_UNKNOWN_STEP: CODE_STEP_UNKNOWN,
}
#: The operation-check findings a status-only trace can still be judged on: what it kept.
_STATUS_ONLY_CODES = frozenset({"request.path.schema", "response.status.undeclared"})
#: A runtime expression that reads something a status-only trace did not keep.
_UNRECORDED_EXPRESSION = re.compile(r"\$(?:response\.|request\.(?:header|query|body))")
#: Why a part of a status-only trace is not checked.
_NOT_RECORDED = "Not recorded: the trace kept each call's method, path and status only (workflow-run evidence)"

#: Body field names whose values are never rendered in a finding.
_SECRET_WORDS = ("password", "secret", "token", "credential", "apikey", "authorization")


# ----------------------------------------------------------------------------- reading an exchange


def _mapping(value: Any) -> Mapping[str, Any]:
    """Return ``value`` when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def _escape(token: Any) -> str:
    """One JSON Pointer token (RFC 6901)."""
    return str(token).replace("~", "~0").replace("/", "~1")


def _pairs(value: Any) -> List[Tuple[int, str, str]]:
    """``(index, name, value)`` of an exchange's ``headers`` / ``query`` list."""
    out: List[Tuple[int, str, str]] = []
    for index, pair in enumerate(value if isinstance(value, list) else []):
        if isinstance(pair, Mapping):
            out.append((index, str(pair.get("name", "")), str(pair.get("value", ""))))
    return out


def _body_value(side: Mapping[str, Any]) -> Any:
    """A recorded body as an expression reads it: its JSON, else its text, else ``None``."""
    body = _mapping(side.get("body"))
    if "json" in body:
        return body["json"]
    return body.get("text")


def _query(request: Mapping[str, Any]) -> List[Tuple[str, str, str]]:
    """Every query parameter that was sent, as ``(pointer, name, value)``.

    Args:
        request: The exchange's request.

    Returns:
        The parameters of the URL (or path) first, then the ``query`` list, in order.
    """
    key = "url" if request.get("url") else "path"
    target = request.get(key)
    sent = [
        (f"/request/{key}", name, value)
        for name, value in parse_qsl(urlsplit(target).query if isinstance(target, str) else "", keep_blank_values=True)
    ]
    sent.extend((f"/request/query/{index}/value", name, value) for index, name, value in _pairs(request.get("query")))
    return sent


def _cookies(request: Mapping[str, Any]) -> Dict[str, Tuple[str, str]]:
    """The cookies that were sent: name → ``(pointer of the Cookie header, value)``."""
    out: Dict[str, Tuple[str, str]] = {}
    for index, name, value in _pairs(request.get("headers")):
        if name.lower() != "cookie":
            continue
        for part in value.split(";"):
            cookie, _, cookie_value = part.strip().partition("=")
            if cookie:
                out.setdefault(cookie, (f"/request/headers/{index}/value", cookie_value))
    return out


def _context(
    exchange: Mapping[str, Any],
    resolution: Resolution,
    inputs: Mapping[str, Any],
    outputs: Mapping[str, Dict[str, Any]],
    components: Mapping[str, Any],
) -> ExpressionContext:
    """What a runtime expression may read at one recorded step.

    Args:
        exchange: The step's exchange.
        resolution: Where it landed (for the path parameters).
        inputs: The trace's inputs, defaults applied.
        outputs: ``{step_id: {name: value}}`` of the steps the trace has passed.
        components: The Arazzo document's ``components``.

    Returns:
        The context: the recorded request and, when one was recorded, the recorded response.
    """
    request = _mapping(exchange.get("request"))
    response = _mapping(exchange.get("response"))
    target = request.get("url") or request.get("path")
    status = response.get("status")
    return ExpressionContext(
        inputs=dict(inputs),
        steps={step_id: dict(values) for step_id, values in outputs.items()},
        components=dict(components),
        url=target if isinstance(target, str) else None,
        method=request.get("method") if isinstance(request.get("method"), str) else None,
        status_code=status if isinstance(status, int) and not isinstance(status, bool) else None,
        request_headers={name: value for _, name, value in _pairs(request.get("headers"))},
        request_query={name: value for _, name, value in reversed(_query(request))},
        request_path={name: unquote(value) for name, value in resolution.path_parameters.items()},
        request_body=_body_value(request),
        response_headers={name: value for _, name, value in _pairs(response.get("headers"))},
        response_body=_body_value(response),
    )


# ------------------------------------------------------------------------------- one step's checks


class _StepCheck:
    """The workflow checks of one mapped step: what they found, skipped and checked.

    Attributes:
        findings: ``workflow.*`` findings, before the policy is applied.
        unchecked: What could not be checked, each with its reason.
        checked: The checks that ran and judged something (``criteria``, ``dataflow``, ``outputs``).
        criteria: Every criterion's verdict, for the report.
        dataflow: Every value the workflow passes to the step, compared or not, for the report.
        outputs: The step's outputs that resolved, for the steps after it.
    """

    def __init__(self, step: WorkflowStepRow, pointer: str, *, status_only: bool = False) -> None:
        """Start the checks of ``step``, whose Arazzo pointer is ``pointer``.

        Args:
            step: The workflow step.
            pointer: Its JSON Pointer in the Arazzo document.
            status_only: Whether the trace kept only the call's method, path and status, so that
                what reads a header, the query or a body is *unchecked*.
        """
        self.step = step
        self.pointer = pointer
        self.status_only = status_only
        self.findings: List[Finding] = []
        self.unchecked: List[Unchecked] = []
        self.checked: List[str] = []
        self.criteria: List[Dict[str, Any]] = []
        self.dataflow: List[Dict[str, Any]] = []
        self.outputs: Dict[str, Any] = {}

    def _mark(self, part: str) -> None:
        """Note that ``part`` judged something."""
        if part not in self.checked:
            self.checked.append(part)

    def add(self, code: str, message: str, exchange_pointer: str, spec_pointer: str, **values: Any) -> None:
        """Record a finding about this step.

        Args:
            code: A registered ``workflow.*`` code.
            message: One sentence.
            exchange_pointer: JSON Pointer into the step's exchange.
            spec_pointer: JSON Pointer into the Arazzo document.
            **values: ``expected`` / ``actual``.
        """
        self.findings.append(
            Finding.of(
                code,
                message,
                exchange_pointer=exchange_pointer,
                spec_pointer=spec_pointer,
                step=self.step.step_id,
                **values,
            )
        )

    def skip(self, part: str, exchange_pointer: str, reason: str, spec_pointer: Optional[str] = None) -> None:
        """Record something that could not be checked."""
        self.unchecked.append(Unchecked(part, exchange_pointer, reason, spec_pointer))

    # ------------------------------------------------------------------------------- criteria

    def check_criteria(self, context: ExpressionContext) -> None:
        """Judge the step's success criteria against the recorded response.

        Args:
            context: The step's recorded request and response.
        """
        declared = [item for item in self.step.success_criteria] if isinstance(self.step.success_criteria, list) else []
        implicit = not declared
        for position, raw in enumerate(declared or [dict(IMPLICIT_CRITERION)]):
            where = self.pointer if implicit else f"{self.pointer}/successCriteria/{position}"
            if self.status_only and _reads_unrecorded(raw):
                self.criteria.append(_unrecorded_criterion(raw))
                self.skip("criteria", "/response", f"`{_condition(raw)}` was not evaluated. {_NOT_RECORDED}.", where)
                continue
            result = evaluate_criterion(raw, context, implicit=implicit)
            outcome = result.outcome if result.outcome in (CRITERION_PASSED, CRITERION_FAILED) else VERDICT_UNCHECKED
            entry: Dict[str, Any] = {
                "condition": result.condition,
                "type": result.type,
                "outcome": outcome,
                "expected": result.expected,
                "implicit": result.implicit,
            }
            for key, value in (("context", result.context), ("actual", result.actual), ("message", result.message)):
                if value is not None:
                    entry[key] = value
            self.criteria.append(entry)
            if result.outcome == CRITERION_PASSED:
                self._mark("criteria")
            elif result.outcome == CRITERION_FAILED:
                self._mark("criteria")
                label = "the implicit 2XX status check" if implicit else f"`{result.condition}`"
                self.add(
                    CODE_CRITERIA_FAILED,
                    f"Step `{self.step.step_id}`: {label} does not hold: {result.message}",
                    "/response",
                    where,
                    expected=result.expected,
                    actual=result.actual,
                )
            else:
                self.skip("criteria", "/response", f"`{result.condition}` was not evaluated: {result.message}", where)

    # ------------------------------------------------------------------------------ data flow

    def _flow(
        self,
        what: str,
        expression: Any,
        outcome: str,
        exchange_pointer: str,
        spec_pointer: str,
        **values: Any,
    ) -> None:
        """Add one row to the step's data-flow table.

        Args:
            what: How a message names the value (``path parameter `id```).
            expression: The declared value, as the workflow writes it.
            outcome: ``passed`` (the same value was sent), ``failed`` or ``unchecked``.
            exchange_pointer: Where the value was (or would have been) sent.
            spec_pointer: Where the step declares it.
            **values: ``sent``, ``expected``, ``actual``, ``credential`` or ``message``, when they apply.
        """
        self.dataflow.append(
            {
                "target": what.replace("`", ""),
                "expression": expression if isinstance(expression, str) else json.dumps(expression, ensure_ascii=False),
                "outcome": outcome,
                "exchangePointer": exchange_pointer,
                "specPointer": spec_pointer,
                **values,
            }
        )

    def _compare(
        self,
        what: str,
        expression: Any,
        expected: Any,
        actual: Any,
        *,
        sent: bool,
        exchange_pointer: str,
        spec_pointer: str,
        secret: bool,
    ) -> None:
        """Compare one value the workflow passes with the one that was sent.

        Args:
            what: How a message names the value (``path parameter `id```).
            expression: The declared value, as the workflow writes it.
            expected: The value the expression gives.
            actual: The value that was sent.
            sent: Whether anything was sent in that place.
            exchange_pointer: Where it was (or would have been) sent.
            spec_pointer: Where the step declares it.
            secret: Whether the value is a credential, which is never rendered.
        """
        self._mark("dataflow")
        same = sent and _same(expected, actual)
        values: Dict[str, Any] = {} if secret else {"expected": expected}
        if sent and not secret:
            values["actual"] = actual
        # The table lists equal values too, so it hides more than a finding does: also a value whose
        # place or expression names a secret (`$steps.login.outputs.token` sent as `/auth/value`).
        hidden = secret or _names_secret(exchange_pointer) or _names_secret(expression)
        self._flow(
            what,
            expression,
            CRITERION_PASSED if same else CRITERION_FAILED,
            exchange_pointer,
            spec_pointer,
            sent=sent,
            **({"credential": True} if hidden else values),
        )
        if same:
            return
        step_id = self.step.step_id
        if not sent:
            message = f"Step `{step_id}`: {what} was not sent; the workflow passes a value there"
        elif secret:
            message = f"Step `{step_id}`: {what} is not the value the workflow passes (a credential: values not shown)"
        else:
            message = f"Step `{step_id}`: {what} was sent as {_show(actual)}, but the workflow passes {_show(expected)}"
        self.add(CODE_DATAFLOW_MISMATCH, message, exchange_pointer, spec_pointer, **values)

    def _expected(
        self, what: str, value: Any, context: ExpressionContext, exchange_pointer: str, spec_pointer: str
    ) -> Any:
        """Evaluate a declared value, or record why it cannot be and return :data:`_UNRESOLVED`."""
        try:
            return resolve_value(value, context)
        except ExpressionError as exc:
            reason = f"The value the workflow passes cannot be worked out: {exc}"
            self.skip("dataflow", exchange_pointer, reason, spec_pointer)
            self._flow(what, value, VERDICT_UNCHECKED, exchange_pointer, spec_pointer, message=reason)
            return _UNRESOLVED

    def check_parameters(
        self,
        workflow_parameters: Sequence[Tuple[Any, str]],
        exchange: Mapping[str, Any],
        resolution: Resolution,
        context: ExpressionContext,
        components: Mapping[str, Any],
    ) -> None:
        """Compare every parameter the step takes from an expression with what was sent.

        Args:
            workflow_parameters: The workflow's own parameters, each with its Arazzo pointer.
            exchange: The step's exchange.
            resolution: Where it landed (for path parameters).
            context: What the expressions may read.
            components: The Arazzo document's ``components``.
        """
        own = self.step.parameters if isinstance(self.step.parameters, list) else []
        declared: Dict[Tuple[str, str], Tuple[Any, str]] = {}
        entries = list(workflow_parameters) + [(raw, f"{self.pointer}/parameters/{i}") for i, raw in enumerate(own)]
        for raw, where in entries:
            try:
                parameter = resolve_parameter(raw, components)
            except ValueError as exc:
                self.skip("dataflow", "/request", f"A parameter of the step cannot be read: {exc}", where)
                continue
            declared[(parameter["name"], parameter["in"])] = (parameter["value"], where)

        request = _mapping(exchange.get("request"))
        headers = _pairs(request.get("headers"))
        query = _query(request)
        cookies = _cookies(request)
        for (name, location), (value, where) in declared.items():
            if not has_expression(value):
                continue
            what = f"{location} parameter `{name}`"
            if self.status_only and location != "path":
                reason = f"{what}: {_NOT_RECORDED}"
                self.skip("dataflow", "/request", reason, f"{where}/value")
                self._flow(what, value, VERDICT_UNCHECKED, "/request", f"{where}/value", message=reason)
                continue
            pointer, actual, sent, secret = "/request", None, False, False
            if location == "path":
                pointer = "/request/url" if request.get("url") else "/request/path"
                sent = name in resolution.path_parameters
                actual = unquote(resolution.path_parameters.get(name, ""))
            elif location == "query":
                secret = is_credential_query(name)
                found = next((item for item in query if item[1] == name), None)
                if found:
                    pointer, _, actual = found
                    sent = True
                else:
                    pointer = "/request/query"
            elif location == "header":
                secret = is_credential_header(name)
                found_header = next((item for item in headers if item[1].lower() == name.lower()), None)
                if found_header:
                    pointer, actual, sent = f"/request/headers/{found_header[0]}/value", found_header[2], True
                else:
                    pointer = "/request/headers"
            else:
                secret = True
                if name in cookies:
                    pointer, actual = cookies[name]
                    sent = True
                else:
                    pointer = "/request/headers"
            expected = self._expected(what, value, context, pointer, f"{where}/value")
            if expected is _UNRESOLVED:
                continue
            self._compare(
                what,
                value,
                wire_value(expected),
                actual,
                sent=sent,
                exchange_pointer=pointer,
                spec_pointer=f"{where}/value",
                secret=secret,
            )

    def check_body(self, exchange: Mapping[str, Any], context: ExpressionContext) -> None:
        """Compare the payload values the step takes from an expression with the recorded body.

        Args:
            exchange: The step's exchange.
            context: What the expressions may read.
        """
        declared = _mapping(_mapping(self.step.extras).get("requestBody"))
        payload = declared.get("payload")
        replacements = [item for item in declared.get("replacements") or [] if isinstance(item, Mapping)]
        if not has_expression(payload) and not any(has_expression(item.get("value")) for item in replacements):
            return
        where = f"{self.pointer}/requestBody"
        if self.status_only:
            self.skip("dataflow", "/request", f"The request body: {_NOT_RECORDED}", where)
            return
        body = _mapping(_mapping(exchange.get("request")).get("body"))
        if not body:
            self._compare(
                "the request body",
                "requestBody",
                None,
                None,
                sent=False,
                exchange_pointer="/request",
                spec_pointer=where,
                secret=False,
            )
            return
        if "json" not in body:
            if isinstance(payload, str) and has_expression(payload) and "text" in body:
                expected = self._expected(
                    "the request body", payload, context, "/request/body/text", f"{where}/payload"
                )
                if expected is not _UNRESOLVED:
                    self._compare(
                        "the request body",
                        payload,
                        wire_value(expected),
                        body["text"],
                        sent=True,
                        exchange_pointer="/request/body/text",
                        spec_pointer=f"{where}/payload",
                        secret=False,
                    )
                return
            self.skip(
                "dataflow",
                "/request/body",
                "The recorded request body is not JSON, so its values were not compared",
                where,
            )
            return

        for tokens, value in _expression_leaves(payload, ()):
            self._body_value(body["json"], tokens, value, context, f"{where}/payload" + _pointer(tokens))
        for position, replacement in enumerate(replacements):
            target = replacement.get("target")
            spec_pointer = f"{where}/replacements/{position}"
            if not has_expression(replacement.get("value")):
                continue
            text = target[1:] if isinstance(target, str) and target.startswith("#") else target
            if not isinstance(text, str) or not (text == "" or text.startswith("/")):
                self.skip(
                    "dataflow",
                    "/request/body",
                    f"The replacement target {target!r} is not a JSON Pointer",
                    spec_pointer,
                )
                continue
            tokens = tuple(part.replace("~1", "/").replace("~0", "~") for part in text.split("/")[1:])
            self._body_value(body["json"], tokens, replacement.get("value"), context, f"{spec_pointer}/value")

    def _body_value(
        self, body: Any, tokens: Tuple[str, ...], value: Any, context: ExpressionContext, spec_pointer: str
    ) -> None:
        """Compare one declared body value with the recorded body at the same place."""
        pointer = _pointer(tokens)
        exchange_pointer = "/request/body/json" + pointer
        what = f"body value `{pointer or '/'}`"
        expected = self._expected(what, value, context, exchange_pointer, spec_pointer)
        if expected is _UNRESOLVED:
            return
        try:
            actual, sent = resolve_json_pointer(body, pointer), True
        except ExpressionError:
            actual, sent = None, False
        name = tokens[-1] if tokens else ""
        self._compare(
            what,
            value,
            expected,
            actual,
            sent=sent,
            exchange_pointer=exchange_pointer,
            spec_pointer=spec_pointer,
            secret=_names_secret(name),
        )

    # -------------------------------------------------------------------------------- outputs

    def check_outputs(self, context: ExpressionContext) -> None:
        """Evaluate the step's declared outputs; each must resolve.

        Args:
            context: The step's recorded request and response.
        """
        for name, expression in _mapping(self.step.outputs).items():
            if self.status_only and isinstance(expression, str) and _UNRECORDED_EXPRESSION.search(expression):
                where = f"{self.pointer}/outputs/{_escape(name)}"
                self.skip("outputs", "/response", f"Output `{name}`: {_NOT_RECORDED}", where)
                continue
            self._mark("outputs")
            try:
                self.outputs[str(name)] = resolve_value(expression, context)
            except ExpressionError as exc:
                self.add(
                    CODE_OUTPUTS_UNRESOLVED,
                    f"Step `{self.step.step_id}`: output `{name}` cannot be read from the recorded exchange: {exc}",
                    "/response",
                    f"{self.pointer}/outputs/{_escape(name)}",
                    expected=expression if isinstance(expression, str) else None,
                )


def _names_secret(value: Any) -> bool:
    """Whether a field name, pointer or declared value names a secret (:data:`_SECRET_WORDS`).

    Args:
        value: The text, or a declared value (read as its JSON text).

    Returns:
        ``True`` when one of the words is in it, ignoring case and punctuation.
    """
    text = value if isinstance(value, str) else json.dumps(value)
    plain = "".join(ch for ch in text.lower() if ch.isalnum())
    return any(word in plain for word in _SECRET_WORDS)


#: Marks a declared value whose expression could not be evaluated.
_UNRESOLVED = object()


def _condition(raw: Any) -> str:
    """A criterion's ``condition`` as written (``""`` when it has none)."""
    condition = _mapping(raw).get("condition")
    return condition if isinstance(condition, str) else ""


def _reads_unrecorded(raw: Any) -> bool:
    """Whether a success criterion reads a header, the query or a body (its condition or context).

    Args:
        raw: The criterion as the workflow declares it.

    Returns:
        ``True`` when a status-only trace cannot evaluate it.
    """
    criterion = _mapping(raw)
    return any(
        isinstance(text, str) and bool(_UNRECORDED_EXPRESSION.search(text))
        for text in (criterion.get("condition"), criterion.get("context"))
    )


def _criterion_type(value: Any) -> str:
    """A criterion's type name: the string, or the ``type`` of a criterion-expression-type object."""
    if isinstance(value, Mapping):
        value = value.get("type")
    return value if isinstance(value, str) and value else "simple"


def _unrecorded_criterion(raw: Any) -> Dict[str, Any]:
    """The report entry of a criterion a status-only trace cannot evaluate."""
    criterion = _mapping(raw)
    entry: Dict[str, Any] = {
        "condition": _condition(raw),
        "type": _criterion_type(criterion.get("type")),
        "outcome": VERDICT_UNCHECKED,
        "expected": _condition(raw),
        "implicit": False,
        "message": _NOT_RECORDED,
    }
    if isinstance(criterion.get("context"), str):
        entry["context"] = criterion["context"]
    return entry


class _KeptCheck:
    """One side's operation check, cut down to what a status-only trace kept.

    Findings about anything but the path and the status become *unchecked* parts, with the reason;
    the shape is what :func:`app.contract_check_policy.judge_exchange` reads (``findings``,
    ``unchecked``, ``checked``).
    """

    def __init__(self, check: Any) -> None:
        """Split ``check``'s findings into the kept ones and the not-recorded ones."""
        self.findings = [f for f in check.findings if f.code in _STATUS_ONLY_CODES]
        self.unchecked = list(check.unchecked) + [
            Unchecked(f.part, f.exchange_pointer, f"`{f.code}`: {_NOT_RECORDED}", f.spec_pointer)
            for f in check.findings
            if f.code not in _STATUS_ONLY_CODES
        ]
        self.checked = bool(check.checked)


def _pointer(tokens: Sequence[str]) -> str:
    """The JSON Pointer of ``tokens``."""
    return "".join("/" + _escape(token) for token in tokens)


def _expression_leaves(value: Any, tokens: Tuple[str, ...]) -> List[Tuple[Tuple[str, ...], Any]]:
    """Every string of a payload that holds a runtime expression, with its place.

    Args:
        value: The payload (or a part of it).
        tokens: The place of ``value`` in the payload.

    Returns:
        ``(tokens, string)`` pairs in document order.
    """
    if isinstance(value, str):
        return [(tokens, value)] if has_expression(value) else []
    if isinstance(value, Mapping):
        return [leaf for key, item in value.items() for leaf in _expression_leaves(item, tokens + (str(key),))]
    if isinstance(value, list):
        return [leaf for index, item in enumerate(value) for leaf in _expression_leaves(item, tokens + (str(index),))]
    return []


def _same(expected: Any, actual: Any) -> bool:
    """Whether two JSON values are the same (``true`` is not ``1``)."""
    if isinstance(expected, bool) != isinstance(actual, bool):
        return False
    return bool(expected == actual)


def _show(value: Any) -> str:
    """A value as a message shows it."""
    return f"`{wire_value(value)}`"


# ------------------------------------------------------------------------------------- the report


def _counting_errors(findings: Sequence[Finding]) -> bool:
    """Whether any finding is an error no ignore rule matched."""
    return any(finding.severity == SEVERITY_ERROR and finding.ignored is None for finding in findings)


def _without_step_id(exchange: Mapping[str, Any]) -> Mapping[str, Any]:
    """The exchange as the operation check reads it: without ``stepId``."""
    return {key: value for key, value in exchange.items() if key != "stepId"}


def _order(
    mapping: TraceMapping, workflow: WorkflowRow, base: str, policy: CheckPolicy, today: date
) -> Tuple[Dict[str, Any], List[IgnoreRule]]:
    """The order-and-completeness section of the report.

    Args:
        mapping: What SCT-4.1 decided.
        workflow: The workflow.
        base: The workflow's Arazzo pointer.
        policy: The profile and ignore rules.
        today: The day of the check.

    Returns:
        ``(section, expired ignore rules that matched)``.
    """
    findings: List[Finding] = []
    unchecked: List[Unchecked] = []
    for entry in mapping.unmapped:
        pointer = f"/steps/{entry.exchange}"
        code = _UNMAPPED_CODES.get(entry.reason)
        if code is None:
            unchecked.append(Unchecked("order", pointer, entry.message, f"{base}/steps"))
            continue
        findings.append(
            Finding.of(
                code,
                entry.message,
                exchange_pointer=pointer,
                spec_pointer=f"{base}/steps",
                expected=list(entry.candidates) or None,
            )
        )
    for missing in mapping.missing:
        findings.append(
            Finding.of(
                CODE_STEP_MISSING,
                f"No call of the trace reached step `{missing.step_id}`",
                exchange_pointer="/steps",
                spec_pointer=f"{base}/steps/{missing.step_index}",
                step=missing.step_id,
            )
        )
    for unsupported in mapping.unsupported:
        reason = (
            f"Step `{unsupported.step_id}` runs another workflow, which a trace check does not follow"
            if unsupported.reason == "calls-workflow"
            else f"Step `{unsupported.step_id}` names no operation, so no call can be matched to it"
        )
        unchecked.append(Unchecked("step", "/steps", reason, f"{base}/steps/{unsupported.step_index}"))
    applied = policy.apply(findings, None, today=today)
    if _counting_errors(applied.findings):
        verdict = VERDICT_FAILED
    else:
        verdict = VERDICT_PASSED if mapping.steps else VERDICT_UNCHECKED
    section = {
        "verdict": verdict,
        "findings": [finding.to_dict() for finding in applied.findings],
        "unchecked": [entry.to_dict() for entry in unchecked],
        "unmapped": [entry.to_dict() for entry in mapping.unmapped],
        "missing": [entry.to_dict() for entry in mapping.missing],
        "unsupported": [entry.to_dict() for entry in mapping.unsupported],
    }
    return section, list(applied.expired)


def check_trace(
    trace: Mapping[str, Any],
    workflow: WorkflowRow,
    document: Mapping[str, Any],
    *,
    components: Optional[Mapping[str, Any]] = None,
    policy: Optional[CheckPolicy] = None,
    mode: str = PROVIDER,
    base_path: Optional[str] = None,
    today: Optional[date] = None,
    xml_schema: Optional[str] = None,
    xml_validator: Any = None,
) -> Dict[str, Any]:
    """Check a recorded trace against a stored workflow and the specification its steps call.

    Args:
        trace: A canonical trace (:func:`app.contract_trace.parse_trace`).
        workflow: The stored workflow (``load_arazzo_workflows``).
        document: The OpenAPI document the workflow's steps call.
        components: The Arazzo document's ``components`` (parameter and input references).
        policy: The strictness profile and ignore rules (default: ``balanced``, none).
        mode: ``provider`` or ``consumer`` — how responses are read by the operation check.
        base_path: A base path replacing the specification's servers.
        today: The day of the check, for ignore-rule expiry (default: today in UTC).
        xml_schema: The revision's XML Schema, when its source is one (SCT-2.6).
        xml_validator: Runs XML Schema validation (tests inject a fake).

    Returns:
        The report: ``format``, ``workflow``, ``profile``, ``mode``, ``basePath``, ``verdict``,
        ``summary``, ``steps`` (one entry per mapped exchange, in trace order — its verdict, the
        verdict of each check, its criteria, findings and unchecked parts), ``order`` and
        ``expiredIgnores``.
    """
    active = policy or CheckPolicy()
    day = today or datetime.now(timezone.utc).date()
    comps = dict(_mapping(components))
    index = OperationIndex.from_document(document)
    requests = RequestChecker(document, xml_schema=xml_schema, xml_validator=xml_validator)
    responses = ResponseChecker(document, xml_schema=xml_schema, xml_validator=xml_validator)
    mapping = map_trace(trace, workflow, index, base_path=base_path)
    status_only = trace.get("recorded") == RECORDED_STATUS

    base = f"/workflows/{workflow.ordinal}"
    inputs = apply_input_defaults(inputs_schema(workflow, comps), _mapping(trace.get("inputs")))
    raw_parameters = _mapping(workflow.extras).get("parameters")
    workflow_parameters = [
        (raw, f"{base}/parameters/{position}")
        for position, raw in enumerate(raw_parameters if isinstance(raw_parameters, list) else [])
    ]
    exchanges = [step for step in trace.get("steps", []) if isinstance(step, Mapping)]
    steps = list(workflow.steps)
    outputs: Dict[str, Dict[str, Any]] = {}
    expired: Dict[int, IgnoreRule] = {}
    entries: List[Dict[str, Any]] = []

    for position, mapped in enumerate(mapping.steps):
        step = steps[mapped.step_index]
        exchange = _without_step_id(exchanges[mapped.exchange])
        resolution = mapped.resolution
        check = _StepCheck(step, f"{base}/steps/{mapped.step_index}", status_only=status_only)

        # 1. The operation check — only when the call is the operation the step names.
        operation_checks: List[Any] = []
        response_key = None
        operation_verdict: Optional[str] = None
        operation_findings: List[Finding] = []
        operation_unchecked: List[Unchecked] = []
        if mapped.operation_match is False:
            called = resolution.operation
            target = step.operation_id or step.operation_ref
            check.add(
                CODE_STEP_OPERATION,
                f"The call is named step `{step.step_id}`, which calls {target}, "
                f"but it is {called.method.upper()} {called.path}"
                if called
                else f"The call is named step `{step.step_id}`, but it is not the operation that step calls",
                "/request",
                check.pointer,
                expected=target,
                actual=f"{called.method.upper()} {called.path}" if called else None,
            )
            check.skip(
                "operation", "/request", "Not checked against the step's operation: the call is another operation"
            )
        elif not resolution.resolved:
            check.skip("operation", "/request", f"The call lands on no operation: {resolution.reason}")
        else:
            if exchange.get("request"):
                operation_checks.append(requests.check(exchange, resolution))
            if exchange.get("response"):
                response_check = responses.check(exchange, resolution, mode=mode)
                response_key = response_check.response_key
                operation_checks.append(response_check)
            if status_only:
                operation_checks = [_KeptCheck(item) for item in operation_checks]
            judged = judge_exchange(exchange, resolution, operation_checks, active, today=day)
            operation_verdict = judged.verdict
            operation_findings = list(judged.findings)
            operation_unchecked = list(judged.unchecked)
            for rule in judged.expired_ignores:
                expired.setdefault(rule.index, rule)

        # 2–3. Criteria, data flow and outputs, read from the recorded exchange.
        context = _context(exchange, resolution, inputs, outputs, comps)
        check.check_criteria(context)
        if exchange.get("request"):
            check.check_parameters(workflow_parameters, exchange, resolution, context, comps)
            check.check_body(exchange, context)
        check.check_outputs(context)
        outputs[step.step_id] = check.outputs

        applied = active.apply(check.findings, resolution.operation if resolution.resolved else None, today=day)
        for rule in applied.expired:
            expired.setdefault(rule.index, rule)
        findings = operation_findings + list(applied.findings)
        if operation_verdict == VERDICT_FAILED or _counting_errors(applied.findings):
            verdict = VERDICT_FAILED
        elif operation_verdict == VERDICT_PASSED or check.checked:
            verdict = VERDICT_PASSED
        else:
            verdict = VERDICT_UNCHECKED

        following = mapping.steps[position + 1] if position + 1 < len(mapping.steps) else None
        superseded = following is not None and following.step_index == mapped.step_index and following.attempt > 1
        checks: Dict[str, str] = {}
        if operation_verdict is not None:
            checks["operation"] = operation_verdict
        for part in ("criteria", "dataflow", "outputs"):
            part_findings = [f for f in applied.findings if f.part == part]
            if part in check.checked or part_findings:
                checks[part] = VERDICT_FAILED if _counting_errors(part_findings) else VERDICT_PASSED
            elif any(entry.part == part for entry in check.unchecked):
                checks[part] = VERDICT_UNCHECKED
        entry: Dict[str, Any] = {
            "exchange": mapped.exchange,
            "stepId": mapped.step_id,
            "attempt": mapped.attempt,
            "superseded": superseded,
            "verdict": verdict,
            "checks": checks,
            "resolution": resolution.to_dict(),
            "criteria": check.criteria,
            "dataflow": check.dataflow,
            "outputs": sorted(check.outputs),
            "findings": [finding.to_dict() for finding in findings],
            "unchecked": [item.to_dict() for item in operation_unchecked + check.unchecked],
        }
        if response_key is not None:
            entry["responseKey"] = response_key
        entries.append(entry)

    order, order_expired = _order(mapping, workflow, base, active, day)
    for rule in order_expired:
        expired.setdefault(rule.index, rule)

    counting = [entry for entry in entries if not entry["superseded"]]
    by_verdict = {name: 0 for name in (VERDICT_PASSED, VERDICT_FAILED, VERDICT_UNCHECKED)}
    for entry in counting:
        by_verdict[entry["verdict"]] += 1
    by_code: Dict[str, int] = {}
    for finding in [f for entry in counting for f in entry["findings"]] + order["findings"]:
        if "ignored" not in finding:
            by_code[finding["code"]] = by_code.get(finding["code"], 0) + 1
    if by_verdict[VERDICT_FAILED] or order["verdict"] == VERDICT_FAILED:
        overall = VERDICT_FAILED
    else:
        overall = VERDICT_PASSED if by_verdict[VERDICT_PASSED] else VERDICT_UNCHECKED
    return {
        "format": REPORT_FORMAT,
        "workflow": workflow.workflow_id,
        "profile": active.profile,
        "mode": mode,
        "basePath": base_path,
        "verdict": overall,
        **({"recorded": RECORDED_STATUS} if status_only else {}),
        "summary": {
            "exchanges": len(exchanges),
            "steps": len(counting),
            "superseded": len(entries) - len(counting),
            "byVerdict": by_verdict,
            "byCode": dict(sorted(by_code.items())),
        },
        "steps": entries,
        "order": order,
        "expiredIgnores": [expired[key].to_dict() for key in sorted(expired)],
    }
