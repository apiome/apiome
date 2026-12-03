"""``POST /v1/tenants/{tenant}/contracts/{slug}/cases/from`` — candidate cases, SCT-3.6 (#7390).

Build a contract's first cases from what a team already has: the bound version's examples, a HAR
capture, a mock capture session, or a Try-it call (:mod:`app.contract_seed`). The answer is a
**review**: each candidate redacted (SCT-3.7), resolved and checked against the bound version.

* **Nothing is saved.** Saving is an explicit second call: send the candidates you keep (each
  candidate's ``case``) to ``POST …/cases``. This route is therefore counted
  (:func:`app.contracts_limits.count_contract_check`), not audited.
* **The source is in the query, its material in the body.** ``?source=har`` takes the capture
  file itself as the body — read as a stream up to ``contracts_cases_from_max_bytes`` and walked
  one entry at a time — with the filters ``url``, ``method`` and ``status`` in the query.
  ``?source=tryit`` takes exchange JSON. ``examples`` and ``capture`` (``session=<id>``) need no body.
* **Traces** (SCT-4.4, :mod:`app.contract_seed_trace`): ``?source=workflow-run&run=<id>`` turns the
  evidence of an ``apiome arazzo run`` into one trace case (also needs ``verification_evidence:view``),
  and ``?source=capture&session=<id>&workflow=<workflowId>`` turns the session's calls, in order, into
  one trace of that workflow. Both are checked with the trace engine against the stored workflow.
* **Schema cases** (SCT-9.9, :mod:`app.contract_seed_suite`): ``?source=suite&suite=<id>`` copies a Test
  bench suite's payloads and expectations (also needs ``types:view``); ``schema`` names the schema
  when the suite does not.
* Permission ``contracts:edit`` (``capture`` also ``pacts:view``, as reading a capture session
  does); API key scope ``contracts:write``. Budgeted per workspace with the
  stateless checks (``contracts_check_rate_limit_per_minute``, ``429``) and checked within
  ``contracts_check_time_budget_seconds`` (``413``).
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .auth import validate_authentication
from .config import settings
from .contract_check_service import CheckError
from .contract_exchange import ExchangeParseError
from .contract_exchange_har import HarFilters
from .contract_model import ContractInvalidError
from .contract_run_service import RunRefusedError, build_policy
from .contract_seed import (
    Harvest,
    candidates_from_capture,
    candidates_from_examples,
    candidates_from_har,
    candidates_from_tryit,
    review_candidates,
)
from .contract_seed_suite import SOURCE_SUITE, candidates_from_suite, review_schema_candidates, suite_problem
from .contract_seed_trace import (
    SOURCE_WORKFLOW_RUN,
    review_trace_candidates,
    trace_harvest_from_capture,
    trace_harvest_from_run,
)
from .contract_service import BoundVersion, build_case_redactor, load_bound_version
from .contract_settings_service import workspace_ignore_rules
from .contract_store import ContractNotFoundError, list_cases, read_contract
from .contract_trace_service import load_workflow
from .contracts_limits import count_contract_check, enforce_contract_check_budget, read_contract_cases_body
from .database import db
from .intake_scrub_policy import load_tenant_scrub_policy
from .openapi_spec_schema import SpecSchemas
from .pact_capture import MAX_CALLS_PER_SESSION
from .pact_capture_store import CALLS_ORDER, CaptureNotFoundError, list_calls, list_field_usage, read_session
from .permissions import Action, Resource, enforce_permission
from .schema_reference import SchemaReferenceError, parse_schema_reference, resolve_schema_reference
from .verification_evidence import EvidenceValidationError
from .verification_evidence_store import get_run
from .workflow_run_trace import WorkflowRunTraceError

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

#: ``contracts-cases-from-invalid``: a query parameter or a body the source cannot use.
CODE_INVALID = "contracts-cases-from-invalid"
#: ``contracts-cases-from-input-unreadable``: the HAR capture or exchange JSON cannot be read.
CODE_UNREADABLE = "contracts-cases-from-input-unreadable"
#: ``contracts-cases-from-version-unavailable``: the contract's bound version cannot be read.
CODE_VERSION_UNAVAILABLE = "contracts-cases-from-version-unavailable"
#: ``contracts-cases-from-session-not-found``: no such live capture session in the workspace.
CODE_SESSION_NOT_FOUND = "contracts-cases-from-session-not-found"
#: ``contracts-cases-from-run-not-found``: no such verification run in the workspace.
CODE_RUN_NOT_FOUND = "contracts-cases-from-run-not-found"
#: ``contracts-cases-from-suite-not-found``: no such Test bench suite in the workspace.
CODE_SUITE_NOT_FOUND = "contracts-cases-from-suite-not-found"

#: The counter tag of this route (:data:`app.contracts_limits.CHECK_KINDS`).
_KIND = "cases-from"

#: Calls read per page of a capture session.
_CALLS_PAGE = 500

Source = Literal["examples", "har", "capture", "tryit", "workflow-run", "suite"]


# ------------------------------------------------------------------------------------- models


class CasesFromReading(BaseModel):
    """How the candidates' responses were read."""

    mode: Literal["provider", "consumer"] = Field(description="The reading the verdicts were given under.")
    contract_mode: Literal["provider", "consumer"] = Field(description="The contract's own reading.")
    from_field_usage: bool = Field(
        description=(
            "`true` when the capture session's field-usage reports switched the reading to `consumer`: set the "
            "contract's `mode` to `consumer` before saving, or its runs read the trimmed responses as a provider's."
        )
    )


