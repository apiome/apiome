"""The trace document and step mapping — SCT-4.1 (#7392).

A workflow is a chain, so checking a recorded run of it needs the calls **in order** and a way to say
which call was which step. A **trace** (``apiome.contract.trace/v1``) is that::

    {
      "format": "apiome.contract.trace/v1",         # optional on input, always written
      "workflow": {"id": "checkout", "revision": "3"},   # or just "checkout"
      "inputs": {"sku": "A-1"},                     # the workflow's inputs for this run
      "recorded": "status",                         # optional: only method, path and status kept
      "steps": [                                    # ordered; each is an exchange (SCT-1.3)
        {"stepId": "createCart", "request": {...}, "response": {...}},
        {"request": {...}, "response": {...}}       # no stepId: mapped from what it called
      ]
    }

``recorded`` says how much of each call the trace kept. Left out, it is everything a call carried.
``"status"`` (:data:`RECORDED_STATUS`) is a trace rebuilt from the evidence of an ``apiome arazzo run``
(SCT-4.4), which keeps each step's method, path and status and never its headers, query or bodies:
the check engine then leaves what was not kept *unchecked* instead of reading it as missing.

A HAR capture is accepted as a trace too (:func:`parse_trace_input`): its entries, in order, with
the HAR filters, become the steps; the workflow is named by the caller.

**Mapping** (:func:`map_trace`) decides which workflow step each exchange is:

* an exchange with a ``stepId`` is that step (an unknown ``stepId`` is reported);
* any other exchange is resolved against the specification (SCT-2.1) and matched to the steps the
  walk expects *next*. The walk starts at the workflow's first step. After a step the expected
  steps are: the next step in order (unless an unconditional ``onSuccess`` action says otherwise);
  the target of every ``goto`` of its ``onSuccess`` / ``onFailure`` actions; and the step itself
  again for a ``retry`` (up to its ``retryLimit``, default 1, as ``apiome arazzo run``). A step that
  calls another workflow (``workflowId``), or that names no operation, can never be matched — the
  walk passes through it and it is reported as ``unsupported``.
* an exchange that matches exactly one expected step is mapped to it; one that matches none is
  ``unmapped`` with the reason (``out-of-order``, ``no-step``, ``after-end``, ``unresolved-operation``,
  ``unknown-step``); one that matches several is ``ambiguous`` — **never guessed**. The walk does
  not move on an unmapped or ambiguous exchange.
* a step that no exchange reached is ``missing``, unless a ``goto`` branch jumped over it.

Everything here is pure and deterministic: the same trace, workflow and specification always give the
same mapping. The step checks (SCT-4.2) read the mapping this produces.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple, Union

from .arazzo_workflow_persistence import OperationTarget, WorkflowRow, WorkflowStepRow, parse_operation_ref
from .contract_check_resolve import OperationIndex, OperationRef, Resolution, resolve_exchange
from .contract_exchange import MAX_EXCHANGES, PROTOCOL_HTTP, ExchangeParseError, Json, normalize_exchange
from .contract_exchange_har import HarFilters, is_har_text, iter_har_exchanges

__all__ = [
    "FORMAT",
    "RECORDED_STATUS",
    "MappedStep",
    "MissingStep",
    "TraceMapping",
    "UnmappedExchange",
    "UnsupportedStep",
    "map_trace",
    "parse_trace",
    "parse_trace_input",
]

#: The trace document's ``format``.
FORMAT = "apiome.contract.trace/v1"

# Why an exchange is not mapped.
REASON_OUT_OF_ORDER = "out-of-order"
REASON_NO_STEP = "no-step"
REASON_AFTER_END = "after-end"
REASON_UNRESOLVED = "unresolved-operation"
REASON_UNKNOWN_STEP = "unknown-step"
REASON_AMBIGUOUS = "ambiguous"
REASON_NO_STEPS = "no-steps"

#: ``retryLimit`` when an action gives none — what ``apiome arazzo run`` does.
DEFAULT_RETRY_LIMIT = 1

#: ``recorded`` of a trace that kept only each call's method, path and status (SCT-4.4).
RECORDED_STATUS = "status"

_TRACE_KEYS = ("format", "workflow", "inputs", "recorded", "steps")
_WORKFLOW_KEYS = ("id", "revision")


# ------------------------------------------------------------------------------------------ parsing


def _fail(message: str, location: str, code: str = "INPUT_MALFORMED") -> ExchangeParseError:
    """An error about the value at ``location``."""
    return ExchangeParseError(f"{location}: {message}", code=code, location=location)


def _workflow_ref(value: Any) -> Json:
    """Read the ``workflow`` member: a workflow id, or ``{"id", "revision"}``.

    Args:
        value: The member as written.

    Returns:
        ``{"id": str}`` plus ``"revision"`` when one was given.

    Raises:
        ExchangeParseError: When it is neither, has an unknown key or an empty id.
    """
    if isinstance(value, str):
        value = {"id": value}
    if not isinstance(value, Mapping):
        raise _fail("`workflow` must be a workflow id or {id, revision}", "workflow")
    unknown = sorted(set(value) - set(_WORKFLOW_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", f"workflow.{unknown[0]}")
    ident = value.get("id")
    if not isinstance(ident, str) or not ident.strip():
        raise _fail("`id` must be the workflow's id", "workflow.id")
    ref: Json = {"id": ident.strip()}
    if "revision" in value:
        revision = value["revision"]
        if isinstance(revision, bool) or not isinstance(revision, (str, int)) or not str(revision).strip():
            raise _fail("`revision` must be a revision reference", "workflow.revision")
        ref["revision"] = str(revision).strip()
    return ref


def parse_trace(value: Any) -> Json:
    """Validate a trace document and return it in canonical form.

    Args:
        value: The parsed JSON (or YAML) trace.

    Returns:
        ``{"format", "workflow", "inputs", "steps"}`` — ``steps`` each a canonical exchange
        (:func:`~app.contract_exchange.normalize_exchange`) with ``stepId`` first when it had one —
        plus ``recorded`` when the trace kept only each call's status (:data:`RECORDED_STATUS`).

    Raises:
        ExchangeParseError: Naming the offending field (``steps[2].stepId``); ``LIMIT_EXCEEDED``
            above :data:`~app.contract_exchange.MAX_EXCHANGES` steps.
    """
    if not isinstance(value, Mapping):
        raise _fail("a trace must be a JSON object", "trace")
    unknown = sorted(set(value) - set(_TRACE_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", unknown[0])
    if "format" in value and value["format"] != FORMAT:
        raise _fail(f"`format` must be {FORMAT}", "format", code="FORMAT_MISMATCH")
    if "workflow" not in value:
        raise _fail("a trace names the workflow it ran", "workflow")
    inputs = value.get("inputs", {})
    if not isinstance(inputs, Mapping):
        raise _fail("`inputs` must be an object", "inputs")
    recorded = value.get("recorded")
    if recorded is not None and recorded != RECORDED_STATUS:
        raise _fail(f"`recorded` is `{RECORDED_STATUS}` or left out", "recorded")
    steps = value.get("steps")
    if not isinstance(steps, list) or not steps:
        raise _fail("`steps` must be a list with at least one exchange", "steps")
    if len(steps) > MAX_EXCHANGES:
        raise ExchangeParseError(
            f"The trace holds {len(steps):,} steps; a trace holds at most {MAX_EXCHANGES:,}.",
            code="LIMIT_EXCEEDED",
            location="steps",
        )
    canonical: List[Json] = []
    for index, raw in enumerate(steps):
        where = f"steps[{index}]"
        if not isinstance(raw, Mapping):
            raise _fail("a step must be a JSON object", where)
        body = {key: item for key, item in raw.items() if key != "stepId"}
        step: Json = {}
        if "stepId" in raw:
            step_id = raw["stepId"]
            if not isinstance(step_id, str) or not step_id.strip():
                raise _fail("`stepId` must be the workflow step's id", f"{where}.stepId")
            step["stepId"] = step_id.strip()
        exchange = normalize_exchange(body, where=where, index=index)
        if exchange["protocol"] != PROTOCOL_HTTP:
            raise _fail("a step is an HTTP call; a trace holds no other `protocol`", f"{where}.protocol")
        step.update(exchange)
        canonical.append(step)
    trace: Json = {"format": FORMAT, "workflow": _workflow_ref(value["workflow"]), "inputs": dict(inputs)}
    if recorded is not None:
        trace["recorded"] = recorded
    trace["steps"] = canonical
    return trace


def parse_trace_input(
    data: Union[bytes, str],
    *,
    workflow: Any = None,
    inputs: Optional[Mapping[str, Any]] = None,
    har_filters: Optional[HarFilters] = None,
) -> Json:
    """Read a trace from JSON text or from a HAR capture.

    Args:
        data: A trace document (JSON), or a HAR capture.
        workflow: The workflow id (or ``{id, revision}``) — required for a HAR, which cannot say
            which workflow it ran; for a JSON trace it overrides nothing and must be left out.
        inputs: The workflow's inputs, for a HAR.
        har_filters: Which HAR entries to keep (a HAR only).

    Returns:
        The canonical trace (:func:`parse_trace`).

    Raises:
        ExchangeParseError: ``OPTION_INVALID`` for ``workflow`` / ``inputs`` / filters that do not
            fit the input, or whatever the readers raise.
    """
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    if is_har_text(text.lstrip("﻿").lstrip()):
        if workflow is None:
            raise ExchangeParseError(
                "A HAR capture does not say which workflow it ran; name it with `workflow`",
                code="OPTION_INVALID",
                location="workflow",
            )
        exchanges = list(iter_har_exchanges(data, har_filters))
        if not exchanges:
            raise ExchangeParseError("No HAR entry matched the filters", code="INPUT_MALFORMED")
        return parse_trace({"workflow": workflow, "inputs": dict(inputs or {}), "steps": exchanges})
    if workflow is not None or inputs is not None or har_filters is not None:
        raise ExchangeParseError(
            "`workflow`, `inputs` and entry filters apply to a HAR capture; a trace document holds its own",
            code="OPTION_INVALID",
        )
    try:
        document = json.loads(text.lstrip("﻿"))
    except ValueError as exc:
        raise ExchangeParseError(f"The trace is not valid JSON: {exc}", code="INPUT_MALFORMED") from exc
    return parse_trace(document)


# ------------------------------------------------------------------------------------ result types


@dataclass(frozen=True)
class MappedStep:
    """One exchange mapped to a workflow step.

    Attributes:
        exchange: The exchange's 0-based position in the trace.
        step_id: The workflow step it is.
        step_index: The step's 0-based position in the workflow.
        attempt: 1 for the first time this step was reached, 2 for its first retry, …
        explicit: True when the trace named the step (``stepId``); False when it was matched.
        operation_match: Whether the exchange's own operation is the one the step names — ``None``
            when either cannot be told (the exchange resolved to no operation, or the step names none).
        resolution: Where the exchange landed in the specification.
    """

    exchange: int
    step_id: str
    step_index: int
    attempt: int
    explicit: bool
    operation_match: Optional[bool]
    resolution: Resolution

    def to_dict(self) -> Json:
        """The JSON form of the entry."""
        data: Json = {
            "exchange": self.exchange,
            "stepId": self.step_id,
            "attempt": self.attempt,
            "explicit": self.explicit,
            "operationMatch": self.operation_match,
        }
        if self.resolution.operation is not None:
            data["operation"] = self.resolution.operation.to_dict()
        return data


@dataclass(frozen=True)
class UnmappedExchange:
    """An exchange no single step could be chosen for.

    Attributes:
        exchange: Its 0-based position in the trace.
        reason: ``out-of-order``, ``no-step``, ``after-end``, ``unresolved-operation``,
            ``unknown-step``, ``ambiguous`` or ``no-steps``.
        message: One sentence a person can act on.
        candidates: For ``out-of-order`` the steps its operation belongs to; for ``ambiguous`` the
            steps that tie.
    """

    exchange: int
    reason: str
    message: str
    candidates: Tuple[str, ...] = ()

    def to_dict(self) -> Json:
        """The JSON form of the entry."""
        data: Json = {"exchange": self.exchange, "reason": self.reason, "message": self.message}
        if self.candidates:
            data["candidates"] = list(self.candidates)
        return data


@dataclass(frozen=True)
class MissingStep:
    """A step of the workflow no exchange reached.

    Attributes:
        step_id: The step.
        step_index: Its 0-based position in the workflow.
    """

    step_id: str
    step_index: int

    def to_dict(self) -> Json:
        """The JSON form of the entry."""
        return {"stepId": self.step_id, "index": self.step_index, "reason": "not-called"}


@dataclass(frozen=True)
class UnsupportedStep:
    """A step that can never be matched to an exchange.

    Attributes:
        step_id: The step.
        step_index: Its 0-based position in the workflow.
        reason: ``calls-workflow`` (it runs another workflow — unsupported, as in ``apiome arazzo
            run``) or ``no-operation`` (it names no operation).
    """

    step_id: str
    step_index: int
    reason: str

    def to_dict(self) -> Json:
        """The JSON form of the entry."""
        return {"stepId": self.step_id, "index": self.step_index, "reason": self.reason}


@dataclass
class TraceMapping:
    """What :func:`map_trace` decided.

    Attributes:
        workflow_id: The workflow mapped against.
        steps: Mapped exchanges, in trace order.
        unmapped: Exchanges that could not be mapped (including ambiguous ones), in trace order.
        missing: Steps nothing reached, in workflow order.
        unsupported: Steps that cannot be matched, in workflow order.
        resolutions: Every exchange's resolution, by position (for the step checks).
    """

    workflow_id: str
    steps: List[MappedStep] = field(default_factory=list)
    unmapped: List[UnmappedExchange] = field(default_factory=list)
    missing: List[MissingStep] = field(default_factory=list)
    unsupported: List[UnsupportedStep] = field(default_factory=list)
    resolutions: List[Resolution] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """True when every exchange was mapped and no step is missing."""
        return not self.unmapped and not self.missing

    def to_dict(self) -> Json:
        """The JSON form of the mapping (``complete`` and the four lists)."""
        return {
            "workflow": self.workflow_id,
            "complete": self.complete,
            "steps": [step.to_dict() for step in self.steps],
            "unmapped": [entry.to_dict() for entry in self.unmapped],
            "missing": [entry.to_dict() for entry in self.missing],
            "unsupported": [entry.to_dict() for entry in self.unsupported],
        }


# ----------------------------------------------------------------------------------------- walking


def _step_target(step: WorkflowStepRow) -> Optional[OperationTarget]:
    """The operation a step names, or ``None`` when it names none or calls a workflow."""
    extras = step.extras if isinstance(step.extras, Mapping) else {}
    if isinstance(extras.get("workflowId"), str) and extras["workflowId"]:
        return None
    target = parse_operation_ref(operation_ref=step.operation_ref, operation_id=step.operation_id)
    return None if target.is_empty else target


def _is_target(target: OperationTarget, operation: OperationRef) -> bool:
    """Whether ``operation`` is the one ``target`` names (operationId, or route and method)."""
    if target.operation_id:
        return operation.operation_id == target.operation_id
    if target.http_path != operation.path:
        return False
    return target.http_method is None or target.http_method.lower() == operation.method.lower()


def _actions(value: Any) -> List[Mapping[str, Any]]:
    """The action objects of an ``onSuccess`` / ``onFailure`` list."""
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


class _Walk:
    """The walk over one workflow: which steps may come next after each step.

    Attributes:
        steps: The workflow's steps in order.
    """

    def __init__(self, workflow: WorkflowRow) -> None:
        """Index the workflow's steps and their targets."""
        self.workflow = workflow
        self.steps: Sequence[WorkflowStepRow] = list(workflow.steps)
        self.by_id: Dict[str, int] = {}
        for index, step in enumerate(self.steps):
            self.by_id.setdefault(step.step_id, index)
        self.targets: List[Optional[OperationTarget]] = [_step_target(step) for step in self.steps]

    def _success_actions(self, index: int) -> List[Mapping[str, Any]]:
        """A step's ``onSuccess`` actions, or the workflow's ``successActions`` when it has none."""
        own = _actions((self.steps[index].extras or {}).get("onSuccess"))
        return own or _actions((self.workflow.extras or {}).get("successActions"))

    def _failure_actions(self, index: int) -> List[Mapping[str, Any]]:
        """A step's ``onFailure`` actions, or the workflow's ``failureActions`` when it has none."""
        own = _actions(self.steps[index].on_failure)
        return own or _actions((self.workflow.extras or {}).get("failureActions"))

    def _action_targets(
        self, index: int, actions: Sequence[Mapping[str, Any]], attempts: Mapping[int, int], *, limited: bool
    ) -> Set[int]:
        """The steps the ``goto`` and ``retry`` actions lead to.

        Args:
            index: The step the actions belong to.
            actions: Its actions.
            attempts: How many times each step has been mapped in a row.
            limited: Whether ``retryLimit`` applies (it does not while looking past a step that
                cannot be matched).

        Returns:
            Step indexes; ``end`` and a ``goto`` into another workflow lead nowhere.
        """
        out: Set[int] = set()
        for action in actions:
            kind = action.get("type")
            if kind == "goto" and isinstance(action.get("stepId"), str) and action["stepId"] in self.by_id:
                out.add(self.by_id[action["stepId"]])
            elif kind == "retry":
                limit = action.get("retryLimit")
                if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                    limit = DEFAULT_RETRY_LIMIT
                named = action.get("stepId")
                destination = self.by_id.get(named, index) if isinstance(named, str) else index
                if not limited or attempts.get(destination, 0) <= limit:
                    out.add(destination)
        return out

    def successors(self, index: int, attempts: Mapping[int, int], *, limited: bool = True) -> Set[int]:
        """Which steps may follow ``index``.

        Args:
            index: The step just mapped (or passed through).
            attempts: Consecutive attempts per step, for ``retryLimit``.
            limited: Whether ``retryLimit`` applies.

        Returns:
            Step indexes. The next step in order follows unless an unconditional ``onSuccess``
            action takes the step somewhere else; ``goto`` and ``retry`` targets of either action
            list follow whichever criteria they carry, because the walk does not evaluate criteria
            (SCT-4.2 does).
        """
        success = self._success_actions(index)
        out = self._action_targets(index, success, attempts, limited=limited)
        out |= self._action_targets(index, self._failure_actions(index), attempts, limited=limited)
        if not any(not action.get("criteria") for action in success) and index + 1 < len(self.steps):
            out.add(index + 1)
        return out

    def expect(self, starts: Set[int], attempts: Mapping[int, int]) -> Tuple[List[int], Set[int]]:
        """Expand ``starts`` through steps that cannot be matched.

        Args:
            starts: Steps that may come next.
            attempts: Consecutive attempts per step.

        Returns:
            ``(matchable steps in order, steps passed through)``.
        """
        matchable: Set[int] = set()
        passed: Set[int] = set()
        queue = sorted(starts)
        while queue:
            index = queue.pop(0)
            if index in matchable or index in passed:
                continue
            if self.targets[index] is not None:
                matchable.add(index)
            else:
                passed.add(index)
                queue.extend(sorted(self.successors(index, attempts, limited=False)))
        return sorted(matchable), passed


