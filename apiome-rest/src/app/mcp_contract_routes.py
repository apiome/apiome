"""Contracts for the MCP server — SCT-5.6 (#7401).

``apiome-mcp`` serves seven tools over the workspace's Contracts — ``contract_check``,
``contract_trace_check``, ``contract_schema_check``, ``contract_list``, ``contract_get``,
``contract_run_get`` and, only when the workspace allows it, ``contract_run_start``. The work happens here,
behind internal routes the MCP server calls after it has authenticated the caller's MCP API key and checked
its scope:

* ``POST /v1/internal/mcp/contracts/check`` — :func:`app.contract_check_routes._run`: exchanges against a
  version of a spec. Stores nothing; counted and budgeted exactly like ``POST …/contracts/check``.
* ``POST /v1/internal/mcp/contracts/check-trace`` — the same for an Arazzo workflow trace.
* ``POST /v1/internal/mcp/contracts/check-schema`` — a payload against a schema: the validate route
  (``POST …/schemas/{ref}/validate``), always with its Contracts report (SCT-9.11, #7486).
* ``POST /v1/internal/mcp/contracts/list`` — one page of saved contracts.
* ``POST /v1/internal/mcp/contracts/get`` — one contract and a payload-free summary of its cases.
* ``POST /v1/internal/mcp/contracts/run-get`` — one run and its report.
* ``POST /v1/internal/mcp/contracts/run-start`` — start a run of a saved contract. A run is stored, so
  this is a write: it is refused unless the workspace's Contracts settings let agents start runs
  (``contract_settings.agent_run_start``, off by default).

The routes reuse the REST handlers, so the answer, the validation and the refusal codes are the ones the
UI, the CLI and CI see.

**What agents may do.** The checks of exchanges and traces need the key owner's ``versions:view`` (a check reads the
version), the schema check ``types:view``, as the validate route does;
the reads need ``contracts:view``; starting a run needs ``contracts:create`` *and* the workspace switch.
A switched-off tool is refused with ``403 mcp-contract-agent-action-off`` and one ``contracts.agent.refused``
``access_audit`` row (:mod:`app.contracts_audit`); a run that starts is audited as ``contracts.run.create``
like any other, by the key's owner, and its message says an agent started it.

**Bounded output.** A report holds one entry per exchange (up to 5,000). The verdict and summary always
read every entry; at most ``maxEntries`` entries (default :data:`DEFAULT_MAX_ENTRIES`, at most
:data:`MAX_ENTRIES`) are returned, failures first, with ``entriesTotal`` / ``entriesTruncated`` saying what
was left out. A schema check's report lists at most ``maxFindings`` findings, errors first, with
``findingsTotal`` / ``findingsTruncated``. A check report's coverage lists only the operations no exchange reached.

**RBAC as the key's owner.** An MCP API key is minted by a person (``mcp_api_keys.created_by``); every
route applies that person's role in the key's tenant. A key whose owner is gone is refused with
``mcp-contract-key-has-no-owner``.

All routes are **internal**: they trust the ``tenantId`` and ``keyId`` the MCP server sends, so they
require the shared ``X-Internal-Service-Token`` (``INTERNAL_SERVICE_TOKEN``) and are fail-closed without
it. The key is re-read here (same tenant, not revoked, not expired) before its owner's role is applied.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal, Mapping, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from . import (
    contract_check_routes,
    contract_routes,
    contract_run_routes,
    contract_trace_routes,
    schema_validation_routes,
)
from .auth_provider_resolved_routes import require_internal_service
from .contract_check_findings import DEFAULT_PROFILE
from .contract_run_routes import ContractRunBody
from .contracts_audit import record_contract_audit
from .database import db
from .revision_deprecation import is_uuid_string
from .schema_instance_service import SchemaInstanceValidationRequest

__all__ = ["router"]

router = APIRouter(
    prefix="/v1/internal/mcp/contracts",
    tags=["internal-mcp-contracts"],
    dependencies=[Depends(require_internal_service)],
)

#: Report entries returned by default, and at most, per answer (the verdict always reads every entry).
DEFAULT_MAX_ENTRIES = 25
MAX_ENTRIES = 100
#: Contracts per ``list`` page by default, and at most.
DEFAULT_LIST_LIMIT = 25
MAX_LIST_LIMIT = 100

CODE_KEY_UNKNOWN = "mcp-contract-key-unknown"
CODE_KEY_NO_OWNER = "mcp-contract-key-has-no-owner"
#: The workspace's Contracts settings do not let agents start runs.
CODE_AGENT_ACTION_OFF = "mcp-contract-agent-action-off"

#: The verdicts, worst first, for ordering a bounded report.
_VERDICT_ORDER = {"failed": 0, "unchecked": 1, "passed": 2}

#: Severities, worst first, for ordering a bounded schema check.
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

#: What the run's message says, so a reader of the run history sees an agent started it.
_RUN_MESSAGE = "Started by an agent through MCP ({key})"


# ---------------------------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------------------------


class _McpContractRequest(BaseModel):
    """What every Contracts route receives: the authenticated key and its tenant."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    tenant_id: str = Field(alias="tenantId", description="The MCP key's tenant (trusted: internal route).")
    key_id: str = Field(alias="keyId", description="The MCP key; its owner's role is applied.")