class CasesFromSkipped(BaseModel):
    """Something the source held that is not a candidate."""

    reason: str = Field(
        description=(
            "`filtered`, `unreadable`, `too-large`, `protocol`, `chaos`, `rejected`, `off-spec`, `no-operation`, "
            "`duplicate`, `no-status`, `unsupported-media`, `unstorable`, `registry-type`, `other-artifact`, "
            "`no-schema`, `xml` or `over-limit`."
        )
    )
    count: int
    message: str


class CasesFromSummary(BaseModel):
    """Counts of one review."""

    read: int = Field(description="Examples, HAR entries, captured calls, exchanges or payloads looked at.")
    candidates: int = Field(description="Candidates returned (at most 500).")
    by_verdict: Dict[str, int] = Field(description="Candidates by verdict: `passed`, `failed`, `unchecked`.")
    trimmed: int = Field(default=0, description="Response bodies trimmed to the fields the consumer read.")
    skipped: List[CasesFromSkipped] = Field(description="What was read and not kept, by reason.")


class CasesFromCandidate(BaseModel):
    """One candidate case, redacted and checked. Nothing about it is stored."""

    index: int
    case: Dict[str, Any] = Field(
        description=(
            "The redacted exchange with its `name`, `expect` and `operation` — or, for `workflow-run` and a capture "
            "with `workflow`, a trace case `{kind: trace, name, trace}`, or for `suite` a schema case "
            "`{kind: schema, payload}`: send it in `cases` to save it."
        )
    )
    redactions: List[str] = Field(description="JSON pointers into `case` whose values were redacted.")
    verdict: Literal["passed", "failed", "unchecked"]
    operation: Optional[Dict[str, Any]] = Field(default=None, description="The operation it resolved to.")
    check: Dict[str, Any] = Field(
        description=(
            "Its check-report entry: the resolution and the findings. For a trace case, the trace report "
            "(`apiome.contract.trace-report/v1`: steps, order, verdict). For a schema case, its `kind: schema` entry."
        )
    )
    calls: int = Field(description="How many calls of the source it stands for (duplicates collapsed).")
    in_contract: bool = Field(description="`true` when the contract already holds this exact exchange.")
    origin: Dict[str, Any] = Field(
        description=(
            "Where it came from: `kind` (`example`, `har`, `capture`, `tryit`, `workflow-run`, `suite`) with the "
            "example `pointer`, the HAR `entry`, the capture `call`, and `synthesized` (what an example case needed "
            "and the spec gave no example for). A trace candidate's origin has the capture `calls` and `workflow`, or "
            "the evidence `run`, its `outcome` and the `skipped_steps` that received no response. A suite payload "
            "has the `suite`, the `payload` name, its `validity_class` and whether it is `synthetic`."
        )
    )


