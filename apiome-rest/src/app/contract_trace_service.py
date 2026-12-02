"""Check a workflow trace, statelessly — SCT-4.3 (#7394).

The service behind ``POST /v1/tenants/{tenant}/contracts/check-trace``: the door of the trace check
engine (:mod:`app.contract_trace_check`, SCT-4.2). It stores nothing.

1. **The request** (:class:`TraceCheckRequestBody`): where the workflow is stored (``workflow``, a
   ``project/…`` or ``catalog/…`` version reference, and ``workflow_id``), the trace — a document
   (``trace``) or raw text (``input``: trace JSON or a HAR capture) — and the options ``spec``,
   ``profile``, ``mode``, ``ignore`` and ``base_path``.
2. **The workflow** (:func:`load_workflow`): read from the revision the reference names with the
   COA-1.5 reads (:meth:`~app.database.Database.load_arazzo_workflows` and the document's
   ``components``).
3. **The spec** (:func:`trace_spec`): ``spec`` when given; otherwise the one OpenAPI version the
   workflow's steps resolved to when it was imported. Steps that resolved into several versions
   need ``spec``.
4. **The check**: :func:`app.contract_trace_check.check_trace`, its report extended with the
   ``spec`` and the ``workflow`` it read.

Every refusal is a :class:`~app.contract_check_service.CheckError` with a stable ``code``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .arazzo_workflow_persistence import WorkflowRow
from .contract_check_findings import DEFAULT_PROFILE
from .contract_check_response import PROVIDER
from .contract_check_service import (
    CODE_INPUT_UNREADABLE,
    CODE_LIMIT_EXCEEDED,
    CODE_REQUEST_INVALID,
    CheckError,
    CheckSpec,
    load_spec,
    resolve_reference_revision,
    spec_for_revision,
)
from .contract_exchange import ExchangeParseError
from .contract_exchange_har import HarFilters, is_har_text
from .contract_local_document import LocalDocument
from .contract_local_spec import find_local_workflow, load_local_spec, load_local_workflow
from .contract_trace import parse_trace, parse_trace_input
from .contract_trace_check import check_trace

__all__ = [
    "CODE_SPEC_REQUIRED",
    "CODE_WORKFLOW_NOT_FOUND",
    "LoadedWorkflow",
    "TraceCheckRequestBody",
    "WorkflowLoader",
    "check_trace_request",
    "load_workflow",
    "local_loaded_workflow",
    "parse_trace_check_request",
    "read_trace",
    "trace_spec",
]

#: 404: the version holds no stored workflow with that id.
CODE_WORKFLOW_NOT_FOUND = "contracts-trace-workflow-not-found"
#: 422: the spec cannot be told from the workflow's steps; name it with ``spec``.
CODE_SPEC_REQUIRED = "contracts-trace-spec-required"


class TraceCheckRequestBody(BaseModel):
    """The body of ``POST …/contracts/check-trace``."""

    model_config = ConfigDict(extra="forbid")

    workflow: Optional[str] = Field(
        default=None,
        min_length=3,
        max_length=500,
        description=(
            "The version that stores the Arazzo workflow: `project/{slug}/{version}` or "
            "`catalog/{item}/{version}`; `{version}` is a version label, a revision id, `latest` or "
            "`latest-published` (projects only). Exactly one of `workflow` and `workflow_document`."
        ),
        examples=["project/checkout-flows/1.0.0"],
    )
    workflow_document: Optional[LocalDocument] = Field(
        default=None,
        description=(
            "An Arazzo file not imported yet, instead of `workflow` (SCT-5.7): read in memory, never stored. "
            "Needs `spec` or `spec_document`."
        ),
    )
    workflow_id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="The workflow's `workflowId`. Required with a HAR; a trace document names its own.",
        examples=["checkout"],
    )
    trace: Optional[Dict[str, Any]] = Field(
        default=None,
        description="An `apiome.contract.trace/v1` document. Exactly one of `trace` and `input`.",
    )
    input: Optional[str] = Field(
        default=None,
        description="Raw text to read the trace from: trace JSON, or a HAR capture (its entries in order).",
    )
    inputs: Optional[Dict[str, Any]] = Field(
        default=None, description="The workflow's inputs for a HAR; a trace document holds its own."
    )
    har_urls: Optional[List[str]] = Field(
        default=None, max_length=50, description="HAR only: keep entries whose URL matches a pattern (`*` globs)."
    )
    har_methods: Optional[List[str]] = Field(
        default=None, max_length=20, description="HAR only: keep entries with these methods."
    )
    har_statuses: Optional[List[str]] = Field(
        default=None, max_length=20, description="HAR only: keep entries with these statuses (`201`, `2xx`)."
    )
    spec: Optional[str] = Field(
        default=None,
        min_length=3,
        max_length=500,
        description=(
            "The OpenAPI version the steps are checked against, as in `…/contracts/check`. Left out: the one "
            "version the workflow's steps resolved to."
        ),
        examples=["project/shop/2.0.0"],
    )
    spec_document: Optional[LocalDocument] = Field(
        default=None,
        description=(
            "An OpenAPI or Swagger file not imported yet, instead of `spec` (SCT-5.7): normalized in memory by the "
            "import's normalizer, never stored."
        ),
    )
    profile: Literal["strict", "balanced", "lenient"] = Field(
        default=DEFAULT_PROFILE, description="The strictness profile: what severity each rule code has."
    )
    mode: Literal["provider", "consumer"] = Field(
        default=PROVIDER,
        description="How responses are read: `provider` (must satisfy the schema) or `consumer` (fields relied on).",
    )
    ignore: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        max_length=500,
        description="Ignore rules: `code`, `pointer`, `operation`, a required `reason` and an optional `expires`.",
    )
    base_path: Optional[str] = Field(
        default=None,
        max_length=500,
        description="A base path to remove from every request path instead of the spec's servers (`/v2`).",
    )

    @model_validator(mode="after")
    def _one_input(self) -> "TraceCheckRequestBody":
        """Exactly one of ``trace`` and ``input``, one of the workflow fields, at most one of the spec fields."""
        if (self.trace is None) == (self.input is None):
            raise ValueError("send exactly one of `trace` (a document) and `input` (raw text)")
        if (self.workflow is None) == (self.workflow_document is None):
            raise ValueError("send exactly one of `workflow` (a version reference) and `workflow_document` (a file)")
        if self.spec is not None and self.spec_document is not None:
            raise ValueError("send `spec` (a version reference) or `spec_document` (a file), not both")
        return self

    def har_filters(self) -> Optional[HarFilters]:
        """The HAR entry filters, or ``None`` when none were given."""
        if not (self.har_urls or self.har_methods or self.har_statuses):
            return None
        return HarFilters(
            urls=tuple(self.har_urls or ()),
            methods=tuple(self.har_methods or ()),
            statuses=tuple(self.har_statuses or ()),
        )


def parse_trace_check_request(data: bytes) -> TraceCheckRequestBody:
    """Read the request body.

    Args:
        data: The body bytes (already within the body limit).

    Returns:
        The validated body.

    Raises:
        CheckError: 422 ``contracts-check-request-invalid`` naming the first problem.
    """
    try:
        value = json.loads(data.decode("utf-8") if data else "")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckError(422, CODE_REQUEST_INVALID, f"The request body is not JSON ({exc}).") from exc
    try:
        return TraceCheckRequestBody.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        message = str(first.get("msg", "invalid")).removeprefix("Value error, ")
        raise CheckError(
            422, CODE_REQUEST_INVALID, f"{location or 'body'}: {message}", location=location or None
        ) from exc


def _unreadable(exc: ExchangeParseError) -> CheckError:
    """A trace reader's refusal as a check error (413 over a limit, else 422)."""
    status, code = (413, CODE_LIMIT_EXCEEDED) if exc.code == "LIMIT_EXCEEDED" else (422, CODE_INPUT_UNREADABLE)
    return CheckError(status, code, str(exc), reason=exc.code, line=exc.line, index=exc.index, location=exc.location)


