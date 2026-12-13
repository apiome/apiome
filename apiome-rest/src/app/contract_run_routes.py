"""``/v1/tenants/{tenant}/contracts/{slug}/runs`` and ``…/status`` — contract runs, SCT-3.3 (#7387).

Start a run of a saved contract, read its history, read one run (or export it), read one case of a
run, and read the contract's latest verdict per version-policy target. SCT-3.4 (#7388) adds
``…/schedule``: read, set or remove the contract's run schedule (:mod:`app.contract_schedule`).

* **Permissions** (``docs/contracts-permission-matrix.json``): starting a run needs
  ``contracts:create`` (API keys ``contracts:write``) and is audited as ``contracts.run.create``;
  reads need ``contracts:view`` (``contracts:read``).
* **A run** checks every enabled case of the contract's current revision against the version its
  policy names (or the ``version`` override) with the check engine, and is stored with the revision,
  the version and the spec's content stamp (:mod:`app.contract_run_service`). Runs never change once
  finished.
* **Large runs are jobs.** A run of more enabled cases than ``contracts_run_inline_max_cases``
  answers ``202`` in state ``running``; ``cases_done`` shows its progress. Others answer ``201``
  finished.
* **Exports**: ``GET …/runs/{n}`` with ``Accept: application/junit+xml``, ``text/markdown`` or
  ``application/sarif+json`` renders the run's report as the SCT-2.5 check does.
* **Retention** (:func:`app.contract_run_store.prune_contract_runs`): a run removed by the workspace's
  rule answers ``404`` saying so.
* **A project's verdicts** (SCT-6.7, #7409): ``GET …/contracts/runs/by-version?project=`` counts a project's
  contracts and their latest verdicts, over all and per version, for the links beside a project, its
  versions and a catalog item. It lives on :data:`workspace_router` too.
* **Every run of the workspace** (SCT-6.5, #7407): ``GET /v1/tenants/{tenant}/contracts/runs`` lists the
  runs of every live contract, newest first, filtered by contract, project, version, verdict, trigger
  and start date, in keyset pages. It lives on :data:`workspace_router`, which ``app.main`` mounts before
  the contract routes so ``runs`` is not read as a contract handle (``runs`` is a reserved handle, V473).
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import validate_authentication
from .config import settings
from .consumer_contract_store import actor_from_auth
from .contract_automation import policy_target_key
from .contract_check_report import negotiate_format, render_report
from .contract_check_service import CheckError
from .contract_model import ContractInvalidError, pinned_version
from .contract_run_jobs import build_live_plan, contract_run_payload, submit_contract_run
from .contract_run_live import LivePlan, LiveRefusedError, live_out, refuse_live
from .contract_run_service import (
    RunPlan,
    RunRefusedError,
    build_policy,
    execute_run,
    has_schema_cases,
    resolve_target,
    run_report,
    select_cases,
)
from .contract_run_store import (
    RunNotFoundError,
    fail_run,
    latest_runs_by_version,
    list_run_cases,
    list_runs,
    list_workspace_runs,
    project_contract_verdicts,
    read_run,
    read_run_case,
    run_settings,
    start_run,
)
from .contract_runner import AuthResolutionError
from .contract_schedule import ContractScheduleError, delete_schedule, put_schedule, read_schedule, schedule_out
from .contract_service import resolve_project_id
from .contract_settings_service import workspace_ignore_rules
from .contract_store import ContractNotFoundError, list_cases, read_contract, read_revision
from .contracts_audit import record_contract_audit
from .database import db
from .gate_report_emit import GATE_FORMAT_JSON
from .job_api import job_location, prefer_header, submit_wait_seconds
from .job_submit import wait_for_job_blocking
from .permissions import Action, Resource, enforce_permission
from .revision_deprecation import is_uuid_string
from .verification_target import CODE_NOT_FOUND as CODE_TARGET_NOT_FOUND
from .verification_target import TargetValidationError
from .verification_target_store import actor_from_auth as target_actor_from_auth
from .verification_target_store import resolve_target as resolve_live_target

__all__ = ["router", "workspace_router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])
#: ``GET …/contracts/runs``: mounted before the contract routes, whose ``…/contracts/{slug}`` would match it.
workspace_router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

#: The largest page of runs, and the default.
MAX_RUNS_PAGE = 100
DEFAULT_RUNS_PAGE = 50

#: ``contracts-schedule-not-found``: the contract has no schedule (SCT-3.4).
CODE_SCHEDULE_NOT_FOUND = "contracts-schedule-not-found"
#: ``contracts-run-live-auth``: the live target's credential could not be opened (SCT-8.4).
CODE_LIVE_AUTH = "contracts-run-live-auth"
#: ``contracts-run-not-finished``: an export of a run still checking.
CODE_RUN_NOT_FINISHED = "contracts-run-not-finished"

_SLUG_PATH = Path(..., description="The contract's handle.", examples=["checkout-flow"])
_RUN_PATH = Path(..., ge=1, description="The run number (#1 is the contract's first run).")

Trigger = Literal["manual", "cli", "publish", "schedule", "draft-change"]
RunVerdictFilter = Literal["passed", "failed", "unchecked", "running", "error"]


# ------------------------------------------------------------------------------------- models


class ContractRunLive(BaseModel):
    """The ``live`` option of a run: send each case's request and check the answer (SCT-8.4)."""

    model_config = ConfigDict(extra="forbid")

    target: str = Field(
        min_length=1,
        max_length=200,
        description=(
            "The verification target the requests are sent to: its slug or id. A deployment, or the hosted "
            "mock registered as a target of environment `mock`."
        ),
        examples=["staging"],
    )
    allow_mutating: bool = Field(
        default=False,
        description=(
            "Also send requests that change data (`POST`, `PUT`, `PATCH`, `DELETE`, a GraphQL mutation). Without "
            "it those cases are refused (`unchecked`). The target's policy must allow mutating methods too, and "
            "a `production` target never takes them: the run is refused."
        ),
    )