def _step_label(walk: _Walk, index: int) -> str:
    """The step's id."""
    return walk.steps[index].step_id


def map_trace(
    trace: Mapping[str, Any],
    workflow: WorkflowRow,
    index: OperationIndex,
    *,
    base_path: Optional[str] = None,
    match_host: bool = False,
) -> TraceMapping:
    """Decide which workflow step each exchange of a trace is.

    Args:
        trace: A canonical trace (:func:`parse_trace`).
        workflow: The stored workflow the trace ran (``load_arazzo_workflows``).
        index: The operation index of the specification the workflow's steps call.
        base_path: The caller's base path override for resolving exchanges.
        match_host: Whether an exchange URL's host must match a server's host.

    Returns:
        The mapping — see :class:`TraceMapping`. It never guesses: an exchange several steps could
        be is reported ``ambiguous``.
    """
    walk = _Walk(workflow)
    exchanges: List[Mapping[str, Any]] = [step for step in trace.get("steps", []) if isinstance(step, Mapping)]
    result = TraceMapping(workflow_id=workflow.workflow_id)
    for position, target in enumerate(walk.targets):
        step = walk.steps[position]
        if target is None:
            extras = step.extras if isinstance(step.extras, Mapping) else {}
            reason = "calls-workflow" if extras.get("workflowId") else "no-operation"
            result.unsupported.append(UnsupportedStep(step.step_id, position, reason))

    if not walk.steps:
        for number in range(len(exchanges)):
            result.unmapped.append(
                UnmappedExchange(number, REASON_NO_STEPS, f"The workflow `{workflow.workflow_id}` has no steps")
            )
        return result

    attempts: Dict[int, int] = {}
    mapped_steps: Set[int] = set()
    skipped: Set[int] = set()
    previous = -1
    expected, _ = walk.expect({0}, attempts)

    for number, exchange in enumerate(exchanges):
        resolution = resolve_exchange(index, exchange, base_path=base_path, match_host=match_host)
        result.resolutions.append(resolution)
        explicit = exchange.get("stepId")
        chosen: Optional[int] = None

        if isinstance(explicit, str):
            if explicit not in walk.by_id:
                result.unmapped.append(
                    UnmappedExchange(number, REASON_UNKNOWN_STEP, f"The workflow has no step `{explicit}`")
                )
                continue
            chosen = walk.by_id[explicit]
        else:
            if not resolution.resolved or resolution.operation is None:
                result.unmapped.append(
                    UnmappedExchange(number, REASON_UNRESOLVED, f"The call lands on no operation: {resolution.reason}")
                )
                continue
            operation = resolution.operation
            matches = [i for i in expected if _is_target(walk.targets[i], operation)]  # type: ignore[arg-type]
            if len(matches) == 1:
                chosen = matches[0]
            elif len(matches) > 1:
                names = tuple(_step_label(walk, i) for i in matches)
                result.unmapped.append(
                    UnmappedExchange(
                        number,
                        REASON_AMBIGUOUS,
                        f"The call fits {len(matches)} steps that may come next ({', '.join(names)}); "
                        "name its `stepId`",
                        names,
                    )
                )
                continue
            else:
                elsewhere = tuple(
                    _step_label(walk, i)
                    for i, target in enumerate(walk.targets)
                    if target is not None and _is_target(target, operation)
                )
                label = f"{operation.method.upper()} {operation.path}"
                if not expected:
                    result.unmapped.append(
                        UnmappedExchange(number, REASON_AFTER_END, f"{label} came after the workflow ended")
                    )
                elif elsewhere:
                    result.unmapped.append(
                        UnmappedExchange(
                            number,
                            REASON_OUT_OF_ORDER,
                            f"{label} is step {', '.join(elsewhere)}, which does not come next "
                            f"(expected {', '.join(_step_label(walk, i) for i in expected)})",
                            elsewhere,
                        )
                    )
                else:
                    result.unmapped.append(
                        UnmappedExchange(number, REASON_NO_STEP, f"No step of the workflow calls {label}")
                    )
                continue

        attempt = attempts.get(chosen, 0) + 1 if chosen == previous else 1
        attempts = {chosen: attempt}
        target = walk.targets[chosen]
        match: Optional[bool] = None
        if target is not None and resolution.operation is not None and resolution.resolved:
            match = _is_target(target, resolution.operation)
        result.steps.append(
            MappedStep(number, _step_label(walk, chosen), chosen, attempt, isinstance(explicit, str), match, resolution)
        )
        mapped_steps.add(chosen)
        if chosen in expected and chosen > previous + 1:
            skipped.update(range(previous + 1, chosen))
        previous = chosen
        expected, _ = walk.expect(walk.successors(chosen, attempts), attempts)

    for position, step in enumerate(walk.steps):
        if walk.targets[position] is not None and position not in mapped_steps and position not in skipped:
            result.missing.append(MissingStep(step.step_id, position))
    return result