def read_trace(body: TraceCheckRequestBody) -> Dict[str, Any]:
    """Read the trace of a request.

    A trace document names its workflow; ``workflow_id``, when also given, must be the same. A HAR
    takes its workflow from ``workflow_id`` and its inputs from ``inputs``.

    Args:
        body: The validated body.

    Returns:
        The canonical trace (:func:`app.contract_trace.parse_trace`).

    Raises:
        CheckError: 422 ``contracts-check-input-unreadable`` (with ``reason``, ``location``) or
            ``contracts-check-request-invalid`` for a ``workflow_id`` that disagrees with the
            trace; 413 ``contracts-check-limit-exceeded`` over 5,000 steps.
    """
    try:
        if body.trace is not None:
            if body.inputs is not None or body.har_filters() is not None:
                raise ExchangeParseError(
                    "`inputs` and the HAR filters apply to a HAR in `input`; a trace document holds its own",
                    code="OPTION_INVALID",
                )
            trace = parse_trace(body.trace)
        else:
            text = body.input or ""
            har = is_har_text(text.lstrip("\ufeff").lstrip())
            trace = parse_trace_input(
                text,
                workflow=body.workflow_id if har else None,
                inputs=body.inputs,
                har_filters=body.har_filters(),
            )
    except ExchangeParseError as exc:
        raise _unreadable(exc) from exc
    named = trace["workflow"]["id"]
    if body.workflow_id is not None and body.workflow_id != named:
        raise CheckError(
            422,
            CODE_REQUEST_INVALID,
            f"workflow_id is {body.workflow_id!r}, but the trace ran workflow {named!r}",
            location="workflow_id",
        )
    return trace