class ContractRunLiveTarget(BaseModel):
    """The verification target a live run sent its requests to, as it was when the run started."""

    id: Optional[str] = None
    slug: str
    name: Optional[str] = None
    environment: Optional[str] = None
    protocol: Optional[str] = None
    base_url: Optional[str] = None


class ContractRunLiveOut(BaseModel):
    """What a run stores about its ``live`` option."""

    target: ContractRunLiveTarget
    allow_mutating: bool = False
    outcome: Optional[Literal["could-not-connect"]] = Field(
        default=None,
        description=(
            "`could-not-connect` when the target did not answer the run's first request: the run ends in state "
            "`error` — it could not be run, which is not a failed verdict."
        ),
    )


class ContractRunBody(BaseModel):
    """The body of ``POST …/runs`` (every field optional)."""

    model_config = ConfigDict(extra="forbid")

    version: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=255,
        description=(
            "Check against this version instead of the one the policy names: a version label (drafts "
            "included), a revision id, `latest` or `latest-published`."
        ),
        examples=["3.1.0"],
    )
    profile: Optional[Literal["strict", "balanced", "lenient"]] = Field(
        default=None, description="Override the contract's profile for this run."
    )
    cases: Optional[List[str]] = Field(
        default=None,
        max_length=500,
        description="Check only these cases (ids or names); every enabled case when left out.",
    )
    trigger: Literal["manual", "cli"] = Field(
        default="manual", description="What started the run: `manual` (a person) or `cli` (a pipeline)."
    )
    message: Optional[str] = Field(default=None, max_length=1000, description="A note kept with the run.")
    live: Optional[ContractRunLive] = Field(
        default=None,
        description=(
            "Run live: send each case's stored request to this verification target and check the answer — "
            "against the version, and against the response the case stores. Left out, the run checks the "
            "stored cases."
        ),
    )


class ContractRunOut(BaseModel):
    """One run of a contract."""

    number: int = Field(description="The run number, per contract.")
    state: Literal["running", "complete", "error"]
    verdict: Optional[Literal["passed", "failed", "unchecked"]] = Field(
        default=None, description="`null` until complete."
    )
    revision_number: int = Field(description="The contract revision whose cases were checked.")
    version_id: Optional[str] = Field(default=None, description="The version checked (`null` once it is deleted).")
    version_label: Optional[str] = None
    spec_ref: str = Field(description="`project/{slug}/{version}` as the run resolved it.")
    spec_sha256: str = Field(description="The spec content stamp: SHA-256 of the document checked against.")
    trigger: Trigger
    actor_label: Optional[str] = None
    message: Optional[str] = None
    profile: str
    mode: str
    counts: Dict[str, int] = Field(default_factory=dict, description="Cases by verdict, and `disabled`.")
    case_count: int = Field(description="Cases the run checks.")
    cases_done: int = Field(description="Cases checked so far (progress while `running`).")
    error: Optional[str] = None
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    gate_referenced_at: Optional[datetime] = None
    policy_target: Optional[str] = Field(
        default=None,
        description=(
            "The policy target the run answers for: `latest-published`, `pinned:<version>`, or `version:<id>` "
            "(an `every-version` contract, a draft, or a `version` override). A verdict that differs from the "
            "previous run's for the same target raises `contract.verdict.changed`."
        ),
    )
    live: Optional[ContractRunLiveOut] = Field(
        default=None,
        description=(
            "Set for a live run: where its requests were sent. A live run is in the history and never the "
            "contract's verdict for a version (status, badge, gates, `contract.verdict.changed`); its "
            "`policy_target` is `null`."
        ),
    )
    job_id: Optional[str] = Field(
        default=None,
        description=(
            "Only when a worker checked (or is checking) this run: its `contract.run` job. Read the run for its "
            "progress; `POST /v1/jobs/{job_id}/cancel` stops it (it then ends in `error`)."
        ),
    )


class ContractRunPage(BaseModel):
    """One page of runs, newest first."""

    items: List[ContractRunOut]
    next_before: Optional[int] = Field(
        default=None, description="Pass as `before` for the next page; `null` at the end."
    )