class McpContractCheckRequest(_McpContractRequest):
    """``contract_check``: the check request, as ``POST …/contracts/check`` reads it."""

    check: Dict[str, Any] = Field(
        description="The body of `POST …/contracts/check` (`spec`, `exchanges` or `input`, `profile`, …)."
    )
    max_entries: int = Field(
        default=DEFAULT_MAX_ENTRIES, alias="maxEntries", ge=1, le=MAX_ENTRIES, description="Entries returned."
    )


class McpContractTraceRequest(_McpContractRequest):
    """``contract_trace_check``: the request of ``POST …/contracts/check-trace``."""

    check: Dict[str, Any] = Field(description="The body of `POST …/contracts/check-trace`.")
    max_entries: int = Field(
        default=DEFAULT_MAX_ENTRIES, alias="maxEntries", ge=1, le=MAX_ENTRIES, description="Steps returned."
    )


class McpContractSchemaRequest(_McpContractRequest):
    """``contract_schema_check``: a payload and the schema it is checked against."""

    schema_ref: str = Field(
        alias="schemaRef",
        min_length=1,
        max_length=1000,
        description=(
            "The validate route's reference: `project/{slug}/{version}/{type}`, `registry/{namespace}/{name}`, …."
        ),
    )
    check: SchemaInstanceValidationRequest = Field(
        description=(
            "The body of `POST …/schemas/{ref}/validate`. Without `profile`, `mode` and `ignore` it is `balanced`."
        )
    )
    max_findings: int = Field(
        default=DEFAULT_MAX_ENTRIES, alias="maxFindings", ge=1, le=MAX_ENTRIES, description="Findings returned."
    )


class McpContractListRequest(_McpContractRequest):
    """``contract_list``: optional filters and a page."""

    q: Optional[str] = Field(default=None, max_length=200, description="A substring of handle, name or description.")
    project: Optional[str] = Field(default=None, max_length=200, description="Only contracts of this project.")
    label: Optional[str] = Field(default=None, max_length=100, description="Only contracts carrying this label.")
    verdict: Optional[Literal["passed", "failed", "unchecked", "never-run"]] = Field(
        default=None, description="Only contracts whose latest run has this verdict."
    )
    limit: int = Field(default=DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT, description="Contracts per page.")
    cursor: Optional[str] = Field(default=None, max_length=1000, description="`next_cursor` of the previous page.")


class McpContractGetRequest(_McpContractRequest):
    """``contract_get``: one contract by handle."""

    contract: str = Field(min_length=1, max_length=200, description="The contract's handle.")


class McpContractRunGetRequest(_McpContractRequest):
    """``contract_run_get``: one run of a contract."""

    contract: str = Field(min_length=1, max_length=200, description="The contract's handle.")
    run: int = Field(ge=1, description="The run's number.")
    max_entries: int = Field(
        default=DEFAULT_MAX_ENTRIES, alias="maxEntries", ge=1, le=MAX_ENTRIES, description="Cases returned."
    )