@dataclass(frozen=True)
class LoadedWorkflow:
    """A stored workflow and what reading it needs.

    Attributes:
        ref: The version reference it was read from (``local/{name}`` for a sent document).
        revision_id: That version's revision id (``None`` for a sent document).
        workflow: The workflow and its steps.
        components: The Arazzo document's ``components``.
        operations: Summaries of the operations its steps resolved to, keyed by ``path_operation.id``.
    """

    ref: str
    revision_id: Optional[str]
    workflow: WorkflowRow
    components: Dict[str, Any]
    operations: Dict[str, Dict[str, Any]]


#: Reads a stored workflow: ``(version reference, workflow id) -> LoadedWorkflow``.
WorkflowLoader = Callable[[str, str], LoadedWorkflow]


def load_workflow(ref: str, workflow_id: str, *, tenant_id: str, database: Any) -> LoadedWorkflow:
    """Read a stored Arazzo workflow (the COA-1.5 reads).

    Args:
        ref: The version that stores it (``project/…`` or ``catalog/…``).
        workflow_id: Its ``workflowId``.
        tenant_id: The caller's tenant; every read is scoped to it.
        database: The database layer.

    Returns:
        The workflow, its document's components and the operations its steps resolved to.

    Raises:
        CheckError: 400 / 404 for a reference that names nothing (as ``…/contracts/check``); 404
            ``contracts-trace-workflow-not-found`` when the version stores no such workflow.
    """
    _reference, _artifact, revision_id = resolve_reference_revision(ref, tenant_id=tenant_id, database=database)
    workflows = database.load_arazzo_workflows(tenant_id=tenant_id, version_id=revision_id)
    workflow = next((item for item in workflows if item.workflow_id == workflow_id), None)
    if workflow is None:
        known = ", ".join(sorted(item.workflow_id for item in workflows)) or "none"
        raise CheckError(
            404,
            CODE_WORKFLOW_NOT_FOUND,
            f"{ref} stores no workflow {workflow_id!r} (it stores: {known}).",
            location="workflow_id",
        )
    components = database.get_arazzo_components(tenant_id=tenant_id, version_id=revision_id) or {}
    operations = database.get_arazzo_step_operations(
        tenant_id=tenant_id,
        path_operation_ids=[
            step.resolved_path_operation_id for step in workflow.steps if step.resolved_path_operation_id
        ],
    )
    return LoadedWorkflow(
        ref=ref,
        revision_id=revision_id,
        workflow=workflow,
        components=dict(components),
        operations=dict(operations or {}),
    )


def local_loaded_workflow(document: LocalDocument, workflow_id: str) -> LoadedWorkflow:
    """A workflow from an Arazzo file sent with the request (SCT-5.7), read in memory.

    Args:
        document: The ``workflow_document``.
        workflow_id: The ``workflowId`` the trace ran.

    Returns:
        The workflow and its document's components. Its steps resolved to no stored operation, so
        ``operations`` is empty and the trace needs ``spec`` or ``spec_document``.

    Raises:
        CheckError: 413 / 422 for a document that cannot be read
            (:func:`app.contract_local_spec.load_local_workflow`); 404
            ``contracts-trace-workflow-not-found`` when it holds no such workflow.
    """
    local = load_local_workflow(document)
    workflow = find_local_workflow(local, workflow_id)
    if workflow is None:
        known = ", ".join(sorted(item.workflow_id for item in local.workflows)) or "none"
        raise CheckError(
            404,
            CODE_WORKFLOW_NOT_FOUND,
            f"{document.name} holds no workflow {workflow_id!r} (it holds: {known}).",
            location="workflow_id",
        )
    return LoadedWorkflow(
        ref=local.ref, revision_id=None, workflow=workflow, components=local.components, operations={}
    )