class ContractWorkspaceRunOut(ContractRunOut):
    """One run in the workspace's history, with the contract and project it belongs to."""

    contract_slug: str = Field(
        description="The contract's handle: the run's address is `…/contracts/{slug}/runs/{number}`."
    )
    contract_name: str
    project_id: str
    project_name: Optional[str] = Field(default=None, description="`null` when the project is gone.")


class ContractWorkspaceRunPage(BaseModel):
    """One page of the workspace's runs, newest first."""

    items: List[ContractWorkspaceRunOut]
    next_cursor: Optional[str] = Field(
        default=None, description="Pass as `cursor` for the next page; `null` at the end."
    )


class ContractVersionVerdictOut(BaseModel):
    """How a project's contracts stand against one version."""

    version_id: str
    version_label: str
    contracts: int = Field(description="Live contracts with a finished run against this version.")
    verdict: Literal["passed", "failed", "unchecked"] = Field(
        description="The worst of each contract's newest finished run against this version."
    )


class ContractProjectVerdictsOut(BaseModel):
    """A project's contract count and latest verdicts."""

    project_id: str
    contracts: int = Field(description="Live contracts bound to the project.")
    verdict: Literal["passed", "failed", "unchecked", "never-run"] = Field(
        description=(
            "The worst of each contract's newest finished run: `failed`, then `unchecked`, then `never-run`, "
            "else `passed` (`never-run` without contracts)."
        )
    )
    versions: List[ContractVersionVerdictOut] = Field(
        description="The versions contracts were run against, the most recently run first (at most 500)."
    )


class ContractRunCaseOut(BaseModel):
    """One checked case of a run."""

    position: int
    case_id: Optional[str] = None
    name: str
    verdict: Literal["passed", "failed", "unchecked"]
    operation: Optional[Dict[str, Any]] = None
    entry: Dict[str, Any] = Field(description="The check report entry: resolution, findings, reason.")


class ContractRunDetail(BaseModel):
    """A run and, once finished, its report."""

    run: ContractRunOut
    report: Optional[Dict[str, Any]] = Field(
        default=None, description="The check report rebuilt from the stored run (`null` while running)."
    )


class ContractStatusTarget(BaseModel):
    """One version the policy covers, and its newest finished run."""

    version_id: Optional[str] = None
    version_label: Optional[str] = None
    verdict: Literal["passed", "failed", "unchecked", "never-run"]
    run: Optional[ContractRunOut] = None


class ContractStatusOut(BaseModel):
    """The contract's latest verdict per version-policy target, for badges and gates."""

    contract: str
    version_policy: str
    verdict: Literal["passed", "failed", "unchecked", "never-run"] = Field(
        description=(
            "The worst target: `failed`, then `unchecked`, then `never-run` (a target with no run), else `passed`."
        )
    )
    targets: List[ContractStatusTarget]


class ContractScheduleBody(BaseModel):
    """A contract's run schedule."""

    model_config = ConfigDict(extra="forbid")

    cadence: Union[int, str] = Field(
        description=(
            "How often: a preset (`5m`, `15m`, `30m`, `hourly`, `6h`, `12h`, `daily`, `weekly`) or a number of "
            "seconds from 300 (5 minutes) to 2592000 (30 days)."
        ),
        examples=["daily"],
    )
    enabled: bool = Field(default=True, description="Whether it runs; a paused schedule keeps its history.")


class ContractScheduleOut(BaseModel):
    """A contract's run schedule and how its last tick went."""

    cadence_seconds: int = Field(description="Seconds between runs.")
    enabled: bool
    last_run_at: Optional[datetime] = Field(default=None, description="When it last asked for a run.")
    last_status: Optional[Literal["passed", "failed", "errored"]] = Field(
        default=None, description="The verdict of the last scheduled run that ran (`errored`: it could not run)."
    )
    last_success_at: Optional[datetime] = None
    consecutive_failures: int = 0
    run_count: int = Field(default=0, description="Ticks so far (a tick whose pair already ran adds no run).")
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


# ------------------------------------------------------------------------------------ helpers


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant, or ``403``."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _contract(tenant_id: str, slug: str) -> Dict[str, Any]:
    """A live contract by handle (``404`` otherwise)."""
    try:
        return read_contract(db.execute_query, tenant_id, slug=slug)
    except ContractNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc


def _run_not_found(tenant_id: str, contract: Dict[str, Any], number: int) -> HTTPException:
    """``404`` for a missing run — saying so when retention removed it."""
    rows = db.execute_query(
        "SELECT MAX(number) AS last FROM apiome.contract_run WHERE tenant_id = %s::uuid AND contract_id = %s::uuid",
        (tenant_id, contract["id"]),
    )
    last = dict(rows[0]).get("last") if rows else None
    if last is not None and number <= int(last):
        count, days = run_settings(db.execute_query, tenant_id)
        message = f"This run was removed by the retention rule (keep {count} runs, {days} days)."
        return HTTPException(status_code=404, detail={"code": "contracts-run-pruned", "message": message})
    return HTTPException(
        status_code=404, detail={"code": RunNotFoundError.code, "message": f"No run {number} of this contract."}
    )