class McpContractRunStartRequest(_McpContractRequest):
    """``contract_run_start``: start a run of a saved contract."""

    contract: str = Field(min_length=1, max_length=200, description="The contract's handle.")
    version: Optional[str] = Field(default=None, min_length=1, max_length=255, description="Check this version.")
    profile: Optional[Literal["strict", "balanced", "lenient"]] = Field(
        default=None, description="Override the contract's profile for this run."
    )
    cases: Optional[List[str]] = Field(default=None, max_length=500, description="Only these cases (ids or names).")


# ---------------------------------------------------------------------------------------------
# The key and its owner
# ---------------------------------------------------------------------------------------------


def _refuse(status: int, code: str, message: str) -> HTTPException:
    """An ``HTTPException`` with Apiome's ``{"code", "message"}`` detail."""
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def key_auth_data(tenant_id: str, key_id: str) -> Dict[str, Any]:
    """The auth context of an MCP key: its tenant, acting as the person who minted it.

    Args:
        tenant_id: The tenant the MCP server authenticated the key for.
        key_id: The key's id.

    Returns:
        ``{"tenant_id", "user_id", "auth_method": "api_key", "user_name"}`` — what
        :func:`app.permissions.enforce_permission` and the contract handlers read.

    Raises:
        HTTPException: 403 ``mcp-contract-key-unknown`` for a key that is not the tenant's, revoked or
            expired; 403 ``mcp-contract-key-has-no-owner`` when the person who minted it is gone.
    """
    if not is_uuid_string(tenant_id) or not is_uuid_string(key_id):
        raise _refuse(403, CODE_KEY_UNKNOWN, "The MCP API key is not one of this workspace's keys.")
    rows = db.execute_query(
        """
        SELECT created_by::text AS created_by, label
        FROM apiome.mcp_api_keys
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND revoked_at IS NULL
          AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
        """,
        (key_id, tenant_id),
    )
    if not rows:
        raise _refuse(403, CODE_KEY_UNKNOWN, "The MCP API key is not one of this workspace's live keys.")
    row = dict(rows[0])
    if not row.get("created_by"):
        raise _refuse(
            403,
            CODE_KEY_NO_OWNER,
            "This MCP API key has no owner (the person who created it was removed), so no role applies to it. "
            "Create a new MCP API key to use the contract tools.",
        )
    return {
        "tenant_id": tenant_id,
        "user_id": row["created_by"],
        "auth_method": "api_key",
        "user_name": f"MCP key {row.get('label') or key_id}",
    }


def agents_may_start_runs(tenant_id: str) -> bool:
    """Whether the workspace's Contracts settings let agents start runs (off with no settings row).

    Args:
        tenant_id: The workspace.

    Returns:
        ``True`` only when ``contract_settings.agent_run_start`` is set.
    """
    rows = db.execute_query(
        "SELECT agent_run_start FROM apiome.contract_settings WHERE tenant_id = %s::uuid", (tenant_id,)
    )
    return bool(rows and dict(rows[0]).get("agent_run_start"))


def require_agent_run_start(auth_data: Mapping[str, Any]) -> None:
    """Refuse ``contract_run_start`` when the workspace has agents switched off (and audit the refusal).

    Args:
        auth_data: The key's auth context.

    Raises:
        HTTPException: 403 ``mcp-contract-agent-action-off``; one ``contracts.agent.refused`` row is written.
    """
    if agents_may_start_runs(str(auth_data.get("tenant_id") or "")):
        return
    record_contract_audit(
        db,
        auth_data,
        "contracts.agent.refused",
        detail={"route": "contract_run_start", "reason": CODE_AGENT_ACTION_OFF},
    )
    raise _refuse(
        403,
        CODE_AGENT_ACTION_OFF,
        "This workspace does not let agents start contract runs: the agents switch is off "
        "(Contracts → Settings). A Contracts admin can turn it on. Checking a payload and reading "
        "contracts and runs are not affected.",
    )


# ---------------------------------------------------------------------------------------------
# Bounding reports
# ---------------------------------------------------------------------------------------------