def trace_spec(
    loaded: LoadedWorkflow,
    spec_ref: Optional[str],
    *,
    tenant_id: str,
    database: Any,
    spec_document: Optional[LocalDocument] = None,
) -> CheckSpec:
    """The OpenAPI version the trace's steps are checked against.

    Args:
        loaded: The workflow.
        spec_ref: The ``spec`` the caller named, or ``None``.
        tenant_id: The caller's tenant.
        database: The database layer.
        spec_document: The ``spec_document`` the caller sent instead (SCT-5.7), or ``None``.

    Returns:
        The spec: the file sent, else the one named, else the one version every resolved step points into.

    Raises:
        CheckError: 422 ``contracts-trace-spec-required`` when no step resolved to an operation, or
            the steps resolved into several versions; whatever :func:`load_spec` raises.
    """
    if spec_document is not None:
        return load_local_spec(spec_document)
    if spec_ref is not None:
        return load_spec(spec_ref, tenant_id=tenant_id, database=database)
    versions: Dict[str, Mapping[str, Any]] = {}
    for summary in loaded.operations.values():
        if summary.get("version_id"):
            versions.setdefault(str(summary["version_id"]), summary)
    if len(versions) != 1:
        why = (
            "none of the workflow's steps resolved to an operation of a version in this workspace"
            if not versions
            else f"the workflow's steps call {len(versions)} versions"
        )
        raise CheckError(
            422,
            CODE_SPEC_REQUIRED,
            f"Name the OpenAPI version to check the trace against with `spec`, or send it as `spec_document`: {why}.",
            location="spec",
        )
    revision_id, summary = next(iter(versions.items()))
    project = str(summary.get("project_id"))
    label = summary.get("version_label") or revision_id
    projection = database.get_version_source_projection(revision_id, tenant_id) or {}
    slug = projection.get("project_slug") or project
    return spec_for_revision(
        f"project/{slug}/{label}",
        revision_id,
        kind="project",
        artifact={"id": project, "slug": slug},
        tenant_id=tenant_id,
        database=database,
        label=f"project {slug!r}",
        version=str(label),
    )


def report_header(report: Dict[str, Any], spec: CheckSpec, loaded: LoadedWorkflow) -> Dict[str, Any]:
    """Add the ``spec`` and ``workflow`` a trace was checked with to its report.

    Args:
        report: The :func:`~app.contract_trace_check.check_trace` report.
        spec: The OpenAPI version.
        loaded: The workflow.

    Returns:
        The report with ``spec`` (reference and coordinates) and ``workflow`` (``id``, ``ref``,
        ``revisionId``) — ``format`` first, the rest as the engine wrote it.
    """
    out: Dict[str, Any] = {"format": report["format"]}
    out["spec"] = {"ref": spec.ref, **spec.coordinates}
    out["workflow"] = {"id": loaded.workflow.workflow_id, "ref": loaded.ref, "revisionId": loaded.revision_id}
    out.update({key: value for key, value in report.items() if key not in out})
    return out


def check_trace_request(
    body: TraceCheckRequestBody,
    *,
    tenant_id: str,
    database: Any,
    policy: Any,
) -> Tuple[Dict[str, Any], int]:
    """Read, resolve and check one request.

    Args:
        body: The validated body.
        tenant_id: The caller's tenant.
        database: The database layer.
        policy: The profile and ignore rules (:func:`app.contract_check_service.build_policy`).

    Returns:
        ``(report, steps read)``.

    Raises:
        CheckError: For anything the request, the workflow or the spec refuses.
    """
    trace = read_trace(body)
    if body.workflow_document is not None:
        loaded = local_loaded_workflow(body.workflow_document, trace["workflow"]["id"])
    else:
        loaded = load_workflow(str(body.workflow), trace["workflow"]["id"], tenant_id=tenant_id, database=database)
    spec = trace_spec(loaded, body.spec, tenant_id=tenant_id, database=database, spec_document=body.spec_document)
    report = check_trace(
        trace,
        loaded.workflow,
        spec.document,
        components=loaded.components,
        policy=policy,
        mode=body.mode,
        base_path=body.base_path,
        xml_schema=spec.xml_schema,
    )
    return report_header(report, spec, loaded), len(trace["steps"])