class CasesFromOut(BaseModel):
    """The review of ``POST …/cases/from``."""

    format: str = Field(description="`apiome.contract.cases-from/v1`.")
    source: Source
    reference: Optional[str] = Field(default=None, description="The `project/{slug}/{version}` checked against.")
    version: Optional[Dict[str, Any]] = Field(default=None, description="`{revision_id, version_label}`.")
    revision_hash: Optional[str] = Field(
        default=None, description="The contract's `ETag`; send it as `If-Match` when you save the candidates."
    )
    reading: CasesFromReading
    summary: CasesFromSummary
    candidates: List[CasesFromCandidate]
    notes: List[str] = Field(default_factory=list)


# ------------------------------------------------------------------------------------ helpers


def _refuse(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    """An error of this route, in the Contracts error envelope."""
    detail = {"code": code, "message": message, **{key: value for key, value in extra.items() if value is not None}}
    return HTTPException(status_code=status_code, detail=detail)


def _capture_harvest(
    auth_data: Dict[str, Any], tenant_id: str, session_id: Optional[str], contract: Dict[str, Any], bound: BoundVersion
) -> Harvest:
    """Read a capture session and turn its calls into candidates.

    Reading a session's calls needs ``pacts:view``, as the capture routes do: the permission to
    edit a contract is not a permission to read what a consumer sent to the mock.

    Args:
        auth_data: The authenticated principal.
        tenant_id: The caller's tenant.
        session_id: The ``session`` query parameter.
        contract: The contract.
        bound: Its bound version.

    Returns:
        The harvest.

    Raises:
        HTTPException: 403 without ``pacts:view``; 422 without ``session`` or for a session of
            another project; 404 for an unknown, expired or foreign session.
    """
    session = _read_session(auth_data, tenant_id, session_id, contract)
    calls = _read_calls(tenant_id, session["id"])
    usage = list_field_usage(db.execute_query, tenant_id, [session["id"]])
    harvest = candidates_from_capture(calls, bound.index(), usage, document=bound.document)  # type: ignore[arg-type]
    harvest.notes.insert(
        0,
        f"Calls of {session['consumer']}@{session['consumer_version']} to the mock of "
        f"{session['project']} {session['version']}.",
    )
    return harvest


def _read_calls(tenant_id: str, session_id: str) -> List[Dict[str, Any]]:
    """A capture session's calls, oldest first, up to :data:`MAX_CALLS_PER_SESSION`."""
    calls: List[Dict[str, Any]] = []
    cursor = None
    while len(calls) < MAX_CALLS_PER_SESSION:
        rows = list_calls(db.execute_query, tenant_id, session_id, limit=_CALLS_PAGE + 1, cursor=cursor)
        page = CALLS_ORDER.page(rows, _CALLS_PAGE)
        calls.extend(page.items)
        if not page.has_more or not page.next_cursor:
            break
        cursor = CALLS_ORDER.parse(page.next_cursor)
    return calls


def _read_session(
    auth_data: Dict[str, Any], tenant_id: str, session_id: Optional[str], contract: Dict[str, Any]
) -> Dict[str, Any]:
    """Read a capture session of the contract's project (``pacts:view`` required).

    Raises:
        HTTPException: 403 without ``pacts:view``; 422 without ``session`` or for a session of
            another project; 404 for an unknown, expired or foreign session.
    """
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    if not session_id:
        raise _refuse(422, CODE_INVALID, "source=capture needs `session`: a capture session's id", location="session")
    try:
        session = read_session(db.execute_query, tenant_id, session_id)
    except CaptureNotFoundError as exc:
        raise _refuse(404, CODE_SESSION_NOT_FOUND, str(exc)) from exc
    project = (contract.get("project") or {}).get("slug")
    if session["project"] != project:
        raise _refuse(
            422,
            CODE_INVALID,
            f"The session recorded calls to project '{session['project']}'; this contract is bound to '{project}'.",
            location="session",
        )
    return session


def _run_harvest(
    auth_data: Dict[str, Any], tenant_id: str, run_id: Optional[str], contract: Dict[str, Any]
) -> Harvest:
    """Read the evidence of an Arazzo workflow run and turn it into one trace candidate.

    Reading evidence needs ``verification_evidence:view``, as ``GET /v1/verification-runs/{id}`` does.

    Raises:
        HTTPException: 403 without the permission; 422 without ``run``, for evidence that is not a
            workflow run of the contract's project, or a run with no step that got a response; 404
            for an unknown run.
    """
    enforce_permission(db, auth_data, Resource.VERIFICATION_EVIDENCE, Action.VIEW)
    if not run_id:
        raise _refuse(
            422, CODE_INVALID, "source=workflow-run needs `run`: the verification run's id", location="run"
        )
    try:
        record = get_run(tenant_id, run_id).model_dump(mode="json")
    except EvidenceValidationError as exc:
        raise _refuse(404, CODE_RUN_NOT_FOUND, str(exc)) from exc
    version_id = str((record.get("source") or {}).get("version_id") or "")
    projection = db.get_version_source_projection(version_id, tenant_id) if version_id else None
    project = (contract.get("project") or {}).get("slug")
    if (record.get("source") or {}).get("artifact_kind") == "arazzo_workflow" and (
        projection is None or projection.get("project_slug") != project
    ):
        raise _refuse(
            422,
            CODE_INVALID,
            f"The run read its workflow from a version that is not in project '{project}', which this contract is "
            "bound to.",
            location="run",
        )
    revision = f"project/{project}/{version_id}" if projection else None
    try:
        return trace_harvest_from_run(record, revision=revision)
    except WorkflowRunTraceError as exc:
        raise _refuse(422, CODE_INVALID, str(exc), location="run") from exc


def _harvest(
    source: str,
    body: bytes,
    auth_data: Dict[str, Any],
    tenant_id: str,
    contract: Dict[str, Any],
    bound: BoundVersion,
    *,
    filters: HarFilters,
    session_id: Optional[str],
) -> Harvest:
    """The candidates of one source (see :mod:`app.contract_seed`).

    Raises:
        HTTPException: 403 / 404 / 422 (see :func:`_capture_harvest`), or 422 for a missing body.
        ExchangeParseError: A HAR capture or exchange JSON that cannot be read.
    """
    index = bound.index()
    assert index is not None  # The caller refused a version that could not be read.
    if source == "examples":
        return candidates_from_examples(bound.document)
    if source == "capture":
        return _capture_harvest(auth_data, tenant_id, session_id, contract, bound)
    if not body.strip():
        what = "the HAR capture" if source == "har" else "the call as exchange JSON"
        raise _refuse(422, CODE_INVALID, f"source={source} needs a body: {what}", location="body")
    if source == "har":
        return candidates_from_har(body, index, filters)
    return candidates_from_tryit(body)


def _trace_review(
    source: str,
    auth_data: Dict[str, Any],
    tenant_id: str,
    contract: Dict[str, Any],
    bound: BoundVersion,
    *,
    session_id: Optional[str],
    run_id: Optional[str],
    workflow_id: Optional[str],
    entropy: bool,
) -> Dict[str, Any]:
    """The review of a trace source: ``workflow-run``, or ``capture`` with ``workflow`` (SCT-4.4).

    The workflow is read from the trace's ``workflow.revision`` (the run's version), else from the
    contract's bound version; the steps are checked against the bound version, as a run does.

    Raises:
        HTTPException: see :func:`_run_harvest` and :func:`_read_session`.
        CheckError: 404 when the version stores no such workflow.
    """
    if source == SOURCE_WORKFLOW_RUN:
        harvest = _run_harvest(auth_data, tenant_id, run_id, contract)
    else:
        session = _read_session(auth_data, tenant_id, session_id, contract)
        harvest = trace_harvest_from_capture(
            _read_calls(tenant_id, session["id"]), str(workflow_id), document=bound.document
        )
        harvest.notes.insert(
            0,
            f"Calls of {session['consumer']}@{session['consumer_version']} to the mock of "
            f"{session['project']} {session['version']}, in the order the mock received them.",
        )
    trace = (harvest.candidates[0].exchange.get("trace") or {}) if harvest.candidates else {}
    named = (trace.get("workflow") or {}) if trace else {"id": workflow_id}
    ref = str(named.get("revision") or bound.reference)
    loaded = load_workflow(ref, str(named.get("id")), tenant_id=tenant_id, database=db)
    policy, stored_policy = build_policy(
        contract, workspace_ignore=workspace_ignore_rules(db.execute_query, tenant_id)
    )
    return review_trace_candidates(
        harvest,
        workflow=loaded,
        spec=bound.spec,  # type: ignore[arg-type]
        redact=build_case_redactor(bound, entropy_detection=entropy),
        policy=policy,
        mode=stored_policy["mode"],
        existing=list_cases(db.execute_query, tenant_id, contract["id"]),
    )


def _suite_schema(suite: Dict[str, Any], wanted: Optional[str], tenant_id: str, bound: BoundVersion) -> Optional[str]:
    """The schema a suite's payloads are checked against, as a schema case names it.

    Args:
        suite: The suite's row.
        wanted: The ``schema`` query parameter; it wins over the suite's own.
        tenant_id: The caller's tenant.
        bound: The contract's bound version.

    Returns:
        ``wanted``; else the component schema the suite's type is in the bound version; else, for a
        suite attached to the whole artifact, the only component schema there is. ``None`` when none
        of them is one.

    Raises:
        HTTPException: 422 when the version has no schema ``wanted``.
    """
    if wanted:
        if not bound.has_schema(wanted):
            raise _refuse(422, CODE_INVALID, f"{bound.reference} has no schema '{wanted}'", location="schema")
        return wanted
    own = suite.get("ref_type")
    if not own:
        names = SpecSchemas(bound.schemas or {}).names()
        return names[0] if len(names) == 1 else None
    if bound.has_schema(str(own)):
        return str(own)
    # A suite may keep a type's canonical key (`shop.Order`), which the document does not spell.
    revision = (bound.version or {}).get("revision_id")
    if not revision:
        return None
    project = str(bound.reference).split("/")[1]
    try:
        reference = parse_schema_reference(f"project/{project}/{revision}/{own}")
        named = resolve_schema_reference(reference, tenant_id=tenant_id).coordinates.get("type_name")
    except SchemaReferenceError:
        return None
    return str(named) if named and bound.has_schema(str(named)) else None


def _suite_review(
    auth_data: Dict[str, Any],
    tenant_id: str,
    contract: Dict[str, Any],
    bound: BoundVersion,
    *,
    suite_id: Optional[str],
    schema: Optional[str],
    entropy: bool,
) -> Dict[str, Any]:
    """The review of ``source=suite`` (SCT-9.9): a Test bench suite's payloads as schema cases.

    Reading a suite needs ``types:view``, as ``GET …/schema-suites/{id}`` does. The suite is only read.

    Raises:
        HTTPException: 403 without ``types:view``; 422 without ``suite`` or for a ``schema`` the version
            does not have; 404 for an unknown suite.
        CheckError: 413 when the payloads are not checked within the budget.
    """
    enforce_permission(db, auth_data, Resource.TYPES, Action.VIEW)
    if not suite_id:
        raise _refuse(422, CODE_INVALID, "source=suite needs `suite`: a Test bench suite's id", location="suite")
    suite = db.get_schema_test_suite(tenant_id, suite_id)
    if suite is None:
        raise _refuse(404, CODE_SUITE_NOT_FOUND, f"No Test bench suite '{suite_id}' in this workspace.")
    payloads = db.list_schema_test_suite_payloads(tenant_id, suite_id)
    project = contract.get("project") or {}
    # A suite on anything else is reported whole, whatever schema was asked for.
    named = None if suite_problem(suite, project) else _suite_schema(suite, schema, tenant_id, bound)
    policy, stored_policy = build_policy(
        contract, workspace_ignore=workspace_ignore_rules(db.execute_query, tenant_id)
    )
    return review_schema_candidates(
        candidates_from_suite(suite, payloads, project=project, schema=named),
        document=bound.schemas or {},
        redact=build_case_redactor(bound, entropy_detection=entropy),
        policy=policy,
        mode=stored_policy["mode"],
        existing=list_cases(db.execute_query, tenant_id, contract["id"]),
        time_budget_seconds=settings.contracts_check_time_budget_seconds,
    )


def _run(
    body: bytes,
    auth_data: Dict[str, Any],
    contract_slug: str,
    source: str,
    filters: HarFilters,
    session_id: Optional[str],
    run_id: Optional[str] = None,
    workflow_id: Optional[str] = None,
    suite_id: Optional[str] = None,
    schema: Optional[str] = None,
) -> Dict[str, Any]:
    """Everything after the body is read: permission, budget, the source, the review.

    Runs in the thread pool (it reads the database and may walk a 64 MiB capture).

    Returns:
        The review.

    Raises:
        HTTPException: 403, 404, 409, 413, 422 or 429.
    """
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    tenant_id = str(tenant_id)
    enforce_contract_check_budget(tenant_id, _KIND)
    candidates = 0
    try:
        try:
            contract = read_contract(db.execute_query, tenant_id, slug=contract_slug)
        except ContractNotFoundError as exc:
            raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc
        bound = load_bound_version(contract, tenant_id, db)
        # A suite's payloads need only the version's schemas; every other source needs its operations.
        if (bound.schemas if source == SOURCE_SUITE else bound.spec) is None:
            raise _refuse(
                409,
                CODE_VERSION_UNAVAILABLE,
                f"Candidates are checked against the contract's bound version, which cannot be read: {bound.problem}",
                reference=bound.reference,
            )
        entropy = bool(load_tenant_scrub_policy(tenant_id).entropy_detection)
        if source == SOURCE_SUITE:
            review = _suite_review(
                auth_data, tenant_id, contract, bound, suite_id=suite_id, schema=schema, entropy=entropy
            )
            candidates = len(review["candidates"])
        elif source == SOURCE_WORKFLOW_RUN or workflow_id:
            review = _trace_review(
                source,
                auth_data,
                tenant_id,
                contract,
                bound,
                session_id=session_id,
                run_id=run_id,
                workflow_id=workflow_id,
                entropy=entropy,
            )
            candidates = len(review["candidates"])
        else:
            policy, stored_policy = build_policy(
                contract, workspace_ignore=workspace_ignore_rules(db.execute_query, tenant_id)
            )
            harvest = _harvest(
                source, body, auth_data, tenant_id, contract, bound, filters=filters, session_id=session_id
            )
            candidates = len(harvest.candidates)
            review = review_candidates(
                harvest,
                spec=bound.spec,
                redact=build_case_redactor(bound, entropy_detection=entropy),
                policy=policy,
                mode=stored_policy["mode"],
                existing=list_cases(db.execute_query, tenant_id, contract["id"]),
                time_budget_seconds=settings.contracts_check_time_budget_seconds,
            )
    except ExchangeParseError as exc:
        count_contract_check(_KIND, "invalid", candidates)
        problem = exc.as_dict()
        raise _refuse(
            422,
            CODE_UNREADABLE,
            str(exc),
            reason=problem.get("code"),
            line=problem.get("line"),
            index=problem.get("index"),
            location=problem.get("location"),
        ) from exc
    except (RunRefusedError, ContractInvalidError) as exc:
        count_contract_check(_KIND, "invalid", candidates)
        raise _refuse(422, CODE_INVALID, str(exc)) from exc
    except CheckError as exc:
        count_contract_check(_KIND, "too-large" if exc.status_code == 413 else "invalid", candidates)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except HTTPException:
        count_contract_check(_KIND, "invalid", candidates)
        raise
    count_contract_check(_KIND, "ok", candidates)
    return {
        **review,
        "reference": bound.reference,
        "version": bound.version,
        "revision_hash": (contract.get("revision") or {}).get("content_hash"),
    }


# -------------------------------------------------------------------------------------- route


@router.post(
    "/{tenant_slug}/contracts/{contract_slug}/cases/from",
    summary="Build candidate cases from a source",
    description=(
        "Build candidate cases for a contract from what you already have, and get them back **for review**: each "
        "candidate redacted, resolved to an operation and checked against the contract's bound version. "
        "**Nothing is saved** — send the candidates you keep (each one's `case`) to `POST …/cases`.\n\n"
        "`source` says where the cases come from; its material is the request body:\n\n"
        "- **`examples`** — the bound version's own examples: one case per operation × response example, its "
        "request built from the parameter and request-body examples. What a valid request needs and the spec "
        "gives no example for is built from the schema and listed in `origin.synthesized`. No body.\n"
        "- **`har`** — the body is a HAR capture, as the file is (up to 64 MiB; walked one entry at a time). "
        "`url`, `method` and `status` filter its entries.\n"
        "- **`capture`** — a mock capture session of a consumer, named by `session`: its real calls and the "
        "mock's answers. With field-usage reports the cases are read as the consumer reads them (`reading.mode` "
        "is `consumer`) and each response is trimmed to the fields it read. Also needs `pacts:view`, as reading "
        "the session does. No body.\n"
        "- **`tryit`** — the body is the request and response of a Try-it or mock try-out call, as exchange JSON "
        "(`apiome.contract.exchange/v1`: one exchange, an array or a document).\n"
        "- **`workflow-run`** — the evidence of an `apiome arazzo run`, named by `run`: one **trace case** whose "
        "calls are the run's steps, `stepId` known. The evidence keeps each step's method, path and status only, so "
        "the trace is `recorded: status` and what reads headers, the query or bodies is left unchecked. Also needs "
        "`verification_evidence:view`. No body.\n"
        "- **`suite`** — a Test bench suite, named by `suite`: one **schema case** per payload, with its name and "
        "expectation (`valid` for the class `valid`, else `invalid`). `schema` names the schema when the suite names "
        "none the version has. The suite is not changed. A suite on a registry type, a Catalog item or another project "
        "gives no candidate and is counted in `summary.skipped`, as are XML payloads. Also needs `types:view`. "
        "No body.\n\n"
        "`capture` with `workflow` (a `workflowId`) proposes one **trace case** too: the session's calls, in the "
        "order the mock received them, mapped onto that workflow's steps. A trace candidate is checked with the "
        "trace engine against the stored workflow (the run's version, else the bound version).\n\n"
        "`har` and `capture` keep one call per operation and status; the rest are counted as `duplicate`. A call "
        "that lands on no operation of the bound version is not a candidate. At most 500 candidates come back; "
        "`summary.skipped` counts everything that was read and not kept, by reason.\n\n"
        "Requires `contracts:edit`; API keys need `contracts:write`. Counted against the workspace's contract "
        "check budget; not audited, because it stores nothing."
    ),
    response_model=CasesFromOut,
    openapi_extra={
        "requestBody": {
            "required": False,
            "description": "`source=har`: the HAR capture. `source=tryit`: exchange JSON. Otherwise empty.",
            "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
        }
    },
    responses={
        404: {
            "description": (
                "No such contract, `contracts-cases-from-session-not-found`, `contracts-cases-from-run-not-found`, "
                "`contracts-cases-from-suite-not-found`, or `contracts-trace-workflow-not-found`."
            )
        },
        409: {"description": "`contracts-cases-from-version-unavailable`: the bound version cannot be read."},
        413: {
            "description": (
                "`contracts-check-too-large` (the body is over the limit) or `contracts-check-over-time-budget` "
                "(narrow the capture with the filters)."
            )
        },
        422: {
            "description": (
                "`contracts-cases-from-invalid` (a missing `session`, `run`, `suite` or body, a session or run of "
                "another project, a `schema` the version does not have, a run that is not a workflow run, a bad status "
                "filter) or `contracts-cases-from-input-unreadable` (with `reason`, `line`, `index`)."
            )
        },
        429: {"description": "`contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`."},
    },
)
async def build_cases_from_source(
    tenant_slug: str,
    contract_slug: str = Path(..., description="The contract's handle.", examples=["checkout-flow"]),
    source: Source = Query(..., description="Where the candidate cases come from."),
    url: Optional[List[str]] = Query(
        default=None,
        description="`har`: keep entries whose URL matches (a glob with `*` or `?`, else a substring). Repeatable.",
    ),
    method: Optional[List[str]] = Query(default=None, description="`har`: keep entries with this method. Repeatable."),
    status: Optional[List[str]] = Query(
        default=None, description="`har`: keep entries with this status (`201`) or class (`2xx`). Repeatable."
    ),
    session: Optional[str] = Query(default=None, max_length=64, description="`capture`: the capture session's id."),
    run: Optional[str] = Query(
        default=None, max_length=64, description="`workflow-run`: the verification run (evidence) id."
    ),
    workflow: Optional[str] = Query(
        default=None,
        max_length=200,
        description="`capture`: a `workflowId` — the session's calls become one trace case of that workflow.",
    ),
    suite: Optional[str] = Query(default=None, max_length=64, description="`suite`: the Test bench suite's id."),
    schema: Optional[str] = Query(
        default=None,
        min_length=1,
        max_length=2000,
        description=(
            "`suite`: the schema the payloads are checked against, a component schema's name or a JSON Pointer. It "
            "wins over the suite's own."
        ),
    ),
    # Authentication is resolved before the body: an unauthenticated caller is refused before
    # a capture of tens of megabytes is read.
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    body: bytes = Depends(read_contract_cases_body),
) -> Dict[str, Any]:
    """Build candidate cases from a source and return them for review.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        contract_slug: The handle.
        source: ``examples``, ``har``, ``capture``, ``tryit``, ``workflow-run`` or ``suite``.
        url: HAR URL filters.
        method: HAR method filters.
        status: HAR status filters.
        session: The capture session.
        run: The verification run of ``workflow-run``.
        workflow: The workflow a capture session's calls are a trace of.
        suite: The Test bench suite of ``suite``.
        schema: The schema a suite's payloads are checked against.
        auth_data: The authenticated principal.
        body: The request body, read within the body limit.

    Returns:
        The review (:class:`CasesFromOut`).

    Raises:
        HTTPException: see :func:`_run`.
    """
    del tenant_slug
    filters = HarFilters(urls=tuple(url or ()), methods=tuple(method or ()), statuses=tuple(status or ()))
    if source != "har" and (filters.urls or filters.methods or filters.statuses):
        raise _refuse(422, CODE_INVALID, "`url`, `method` and `status` filter a HAR capture only", location="source")
    if source != "capture" and session:
        raise _refuse(422, CODE_INVALID, "`session` names a capture session (source=capture)", location="session")
    if source != SOURCE_WORKFLOW_RUN and run:
        raise _refuse(422, CODE_INVALID, "`run` names a workflow run's evidence (source=workflow-run)", location="run")
    if source != SOURCE_SUITE and (suite or schema):
        location = "suite" if suite else "schema"
        raise _refuse(
            422, CODE_INVALID, f"`{location}` belongs to a Test bench suite (source=suite)", location=location
        )
    if source != "capture" and workflow:
        raise _refuse(
            422, CODE_INVALID, "`workflow` makes a capture session one trace (source=capture)", location="workflow"
        )
    if workflow is not None and not workflow.strip():
        raise _refuse(422, CODE_INVALID, "`workflow` is a workflowId", location="workflow")
    return await run_in_threadpool(
        _run,
        body,
        auth_data,
        contract_slug,
        source,
        filters,
        session,
        run,
        workflow.strip() if workflow else None,
        suite,
        schema,
    )
