"""A trace from the evidence of an Arazzo workflow run — SCT-4.4 (#7395).

``apiome arazzo run`` (COA-1.7) records every run as ECA-1.3 verification evidence: one operation
record per executed step, with the ``stepId``, the method, the path and the status received. This
module turns that record into an ``apiome.contract.trace/v1`` document, so a run that went well can
be kept as a trace case and checked again later:

* ``POST /v1/tenants/{t}/contracts/{slug}/cases/from?source=workflow-run&run=<id>`` reads the stored
  evidence and proposes the trace as a candidate case;
* ``apiome arazzo run … --save-trace FILE`` writes the same trace from the run it just made.

**The trace is thin, by design.** The evidence keeps a link and a hash for an artifact, never the
bytes, so a step's headers, query and bodies are not in it. The trace says so with
``recorded: "status"``, and the check engine leaves what was not kept *unchecked* instead of reading
it as missing. The run's inputs are not stored either (the digest hashes them), so ``inputs`` is
empty: the workflow's input defaults apply.

A step that received no response (nothing was sent, or the transport failed) is left out and
listed in :attr:`WorkflowRunTrace.skipped`; the steps are written in execution order with their
``stepId``, so the trace maps without guessing.

The module is pure (no I/O). ``apiome_cli/workflow_run_trace.py`` and
``apiome-rest/src/app/workflow_run_trace.py`` hold the same code (a parity test in apiome-rest
fails when they drift).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

__all__ = [
    "ARTIFACT_KIND",
    "RECORDED_STATUS",
    "TRACE_FORMAT",
    "WorkflowRunTrace",
    "WorkflowRunTraceError",
    "trace_from_workflow_run",
]

#: The trace document's ``format``.
TRACE_FORMAT = "apiome.contract.trace/v1"

#: ``recorded`` of a trace that kept only each call's method, path and status.
RECORDED_STATUS = "status"

#: ``source.artifact_kind`` of the evidence an Arazzo workflow run records.
ARTIFACT_KIND = "arazzo_workflow"

Json = Dict[str, Any]


class WorkflowRunTraceError(ValueError):
    """The evidence is not a workflow run, or holds no step that received a response."""


@dataclass
class WorkflowRunTrace:
    """A trace rebuilt from a run's evidence.

    Attributes:
        trace: The ``apiome.contract.trace/v1`` document.
        version_id: The revision the workflow was read from (the evidence's ``source.version_id``).
        workflow_id: The workflow's ``workflowId``.
        skipped: The ``stepId`` (``stepId#2`` for a later execution) of every step left out
            because it received no response.
    """

    trace: Json
    version_id: Optional[str]
    workflow_id: str
    skipped: List[str] = field(default_factory=list)


def _mapping(value: Any) -> Mapping[str, Any]:
    """``value`` when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def _step_id(operation: Mapping[str, Any]) -> str:
    """The ``stepId`` an operation record stands for.

    The runner writes the ``stepId`` as ``operation_name`` and as ``case_id`` (``stepId#2`` for a
    second execution after a ``goto``).
    """
    name = operation.get("operation_name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return str(operation.get("case_id") or "").split("#", 1)[0].strip()


def _status(value: Any) -> Optional[int]:
    """An HTTP status code, or ``None`` when ``value`` is not one."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 100 <= value <= 599 else None


def trace_from_workflow_run(run: Mapping[str, Any], *, revision: Optional[str] = None) -> WorkflowRunTrace:
    """Build a trace from the ECA-1.3 evidence of an Arazzo workflow run.

    Args:
        run: The evidence record as JSON (``GET /v1/verification-runs/{id}``, or the ``run`` member
            of the ``apiome arazzo run`` response): ``source`` and ``operations``.
        revision: The version reference that stores the workflow (``project/{slug}/{version}`` or
            ``catalog/{item}/{version}``), written as ``workflow.revision``; ``None`` leaves it out
            (a contract then reads the workflow from its bound version).

    Returns:
        The trace, with the run's version and workflow and the steps left out.

    Raises:
        WorkflowRunTraceError: When the evidence is not an Arazzo workflow run, names no workflow,
            or no step received a response.
    """
    source = _mapping(run.get("source"))
    if source.get("artifact_kind") != ARTIFACT_KIND:
        raise WorkflowRunTraceError(
            "The verification run is not an Arazzo workflow run (`apiome arazzo run`); only those become traces."
        )
    workflow_id = source.get("workflow_id")
    if not isinstance(workflow_id, str) or not workflow_id.strip():
        raise WorkflowRunTraceError("The verification run does not name the workflow it ran.")
    operations = [item for item in run.get("operations") or [] if isinstance(item, Mapping)]
    operations.sort(key=lambda item: item.get("sequence") if isinstance(item.get("sequence"), int) else 0)
    steps: List[Json] = []
    skipped: List[str] = []
    for operation in operations:
        status = _status(operation.get("actual_status"))
        step_id = _step_id(operation)
        if status is None or not step_id:
            skipped.append(str(operation.get("case_id") or step_id or "?"))
            continue
        path = str(operation.get("http_path") or "/")
        steps.append(
            {
                "stepId": step_id,
                "request": {
                    "method": str(operation.get("http_method") or "GET").upper(),
                    "path": path if path.startswith("/") else f"/{path}",
                },
                "response": {"status": status},
            }
        )
    if not steps:
        raise WorkflowRunTraceError(
            "No step of the run received a response, so there is nothing to keep as a trace."
        )
    workflow: Json = {"id": workflow_id.strip()}
    if revision:
        workflow["revision"] = revision
    version_id = source.get("version_id")
    return WorkflowRunTrace(
        trace={
            "format": TRACE_FORMAT,
            "workflow": workflow,
            "inputs": {},
            "recorded": RECORDED_STATUS,
            "steps": steps,
        },
        version_id=str(version_id) if version_id else None,
        workflow_id=workflow_id.strip(),
        skipped=skipped,
    )
