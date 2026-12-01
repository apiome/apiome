"""Trace candidates for ``POST …/cases/from`` — SCT-4.4 (#7395).

The fastest way to get a correct trace is to run the workflow once and keep what happened. Two
sources propose **one trace case** (``kind: trace``, SCT-4.3) instead of exchange cases:

* ``source=workflow-run`` — the ECA-1.3 evidence of an ``apiome arazzo run`` (COA-1.7). Each step
  that received a response becomes a call of the trace with its ``stepId`` known
  (:func:`app.workflow_run_trace.trace_from_workflow_run`). The evidence keeps no headers, query or
  bodies, so the trace is ``recorded: "status"`` and the check leaves those parts *unchecked*.
* ``source=capture`` with ``workflow`` — a mock capture session (PFX-9.1) whose calls, in the order
  the mock received them, are one run of that workflow. No ``stepId`` is written: the trace
  engine maps each call to the step the walk expects (SCT-4.1), and calls that fit no step are
  reported, never guessed.

:func:`review_trace_candidates` then does what :func:`app.contract_seed.review_candidates` does for
exchanges: redact first (SCT-3.7, step by step), then check the case as it would be stored — here
with the trace engine (:func:`app.contract_trace_check.check_trace`) against the contract's bound
version and the stored workflow. Nothing is saved.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

from .contract_check_policy import CheckPolicy
from .contract_check_response import PROVIDER
from .contract_check_service import CheckSpec
from .contract_check_swagger import is_swagger2, upgrade_for_check
from .contract_model import KIND_TRACE, MAX_TRACE_STEPS, ContractInvalidError, Redactor, prepare_case
from .contract_seed import (
    _EXCLUDED_ORIGINS,
    REVIEW_FORMAT,
    SKIP_REASONS,
    Candidate,
    Harvest,
    _call_exchange,
    _restore_dropped,
)
from .contract_trace_check import check_trace
from .contract_trace_service import LoadedWorkflow
from .pact_generate_spec import SpecView
from .workflow_run_trace import trace_from_workflow_run

__all__ = [
    "SOURCE_WORKFLOW_RUN",
    "trace_harvest_from_capture",
    "trace_harvest_from_run",
    "review_trace_candidates",
]

#: The ``source`` of a trace rebuilt from workflow-run evidence.
SOURCE_WORKFLOW_RUN = "workflow-run"

Json = Dict[str, Any]


def trace_harvest_from_run(run: Mapping[str, Any], *, revision: Optional[str]) -> Harvest:
    """One trace candidate from the evidence of an Arazzo workflow run.

    Args:
        run: The evidence record as JSON (``VerificationRunRecord``).
        revision: The version reference that stores the workflow, written as ``workflow.revision``
            (``None`` leaves it out: the contract's bound version is read).

    Returns:
        The harvest: one candidate (``origin.kind`` ``workflow-run`` with the run id and the steps
        left out), ``read`` the number of steps the run recorded.

    Raises:
        app.workflow_run_trace.WorkflowRunTraceError: Not a workflow run, or no step got a response.
    """
    built = trace_from_workflow_run(run, revision=revision)
    harvest = Harvest(source=SOURCE_WORKFLOW_RUN, read=len(run.get("operations") or []))
    origin: Json = {"kind": SOURCE_WORKFLOW_RUN, "run": str(run.get("id") or ""), "outcome": run.get("outcome")}
    if built.skipped:
        origin["skipped_steps"] = list(built.skipped)
        harvest.notes.append(
            f"{len(built.skipped):,} step(s) received no response and are not in the trace: "
            f"{', '.join(built.skipped)}."
        )
    harvest.notes.append(
        "The run's evidence keeps each step's method, path and status, not its headers, query or bodies: "
        "the trace is `recorded: status`, so what reads them is left unchecked."
    )
    harvest.offer(
        Candidate(
            exchange={"kind": KIND_TRACE, "name": f"Run of {built.workflow_id}", "trace": built.trace},
            origin=origin,
            calls=len(built.trace["steps"]),
        )
    )
    return harvest


def trace_harvest_from_capture(
    calls: Iterable[Mapping[str, Any]],
    workflow_id: str,
    *,
    document: Optional[Mapping[str, Any]] = None,
) -> Harvest:
    """One trace candidate from a mock capture session's calls, in the order they were received.

    The same calls are left out as for exchange candidates (GraphQL / gRPC / message calls, chaos
    answers, refused requests, calls off the mocked spec); nothing is collapsed, because a trace
    keeps every call. A credential the mock dropped comes back as its placeholder.

    Args:
        calls: The session's calls, oldest first (:func:`app.pact_capture_store.list_calls`).
        workflow_id: The workflow the calls are a run of.
        document: The bound version's document, to read which credential an operation requires.

    Returns:
        The harvest: one candidate (``origin.kind`` ``capture`` with ``workflow`` and the call ids),
        or none when no call could be kept.
    """
    harvest = Harvest(source="capture")
    spec = SpecView(upgrade_for_check(document) if document and is_swagger2(document) else document)
    steps: List[Json] = []
    ids: List[str] = []
    for call in calls:
        harvest.read += 1
        if str(call.get("protocol") or "http") != "http":
            harvest.skip("protocol")
            continue
        origin = str(call.get("origin") or "")
        if origin in _EXCLUDED_ORIGINS or not call.get("path_template"):
            harvest.skip(origin if origin in _EXCLUDED_ORIGINS else "off-spec")
            continue
        if len(steps) >= MAX_TRACE_STEPS:
            harvest.skip("over-limit")
            continue
        exchange = _call_exchange(call)
        if not 100 <= exchange["response"]["status"] <= 599:
            del exchange["response"]
        _restore_dropped(call, exchange["request"], spec)
        steps.append(exchange)
        ids.append(str(call.get("id")))
    if harvest.skipped.get("over-limit"):
        harvest.notes.append(f"A trace case holds at most {MAX_TRACE_STEPS} calls; the later calls were left out.")
    if steps:
        harvest.offer(
            Candidate(
                exchange={
                    "kind": KIND_TRACE,
                    "name": f"Capture of {workflow_id}",
                    "trace": {"workflow": {"id": workflow_id}, "inputs": {}, "steps": steps},
                },
                origin={"kind": "capture", "workflow": workflow_id, "calls": ids},
                calls=len(steps),
            )
        )
    return harvest


def _key(trace: Mapping[str, Any]) -> str:
    """A canonical text of a stored trace, to recognise a case the contract already has."""
    return json.dumps(trace, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def review_trace_candidates(
    harvest: Harvest,
    *,
    workflow: LoadedWorkflow,
    spec: CheckSpec,
    redact: Redactor,
    policy: Optional[CheckPolicy] = None,
    mode: str = PROVIDER,
    existing: Sequence[Mapping[str, Any]] = (),
    check: Callable[..., Json] = check_trace,
) -> Json:
    """Redact and check a harvest's trace candidates: what a person reviews before saving.

    Args:
        harvest: The trace candidates (:func:`trace_harvest_from_run`, :func:`trace_harvest_from_capture`).
        workflow: The stored workflow the trace ran.
        spec: The contract's bound version, which the steps are checked against.
        redact: The SCT-3.7 redactor of the bound version (it redacts a trace step by step).
        policy: The contract's profile and ignore rules.
        mode: The contract's reading.
        existing: The contract's stored cases, to flag a trace it already holds.
        check: The trace engine (tests inject a fake).

    Returns:
        The review, shaped as :func:`app.contract_seed.review_candidates` returns it; each
        candidate's ``check`` is the trace report and ``operation`` is ``None``.
    """
    skipped = dict(harvest.skipped)
    notes = list(harvest.notes)
    have = {_key(case.get("exchange") or {}) for case in existing if case.get("kind") == KIND_TRACE}
    by_verdict: Dict[str, int] = {}
    candidates: List[Json] = []
    for candidate in harvest.candidates:
        try:
            case = prepare_case(candidate.exchange, redact=redact, index=len(candidates))
        except ContractInvalidError as exc:
            skipped["unstorable"] = skipped.get("unstorable", 0) + 1
            notes.append(f"The trace could not be stored as a case: {exc}")
            continue
        report = check(
            case.exchange,
            workflow.workflow,
            spec.document,
            components=workflow.components,
            policy=policy,
            mode=mode,
            xml_schema=spec.xml_schema,
        )
        verdict = str(report.get("verdict"))
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        position = len(candidates)
        candidates.append(
            {
                "index": position,
                "case": case.as_exchange(),
                "redactions": list(case.redactions),
                "verdict": verdict,
                "operation": None,
                "check": {**report, "index": position},
                "calls": candidate.calls,
                "in_contract": _key(case.exchange) in have,
                "origin": candidate.origin,
            }
        )
    return {
        "format": REVIEW_FORMAT,
        "source": harvest.source,
        "reading": {"mode": mode, "contract_mode": mode, "from_field_usage": False},
        "summary": {
            "read": harvest.read,
            "candidates": len(candidates),
            "by_verdict": by_verdict,
            "trimmed": 0,
            "skipped": [
                {"reason": reason, "count": skipped[reason], "message": SKIP_REASONS[reason]}
                for reason in SKIP_REASONS
                if skipped.get(reason)
            ],
        },
        "candidates": candidates,
        "notes": notes,
    }