def _run(tenant_id: str, contract: Dict[str, Any], number: int) -> Dict[str, Any]:
    """One run of the contract (``404`` otherwise)."""
    try:
        return read_run(db.execute_query, tenant_id, contract["id"], number)
    except RunNotFoundError as exc:
        raise _run_not_found(tenant_id, contract, number) from exc


def _combine(verdicts: List[str]) -> str:
    """The status verdict of several targets: the worst of failed, unchecked, never-run, passed.

    A target with no run is not verified, so it keeps the status from reading ``passed``.
    """
    for verdict in ("failed", "unchecked", "never-run"):
        if verdict in verdicts:
            return verdict
    return "passed" if verdicts else "never-run"


def _encode_run_cursor(run: Dict[str, Any]) -> str:
    """The opaque cursor after a run: base64url of ``[started_at ISO, id]``."""
    started = run["started_at"]
    started_text = started.isoformat() if isinstance(started, datetime) else str(started)
    raw = json.dumps([started_text, run["id"]]).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_run_cursor(cursor: Optional[str]) -> Optional[Tuple[str, str]]:
    """Read a cursor from :func:`_encode_run_cursor` (``422`` when it is not one)."""
    if not cursor:
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        started, run_id = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if not isinstance(started, str) or not is_uuid_string(str(run_id)):
            raise ValueError("not a cursor")
        datetime.fromisoformat(started)
        return started, str(run_id)
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError) as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "contracts-run-invalid", "message": "not a cursor from this list", "location": "cursor"},
        ) from exc


# --------------------------------------------------------------------------------------- routes