def _worst_first(entries: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """The first ``limit`` entries, failed then unchecked then passed (input order within a verdict)."""
    ranked = sorted(entries, key=lambda entry: _VERDICT_ORDER.get(str(entry.get("verdict")), 3))
    return ranked[:limit]


def bound_report(report: Dict[str, Any], key: str, limit: int) -> Dict[str, Any]:
    """Cap a report's per-entry list; the verdict and summary keep reading every entry.

    Args:
        report: A check or trace report (``exchanges`` or ``steps`` hold its entries).
        key: ``exchanges`` for a check, ``steps`` for a trace.
        limit: The most entries to return.

    Returns:
        A copy with ``key`` cut to ``limit`` entries (worst first), ``entriesTotal`` and
        ``entriesTruncated``, and — for a check — a ``coverage`` that lists only unreached operations.
    """
    bounded = dict(report)
    entries = list(report.get(key) or [])
    bounded[key] = _worst_first(entries, limit)
    bounded["entriesTotal"] = len(entries)
    bounded["entriesTruncated"] = len(entries) > limit
    coverage = report.get("coverage")
    if isinstance(coverage, Mapping):
        unreached = [op for op in coverage.get("operations") or [] if not op.get("exchanges")]
        bounded["coverage"] = {
            "total": coverage.get("total"),
            "touched": coverage.get("touched"),
            "ratio": coverage.get("ratio"),
            "unreachedOperations": unreached[:limit],
            "unreachedTruncated": len(unreached) > limit,
        }
    return bounded


def bound_schema_answer(answer: Mapping[str, Any], limit: int) -> Dict[str, Any]:
    """The validate route's answer as an agent reads it: the Contracts report, cut to ``limit``.

    The plain JSON Schema findings say the same thing a second time, so only ``valid`` is kept of them.

    Args:
        answer: The route's JSON answer, with its ``report``.
        limit: The most findings, and the most unchecked parts, to return.

    Returns:
        A copy without ``findings``, ``total_findings`` and ``truncated``. ``report.findings`` holds the
        errors first, then what an ignore rule accepted last; ``findingsTotal`` / ``findingsTruncated`` and
        ``uncheckedTotal`` / ``uncheckedTruncated`` say what was left out. ``counts`` is not cut.
    """
    out = {key: value for key, value in answer.items() if key not in ("findings", "total_findings", "truncated")}
    report = dict(answer.get("report") or {})
    findings, unchecked = list(report.get("findings") or []), list(report.get("unchecked") or [])
    findings.sort(
        key=lambda item: (item.get("ignored") is not None, _SEVERITY_ORDER.get(str(item.get("severity")), 3))
    )
    report.update(
        findings=findings[:limit],
        findingsTotal=len(findings),
        findingsTruncated=len(findings) > limit,
        unchecked=unchecked[:limit],
        uncheckedTotal=len(unchecked),
        uncheckedTruncated=len(unchecked) > limit,
    )
    out["report"] = report
    return out


def _json_body(response: Response) -> Dict[str, Any]:
    """The JSON object a REST handler's ``Response`` carries."""
    body = response.body
    return json.loads(body.decode() if isinstance(body, (bytes, bytearray)) else str(body))


# ---------------------------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------------------------


@router.post("/check", summary="contract_check: check exchanges against a version")
def check(body: McpContractCheckRequest) -> Dict[str, Any]:
    """Check exchanges against a version of a spec; nothing is stored.

    Args:
        body: The key and the check request.

    Returns:
        The check report, its entries bounded.

    Raises:
        HTTPException: 403 for the key; otherwise the refusals of ``POST …/contracts/check``.
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    payload = json.dumps(body.check, ensure_ascii=False).encode()
    report = _json_body(contract_check_routes._run(payload, auth_data, "json"))
    return bound_report(report, "exchanges", body.max_entries)


@router.post("/check-trace", summary="contract_trace_check: check a workflow trace")
def check_trace(body: McpContractTraceRequest) -> Dict[str, Any]:
    """Check an Arazzo workflow trace step by step; nothing is stored.

    Args:
        body: The key and the trace-check request.

    Returns:
        The trace report, its steps bounded.

    Raises:
        HTTPException: 403 for the key; otherwise the refusals of ``POST …/contracts/check-trace``.
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    payload = json.dumps(body.check, ensure_ascii=False).encode()
    report = _json_body(contract_trace_routes._run(payload, auth_data, "json"))
    return bound_report(report, "steps", body.max_entries)


@router.post("/check-schema", summary="contract_schema_check: check a payload against a schema")
async def check_schema(body: McpContractSchemaRequest) -> Dict[str, Any]:
    """Check one payload against a schema; nothing is stored.

    Args:
        body: The key, the schema's reference and the validate request.

    Returns:
        The validate route's answer with its Contracts ``report``, bounded (:func:`bound_schema_answer`).

    Raises:
        HTTPException: 403 for the key; otherwise the refusals of ``POST …/schemas/{ref}/validate``.
    """
    auth_data = await run_in_threadpool(key_auth_data, body.tenant_id, body.key_id)
    request = body.check
    if not request.wants_report:
        request = request.model_copy(update={"profile": DEFAULT_PROFILE})
    answer = await schema_validation_routes.validate_instance_against_schema(
        "", body.schema_ref, request, auth_data, None
    )
    return bound_schema_answer(_json_body(answer), body.max_findings)


@router.post("/list", summary="contract_list: list saved contracts")
def list_contracts(body: McpContractListRequest) -> Dict[str, Any]:
    """One page of saved contracts, by handle.

    Args:
        body: The key, filters and page.

    Returns:
        ``{items, next_cursor}``.
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    return contract_routes.list_saved_contracts(
        "",
        q=body.q,
        project=body.project,
        owner=None,
        label=body.label,
        verdict=body.verdict,
        state="live",
        limit=body.limit,
        cursor=body.cursor,
        auth_data=auth_data,
    )


@router.post("/get", summary="contract_get: read one contract")
def get_contract(body: McpContractGetRequest) -> Dict[str, Any]:
    """One contract and a payload-free summary of its cases.

    A case holds a recorded request and response, so the summary names each case and says what it expects —
    never the payload.

    Args:
        body: The key and the contract's handle.

    Returns:
        The contract, plus ``cases`` (``id``, ``position``, ``kind``, ``name``, ``expect``, ``operation``,
        ``tags``, ``enabled``).
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    detail = dict(contract_routes.read_saved_contract("", Response(), body.contract, auth_data))
    cases = contract_routes.list_contract_cases("", Response(), body.contract, auth_data)
    detail["cases"] = [
        {key: case.get(key) for key in ("id", "position", "kind", "name", "expect", "operation", "tags", "enabled")}
        for case in cases["items"]
    ]
    return detail


@router.post("/run-get", summary="contract_run_get: read one run")
def get_run(body: McpContractRunGetRequest) -> Dict[str, Any]:
    """One run and its report, as stored (never re-checked).

    Args:
        body: The key, the contract's handle and the run number.

    Returns:
        ``{run, report}``; ``report`` is ``null`` while the run is still checking, and its case list is bounded.
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    answer = contract_run_routes.read_contract_run("", body.contract, body.run, None, auth_data)
    data = _json_body(answer)
    report = data.get("report")
    if isinstance(report, dict):
        data["report"] = bound_report(report, "exchanges", body.max_entries)
    return data


@router.post("/run-start", status_code=201, summary="contract_run_start: start a run of a saved contract")
def start_run(body: McpContractRunStartRequest) -> Dict[str, Any]:
    """Start a run of a saved contract — only when the workspace lets agents.

    Args:
        body: The key, the contract's handle and the run's overrides.

    Returns:
        The run (``state: running`` for a large contract: read it again with ``contract_run_get``).

    Raises:
        HTTPException: 403 ``mcp-contract-agent-action-off`` (audited); otherwise the refusals of
            ``POST …/runs``.
    """
    auth_data = key_auth_data(body.tenant_id, body.key_id)
    require_agent_run_start(auth_data)
    run_body = ContractRunBody(
        version=body.version,
        profile=body.profile,
        cases=body.cases,
        trigger="manual",
        message=_RUN_MESSAGE.format(key=auth_data["user_name"])[:500],
    )
    run = contract_run_routes.start_contract_run("", Response(), body.contract, run_body, auth_data)
    return json.loads(json.dumps(run, default=str))