@workspace_router.get(
    "/{tenant_slug}/contracts/runs",
    summary="List every run of the workspace",
    description=(
        "Every run of the workspace's live contracts, newest first: the Contracts **Runs** page. Filter by "
        "`contract` (a handle), `project` (an id or slug), `version` (a label or version id), `verdict` (`passed`, "
        "`failed`, `unchecked`, or `running` / `error` for the state), `trigger` and `since` (runs started at or "
        "after this time). Each run carries its contract's handle and name and its project. Pages hold at most "
        "100; follow `next_cursor`. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractWorkspaceRunPage,
)
def list_workspace_contract_runs(
    tenant_slug: str,
    contract: Optional[str] = Query(default=None, max_length=128, description="Only runs of this contract (handle)."),
    project: Optional[str] = Query(
        default=None, max_length=200, description="Only runs of contracts bound to this project (id or slug)."
    ),
    version: Optional[str] = Query(default=None, max_length=255, description="Only runs against this version."),
    verdict: Optional[RunVerdictFilter] = Query(default=None, description="Only runs with this verdict or state."),
    trigger: Optional[Trigger] = Query(default=None, description="Only runs started this way."),
    since: Optional[datetime] = Query(default=None, description="Only runs started at or after this time."),
    limit: int = Query(default=DEFAULT_RUNS_PAGE, ge=1, le=MAX_RUNS_PAGE, description="Page size (at most 100)."),
    cursor: Optional[str] = Query(default=None, max_length=1000, description="`next_cursor` of the previous page."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List every run of the workspace.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        contract: Contract handle filter.
        project: Project filter (id or slug); an unknown project lists nothing.
        version: Version filter.
        verdict: Verdict or state filter.
        trigger: Trigger filter.
        since: Earliest start time.
        limit: Page size.
        cursor: The previous page's ``next_cursor``.
        auth_data: The authenticated principal.

    Returns:
        ``{items, next_cursor}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    after = _decode_run_cursor(cursor)
    try:
        project_id = resolve_project_id(db.execute_query, tenant_id, project) if project else None
    except ContractInvalidError:
        return {"items": [], "next_cursor": None}
    rows = list_workspace_runs(
        db.execute_query,
        tenant_id,
        limit=limit + 1,
        after=after,
        contract=(contract or "").strip() or None,
        project_id=project_id,
        verdict=verdict,
        trigger=trigger,
        version=(version or "").strip() or None,
        since=since.isoformat() if since else None,
    )
    page = rows[:limit]
    return {
        "items": [ContractWorkspaceRunOut.model_validate(row).model_dump(mode="json") for row in page],
        "next_cursor": _encode_run_cursor(page[-1]) if len(rows) > limit and page else None,
    }


@workspace_router.get(
    "/{tenant_slug}/contracts/runs/by-version",
    summary="Read a project's contract count and latest verdicts",
    description=(
        "How many live contracts are bound to a project or Catalog item (`project`, an id or slug) and how they "
        "stand: over each contract's newest finished run, and for every version contracts were run against. Each "
        "verdict is the worst: `failed`, then `unchecked`, then `never-run`, else `passed`. A version no contract "
        "was run against is not listed. An id outside this workspace counts no contracts. Requires "
        "`contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractProjectVerdictsOut,
    responses={404: {"description": "`contracts-project-not-found`: no project or Catalog item with this slug."}},
)
def read_project_contract_verdicts(
    tenant_slug: str,
    project: str = Query(min_length=1, max_length=200, description="The project or Catalog item (id or slug)."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read a project's contract count and latest verdicts.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        project: The project or catalog item (id or slug).
        auth_data: The authenticated principal.

    Returns:
        ``{project_id, contracts, verdict, versions}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    try:
        project_id = resolve_project_id(db.execute_query, tenant_id, project)
    except ContractInvalidError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "contracts-project-not-found", "message": "No project or Catalog item with this slug."},
        ) from exc
    counts, versions = project_contract_verdicts(db.execute_query, tenant_id, project_id)
    return {
        "project_id": project_id,
        "contracts": sum(counts.values()),
        "verdict": _combine(list(counts)),
        "versions": [
            {
                "version_id": version["version_id"],
                "version_label": version["version_label"],
                "contracts": sum(version["counts"].values()),
                "verdict": _combine(list(version["counts"])),
            }
            for version in versions
        ],
    }


def _live_plan(
    tenant_id: str, live: ContractRunLive, spec: Any, auth_data: Dict[str, Any], user_id: Optional[str]
) -> LivePlan:
    """Resolve a run's ``live`` option: the target, its credential and the redactor for the answers.

    Nothing is sent here; a live run that may not start fails before the run is opened. Resolving the
    target is audited in the target ledger (ECA-1.2), refusals included.

    Args:
        tenant_id: The caller's tenant.
        live: The run's ``live`` option.
        spec: The version the run checks against (its document and revision feed the redactor).
        auth_data: The authenticated principal.
        user_id: The acting user, as the permission check resolved it.

    Returns:
        The live plan.

    Raises:
        HTTPException: 404 ``target-not-found``; 400 for a target that cannot be used (disabled, a URL
            that no longer passes its network policy); 422 ``contracts-run-live-protocol``,
            ``contracts-run-live-mutating-production`` or ``contracts-run-live-auth``.
    """
    try:
        target = resolve_live_target(tenant_id, live.target, actor=target_actor_from_auth(auth_data, user_id))
        refuse_live(target, allow_mutating=live.allow_mutating)
        return build_live_plan(tenant_id, target, allow_mutating=live.allow_mutating, spec=spec)
    except TargetValidationError as exc:
        raise HTTPException(
            status_code=404 if exc.code == CODE_TARGET_NOT_FOUND else 400,
            detail={"code": exc.code, "message": str(exc), "location": "live.target"},
        ) from exc
    except LiveRefusedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except AuthResolutionError as exc:
        raise HTTPException(
            status_code=422, detail={"code": CODE_LIVE_AUTH, "message": str(exc), "location": "live.target"}
        ) from exc


@router.post(
    "/{tenant_slug}/contracts/{contract_slug}/runs",
    status_code=201,
    summary="Run a contract",
    description=(
        "Check every enabled case of the contract's current revision against the version its policy names — or "
        "`version` — and store the run: the revision, the version and the spec's content stamp, the verdict, the "
        "counts and each case's findings. `profile` overrides the contract's for this run; `cases` checks only "
        "the cases named (ids or names); disabled cases are counted, not checked.\n\n"
        "**Live** — with `live: {target}` each HTTP and GraphQL case's stored request is sent to that verification "
        "target through its guarded client (SSRF policy, timeouts, the target's own credential) and the answer is "
        "checked against the version *and* compared with the stored response: the same status and every field the "
        "stored response has, with the same JSON type (`live.status.changed`, `live.field.missing`, "
        "`live.field.type`). Each case's entry has a `live` block with both responses. A request that changes data "
        "is refused unless `live.allow_mutating` is set and the target's policy allows it; gRPC calls, event "
        "messages and workflow traces are not sent. A case that is refused, not sent or not answered is "
        "`unchecked`. When the target does not answer the first request the run ends in state `error` with "
        "`live.outcome: could-not-connect`. A live run never counts as the contract's verdict for a version. It "
        "also requires `verification_evidence:create`.\n\n"
        "A stored run of up to `contracts_run_inline_max_cases` enabled cases (100 by default) answers **201** "
        "finished. A larger one, and every live run, is checked by a worker (job kind `contract.run`): the "
        "request waits briefly for it (`Prefer: wait=N`, else `APIOME_JOB_SUBMIT_WAIT_SECONDS`) and answers **201** "
        "if it ended, else **202** in state `running` with the run's `job_id` and a `Link` to the job. Read the "
        "run again for `cases_done` until it ends, or cancel it with `POST /v1/jobs/{job_id}/cancel` (the run then "
        "ends in `error`). Runs never change once finished. Requires `contracts:create`; API keys need "
        "`contracts:write`."
    ),
    response_model=ContractRunOut,
    responses={
        202: {
            "description": "The run was handed to a worker (state `running`, with its `job_id`).",
            "model": ContractRunOut,
        },
        400: {"description": "The live target cannot be used: it is turned off, or its URL fails its network policy."},
        404: {"description": "No such contract, the version does not exist, or `target-not-found` for `live.target`."},
        409: {"description": "`contracts-run-project-deleted`: the contract's project is deleted."},
        422: {
            "description": (
                "`contracts-run-invalid`, or the version declares no operations. For a live run: "
                "`contracts-run-live-protocol` (the target speaks gRPC or Connect), "
                "`contracts-run-live-mutating-production` (`allow_mutating` against a production target) or "
                "`contracts-run-live-auth` (the target's credential cannot be opened)."
            )
        },
    },
)
def start_contract_run(
    tenant_slug: str,
    response: Response,
    contract_slug: str = _SLUG_PATH,
    body: ContractRunBody = Body(default_factory=ContractRunBody),
    prefer: Optional[str] = prefer_header(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Start a run of a contract.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        response: The response (status ``202`` for a run still checking, ``Location`` of the run).
        contract_slug: The handle.
        body: The run's overrides.
        prefer: The ``Prefer`` header: how long to wait for a worker-checked run (job API, #7905).
        auth_data: The authenticated principal.

    Returns:
        The run.

    Raises:
        HTTPException: 400, 404, 409 or 422.
    """
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.CREATE)
    if body.live is not None:
        # A live run sends traffic to a target, as `apiome verify contract` does.
        enforce_permission(db, auth_data, Resource.VERIFICATION_EVIDENCE, Action.CREATE)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    try:
        revision = read_revision(db.execute_query, tenant_id, contract["id"], int(contract["revision"]["number"]))
        cases, disabled = select_cases(
            revision["cases"], list_cases(db.execute_query, tenant_id, contract["id"]), body.cases
        )
        policy, policy_out = build_policy(
            contract, profile=body.profile, workspace_ignore=workspace_ignore_rules(db.execute_query, tenant_id)
        )
        spec, target = resolve_target(
            contract, tenant_id, db, version=body.version, schema_cases=has_schema_cases(cases)
        )
    except RunRefusedError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except CheckError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    live = _live_plan(tenant_id, body.live, spec, auth_data, user_id) if body.live is not None else None
    plan = RunPlan(
        spec=spec, target=target, policy=policy, policy_out=policy_out, cases=tuple(cases), disabled=disabled, live=live
    )
    # A live run sends requests to a target and a large run checks many cases: the worker does both.
    as_job = live is not None or len(cases) > settings.contracts_run_inline_max_cases
    run = start_run(
        db,
        tenant_id,
        contract["id"],
        revision={"id": revision["id"], "number": revision["number"]},
        target=target,
        policy=policy_out,
        case_count=len(cases),
        disabled=disabled,
        trigger=body.trigger,
        actor=actor_from_auth(auth_data, user_id),
        message=body.message,
        # A live run answers for a deployment, not for a policy target: it raises no verdict change.
        policy_target=None
        if live is not None
        else policy_target_key(
            contract["version_policy"], target.get("version_id"), follows_policy=body.version is None
        ),
        live=live_out(live.target, allow_mutating=live.allow_mutating) if live is not None else None,
    )
    record_contract_audit(
        db,
        auth_data,
        "contracts.run.create",
        contract_id=contract["id"],
        run_id=run["id"],
        detail={
            "slug": contract["slug"],
            "revision_id": str(revision["number"]),
            "version": target.get("version_label") or target["spec_ref"],
            "trigger": body.trigger,
            "case_count": len(cases),
            "route": "contracts",
            **(
                {"live_target": live.target.slug, "live_allow_mutating": str(live.allow_mutating).lower()}
                if live is not None
                else {}
            ),
        },
    )
    response.headers["Location"] = f"/v1/tenants/{tenant_slug}/contracts/{contract_slug}/runs/{run['number']}"
    if as_job:
        try:
            job = submit_contract_run(
                contract_run_payload(
                    tenant_id=tenant_id,
                    contract_id=contract["id"],
                    run=run,
                    cases=body.cases,
                    today=plan.today,
                    live=live,
                ),
                db=db,
            )
        except Exception:
            # Never leave an opened run ``running`` with no job to finish it.
            fail_run(db, tenant_id, run["id"], "The run could not be queued; start it again.")
            raise
        response.headers["Link"] = f'<{job_location(job.id)}>; rel="job"'
        wait_for_job_blocking(job.id, submit_wait_seconds(prefer))
        current = read_run(db.execute_query, tenant_id, contract["id"], run["number"])
        if current.get("state") == "running":
            response.status_code = 202
        return {**current, "job_id": job.id}
    execute_run(db, tenant_id, run["id"], plan)
    return read_run(db.execute_query, tenant_id, contract["id"], run["number"])


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/runs",
    summary="List a contract's runs",
    description=(
        "The contract's runs, newest first. Filter by `verdict` (`passed`, `failed`, `unchecked`, or `running` / "
        "`error` for the state), `trigger` and `version` (a label or version id). Pages hold at most 100; follow "
        "`next_before`. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractRunPage,
)
def list_contract_runs(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    limit: int = Query(default=DEFAULT_RUNS_PAGE, ge=1, le=MAX_RUNS_PAGE, description="Page size (at most 100)."),
    before: Optional[int] = Query(default=None, ge=1, description="`next_before` of the previous page."),
    verdict: Optional[RunVerdictFilter] = Query(default=None, description="Only runs with this verdict or state."),
    trigger: Optional[Trigger] = Query(default=None, description="Only runs started this way."),
    version: Optional[str] = Query(default=None, max_length=255, description="Only runs against this version."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List a contract's runs.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        limit: Page size.
        before: Only runs numbered below this.
        verdict: Verdict or state filter.
        trigger: Trigger filter.
        version: Version filter.
        auth_data: The authenticated principal.

    Returns:
        ``{items, next_before}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    rows = list_runs(
        db.execute_query,
        tenant_id,
        contract["id"],
        limit=limit + 1,
        before=before,
        verdict=verdict,
        trigger=trigger,
        version=version,
    )
    page = rows[:limit]
    return {"items": page, "next_before": page[-1]["number"] if len(rows) > limit and page else None}


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/runs/{run_number}",
    summary="Read a run (or export it)",
    description=(
        "One run and its report, rebuilt from what was stored (never re-checked). `Accept: application/junit+xml`, "
        "`text/markdown` or `application/sarif+json` downloads the report in that format once the run has finished "
        "(`409 contracts-run-not-finished` before). A run removed by the workspace's retention rule answers `404` "
        "saying so. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractRunDetail,
    responses={
        200: {
            "description": "The run, or its report in the format `Accept` asks for.",
            "content": {
                "application/junit+xml": {"schema": {"type": "string"}},
                "text/markdown": {"schema": {"type": "string"}},
                "application/sarif+json": {"schema": {"type": "object"}},
            },
        },
        404: {"description": "`contracts-run-not-found`, or `contracts-run-pruned` (removed by retention)."},
        409: {"description": "`contracts-run-not-finished`: an export of a run still checking."},
    },
)
def read_contract_run(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    run_number: int = _RUN_PATH,
    accept: Optional[str] = Header(default=None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Any:
    """Read one run, as JSON or an export.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        run_number: The run.
        accept: The ``Accept`` header, choosing the format.
        auth_data: The authenticated principal.

    Returns:
        ``{run, report}``, or the rendered report.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    run = _run(tenant_id, contract, run_number)
    fmt = negotiate_format(accept)
    finished = run["state"] == "complete"
    if fmt != GATE_FORMAT_JSON:
        if not finished:
            raise HTTPException(
                status_code=409,
                detail={"code": CODE_RUN_NOT_FINISHED, "message": "The report is available when the run ends."},
            )
        report = run_report(contract, run, list_run_cases(db.execute_query, tenant_id, run["id"]))
        text, media_type = render_report(report, fmt)
        filename = f"{contract['slug']}-run-{run['number']}.{_EXTENSIONS[fmt]}"
        return Response(
            content=text, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'}
        )
    report = run_report(contract, run, list_run_cases(db.execute_query, tenant_id, run["id"])) if finished else None
    return JSONResponse(
        content=_jsonable({"run": ContractRunOut.model_validate(run).model_dump(mode="json"), "report": report})
    )


_EXTENSIONS = {"junit": "xml", "markdown": "md", "sarif": "sarif.json", "json": "json"}


def _jsonable(value: Any) -> Any:
    """``value`` with datetimes as ISO text (the report's entries are already JSON)."""
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/runs/{run_number}/cases/{n}",
    summary="Read one case of a run",
    description=(
        "One checked case of a run, by its position among the run's checked cases (0 is the first): its verdict, "
        "the operation it resolved to and its findings. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractRunCaseOut,
)
def read_contract_run_case(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    run_number: int = _RUN_PATH,
    n: int = Path(..., ge=0, le=499, description="The case's position in the run (0-based)."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one case of a run.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        run_number: The run.
        n: The case's position.
        auth_data: The authenticated principal.

    Returns:
        The case.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    run = _run(tenant_id, contract, run_number)
    try:
        return read_run_case(db.execute_query, tenant_id, run["id"], n)
    except RunNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/status",
    summary="Read a contract's latest verdicts",
    description=(
        "The contract's newest finished run per version its policy covers, for badges and gates: `pinned:<v>` "
        "covers that version, `latest-published` the project's newest published version, `every-version` every "
        "version the contract was run against. `verdict` is the worst target's: `failed`, then `unchecked`, then "
        "`never-run` (a target with no run), else `passed`. Requires `contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractStatusOut,
)
def read_contract_status(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read a contract's latest verdict per policy target.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        auth_data: The authenticated principal.

    Returns:
        ``{contract, version_policy, verdict, targets}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    policy = contract["version_policy"]
    latest = latest_runs_by_version(db.execute_query, tenant_id, contract["id"])
    targets: List[Dict[str, Any]] = []
    if policy == "every-version":
        for run in latest:
            targets.append(
                {
                    "version_id": run.get("version_id"),
                    "version_label": run.get("version_label"),
                    "verdict": run["verdict"],
                    "run": run,
                }
            )
    else:
        wanted = pinned_version(policy)
        version_id: Optional[str] = None
        if wanted is None and not contract["project"]["deleted"]:
            version_id = db.get_latest_published_revision_id_for_project(contract["project"]["id"], tenant_id)
        match = next(
            (
                run
                for run in latest
                if (wanted is not None and wanted in (run.get("version_label"), run.get("version_id")))
                or (version_id is not None and str(version_id) == run.get("version_id"))
            ),
            None,
        )
        if wanted is not None or version_id is not None:
            targets.append(
                {
                    "version_id": (match or {}).get("version_id") or (str(version_id) if version_id else None),
                    "version_label": (match or {}).get("version_label") or wanted,
                    "verdict": match["verdict"] if match else "never-run",
                    "run": match,
                }
            )
    return {
        "contract": contract["slug"],
        "version_policy": policy,
        "verdict": _combine([target["verdict"] for target in targets]),
        "targets": targets,
    }


# ------------------------------------------------------------------------------------ schedule


def _schedule_not_found(contract_slug: str) -> HTTPException:
    """``404 contracts-schedule-not-found``."""
    return HTTPException(
        status_code=404,
        detail={"code": CODE_SCHEDULE_NOT_FOUND, "message": f"Contract '{contract_slug}' has no schedule."},
    )


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/schedule",
    description=(
        "The contract's run schedule: how often it runs against the project's latest published version, and how "
        "the last scheduled run went. **404** `contracts-schedule-not-found` when it has none. Requires "
        "`contracts:view`; API keys need `contracts:read`."
    ),
    response_model=ContractScheduleOut,
    responses={404: {"description": "No such contract, or it has no schedule."}},
)
def read_contract_schedule(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read a contract's schedule.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        auth_data: The authenticated principal.

    Returns:
        The schedule.

    Raises:
        HTTPException: 404 when the contract or its schedule does not exist.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    row = read_schedule(db.execute_query, tenant_id, contract["id"])
    if row is None:
        raise _schedule_not_found(contract_slug)
    return schedule_out(row)


@router.put(
    "/{tenant_slug}/contracts/{contract_slug}/schedule",
    description=(
        "Set the contract's run schedule (creating or replacing it). Every `cadence` the contract runs against "
        "the project's latest published version; a contract revision already run against that spec stamp is not "
        "run again. Only `latest-published` and `every-version` contracts take a schedule (**422** "
        "`contracts-schedule-invalid` otherwise, or for a cadence outside 5 minutes to 30 days). Requires "
        "`contracts:edit`; API keys need `contracts:write`."
    ),
    response_model=ContractScheduleOut,
    responses={
        404: {"description": "No such contract."},
        422: {"description": "`contracts-schedule-invalid`: a pinned contract, or a cadence out of bounds."},
    },
)
def put_contract_schedule(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    body: ContractScheduleBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Create or replace a contract's schedule.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        body: The cadence and whether it is enabled.
        auth_data: The authenticated principal.

    Returns:
        The schedule.

    Raises:
        HTTPException: 404 for an unknown contract; 422 for a pinned contract or a bad cadence.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    try:
        row = put_schedule(
            db, tenant_id, contract, cadence=body.cadence, enabled=body.enabled, actor_id=_actor_user_id(user_id)
        )
    except ContractScheduleError as exc:
        raise HTTPException(status_code=422, detail=exc.detail()) from exc
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.update",
        contract_id=contract["id"],
        detail={
            "slug": contract["slug"],
            "change": "schedule",
            "fields": ["cadence_seconds", "enabled"],
            "route": "contracts",
        },
    )
    return schedule_out(row)


@router.delete(
    "/{tenant_slug}/contracts/{contract_slug}/schedule",
    status_code=204,
    description=(
        "Remove the contract's run schedule. Runs on publish and on draft changes go on. **404** "
        "`contracts-schedule-not-found` when it has none. Requires `contracts:edit`; API keys need `contracts:write`."
    ),
    responses={404: {"description": "No such contract, or it has no schedule."}},
)
def delete_contract_schedule(
    tenant_slug: str,
    contract_slug: str = _SLUG_PATH,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Remove a contract's schedule.

    Args:
        tenant_slug: The tenant in the URL.
        contract_slug: The handle.
        auth_data: The authenticated principal.

    Returns:
        ``204``.

    Raises:
        HTTPException: 404 when the contract or its schedule does not exist.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    contract = _contract(tenant_id, contract_slug)
    if not delete_schedule(db, tenant_id, contract["id"], actor_id=_actor_user_id(user_id)):
        raise _schedule_not_found(contract_slug)
    record_contract_audit(
        db,
        auth_data,
        "contracts.contract.update",
        contract_id=contract["id"],
        detail={"slug": contract["slug"], "change": "schedule", "fields": ["deleted"], "route": "contracts"},
    )
    return Response(status_code=204)


def _actor_user_id(user_id: Any) -> Optional[str]:
    """The acting user id as the schedule stores it (``None`` for an API key or a non-UUID test id)."""
    text = str(user_id or "")
    return text if is_uuid_string(text) else None
