"""FastMCP application instance (stdio and streamable HTTP via ``apiome-mcp serve``)."""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from fastmcp import Context, FastMCP
from fastmcp.dependencies import Depends
from fastmcp.server.lifespan import lifespan
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse
from structlog.contextvars import bound_contextvars

from apiome_mcp.agent_usage_sweep import start_agent_usage_sweep, stop_agent_usage_sweep
from apiome_mcp.audit_writer import running_audit_writer
from apiome_mcp.capability_middleware import CapabilityCallGateMiddleware
from apiome_mcp.catalog_key_gate import McpKeyRequiredMiddleware
from apiome_mcp.contract_tools import (
    build_contract_check_response,
    build_contract_get_response,
    build_contract_list_response,
    build_contract_run_get_response,
    build_contract_schema_check_response,
    build_contract_trace_check_response,
)
from apiome_mcp.database_pool import MCP_DB_POOL_KEY, create_async_pool, get_db_pool, ping_pool
from apiome_mcp.database_role import MCP_ROLE, warn_if_owner_role
from apiome_mcp.export_tools import build_export_targets_response, build_version_export_response
from apiome_mcp.logging_config import configure_logging
from apiome_mcp.mcp_auth import McpAuthContext, require_mcp_auth
from apiome_mcp.mcp_metrics import QuestionMiddleware, questions
from apiome_mcp.pact_tools import (
    build_pact_can_i_deploy_response,
    build_pact_list_response,
    build_pact_matrix_response,
)
from apiome_mcp.ping_tool import build_ping_response
from apiome_mcp.project_list_tool import build_project_list_response
from apiome_mcp.question_days import record_question, start_question_days, stop_question_days
from apiome_mcp.registry_middleware import RegistryFailClosedMiddleware
from apiome_mcp.settings import get_settings
from apiome_mcp.spec_describe_component_tool import build_spec_describe_component_response
from apiome_mcp.spec_describe_operation_tool import build_spec_describe_operation_response
from apiome_mcp.spec_describe_tool import build_spec_describe_response
from apiome_mcp.spec_export_yaml_tool import build_spec_export_yaml_response
from apiome_mcp.spec_get_openapi_tool import build_spec_get_openapi_response
from apiome_mcp.spec_list_components_tool import build_spec_list_components_response
from apiome_mcp.spec_list_operations_tool import build_spec_list_operations_response
from apiome_mcp.spec_list_tags_tool import build_spec_list_tags_response
from apiome_mcp.spec_list_tool import build_spec_list_response
from apiome_mcp.spec_search_tool import build_spec_search_response
from apiome_mcp.spec_semantic_search_tool import (
    EMBEDDING_HTTP_CLIENT_KEY,
    build_spec_semantic_search_response,
    embedding_http_client,
)

_log = structlog.get_logger(__name__)


@lifespan
async def database_lifespan(server: Any) -> Any:
    """Open the shared async pool at MCP startup; close it on shutdown (including cancellation).

    Also runs the AGX-3.3 agent usage sweep (rollups + retention) in the background while the pool
    is open, unless ``agent_usage_sweep_interval_seconds`` is 0, the batched audit writer
    (DBP-1.21; flushed before the pool closes) and the shared embeddings HTTP client.
    """
    settings = get_settings()
    configure_logging(settings)
    with bound_contextvars(request_id=str(uuid.uuid4()), tool_name="lifespan.database"):
        pool = create_async_pool(settings, open=False)
        try:
            _log.info("database_pool_opening")
            await pool.open()
            try:
                await ping_pool(pool)
                _log.info("database_pool_ready")
            except Exception as exc:
                _log.warning("database_pool_probe_failed_at_startup", error=str(exc))
            await warn_if_owner_role(pool, MCP_ROLE)
            sweep = start_agent_usage_sweep(pool, settings)
            # OPS-1.24 (#8199): the questions each workspace asked today, written every few seconds.
            asked = start_question_days(pool)
            try:
                # DBP-1.21: one batched writer for audit rows, one HTTP client for embeddings.
                async with running_audit_writer(pool, settings):
                    async with embedding_http_client(settings) as client:
                        yield {MCP_DB_POOL_KEY: pool, EMBEDDING_HTTP_CLIENT_KEY: client}
            finally:
                await stop_question_days(asked, pool)
                await stop_agent_usage_sweep(sweep)
        finally:
            _log.info("database_pool_closing")
            await pool.close()


# RCM-9 (#7640): an unexpected exception answers "Error calling tool 'x'" without its text. A message
# meant for the client is a ToolError (see apiome_mcp.tool_errors).
mcp = FastMCP("Apiome", lifespan=database_lifespan, mask_error_details=True)
# The first middleware added runs outermost.
# Inbound: capability gate (verifies the key) → registry fail-closed → key gate → count of answers (OPS-1.12,
# #8185) → tool.
# The key gate refuses every request but ping (and a stdio initialize) without a valid MCP API key.
# MTG-2.1 (#4770): never strip tools from tools/list by enable-set (contrast AGX-3.1).
# MTG-5.5 (#4789): do not merge AGX list-filtering into catalog middleware — AGX_COORDINATION.md.
# MTG-2.2 (#4771): call-time enable-set gate after auth resolve.
mcp.add_middleware(CapabilityCallGateMiddleware())
mcp.add_middleware(RegistryFailClosedMiddleware())
mcp.add_middleware(McpKeyRequiredMiddleware())
# The count is innermost: a call a gate refuses never reaches it, and the key the capability gate verified is
# still this request's when an answer is counted for its workspace (OPS-1.24, #8199).
mcp.add_middleware(QuestionMiddleware(questions, record_question))

# MCP is read-only (docs/decisions/0002-mcp-is-read-only.md, #8127): every tool says so in its annotations,
# and tests/test_tools_are_read_only.py fails for one that does not. Writing goes through REST or the CLI.
_READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)


@mcp.custom_route("/health", methods=["GET"])
async def _http_health(_request: Request) -> JSONResponse:
    """Liveness probe for load balancers and Docker HEALTHCHECK (HTTP 200; does not query Postgres)."""
    return JSONResponse({"status": "ok"})


@mcp.tool(annotations=_READ_ONLY)
async def ping(ctx: Context) -> dict[str, Any]:
    """Smoke-test: service name, package version, Postgres reachability, UTC timestamp. Requires an MCP API key."""
    pool = get_db_pool(ctx)
    return await build_ping_response(pool)


@mcp.tool(
    name="spec.list",
    description=(
        "List published OpenAPI specs with cursor pagination. Requires an MCP API key: results merge "
        "in-scope public rows (apiome.mcp_v_public_specs) plus in-scope private revisions for the key's "
        "tenant (#3011). "
        "Optional filters: tenant_id, project_id (UUID strings). "
        "limit defaults to 50, capped at 100. Pass next_cursor from the previous response for the next page."
    ),
    annotations=_READ_ONLY,
)
async def spec_list(
    ctx: Context,
    tenant_id: str | None = None,
    project_id: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_list_response(
        pool,
        tenant_id=tenant_id,
        project_id=project_id,
        limit=limit,
        cursor=cursor,
        auth_ctx=auth,
    )


@mcp.tool(
    name="project.list",
    description=(
        "List distinct projects (tenant + project) that have at least one published spec revision the "
        "caller can see. Requires an MCP API key: merges in-scope public rows (apiome.mcp_v_public_specs) "
        "plus in-scope private published revisions for the key's tenant (same scope rules as spec.list). "
        "Each item: tenant_id, project_id, title, updated_at (UTC Z; latest revision activity in scope). "
        "Optional filters: tenant_id, project_id (UUID strings). limit defaults to 50, capped at 100. "
        "Pass next_cursor from the previous response for the next page."
    ),
    annotations=_READ_ONLY,
)
async def project_list(
    ctx: Context,
    tenant_id: str | None = None,
    project_id: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_project_list_response(
        pool,
        tenant_id=tenant_id,
        project_id=project_id,
        limit=limit,
        cursor=cursor,
        auth_ctx=auth,
    )


@mcp.tool(
    name="export.targets",
    description=(
        "List every registered export target for an artifact version (MFX-40.1): each target's descriptor "
        "(key, format, label), its fidelity tier and preserved share for this source, its options schema and "
        "defaults, and its format's maturity (stable, or beta: round-trip fidelity not tested in CI). "
        "Requires an API key whose creator holds versions:view; exports within the key's tenant and scope. Only "
        "published, enabled revisions: a draft answers 'Unknown or non-public spec.'. Pass a target key to "
        "version.export. artifact: the artifact / project id; version: a published revision id or label (latest "
        "published when omitted)."
    ),
    annotations=_READ_ONLY,
)
async def export_targets(
    ctx: Context,
    artifact: str,
    version: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_export_targets_response(auth_ctx=auth, artifact=artifact, version=version)


@mcp.tool(
    name="version.export",
    description=(
        "Export an artifact version to any registered target (MFX-40.1) — the same pipeline as the Export "
        "dialog and `apiome export`. Returns the job's state, the structured fidelity report (fidelity.summary "
        "tier/preserved share, fidelity.report: the per-construct LossinessReport, fidelity.advisory), the "
        "transcoding guard, and the files: inline `content` when small (contentInline), otherwise a REST "
        "downloadPath. `advisory` is the canonical fidelity advisory — the same words the UI and CLI show. A "
        "conversion that loses fidelity (tier other than lossless) emits nothing unless allow_lossy=true: it answers "
        "state=blocked with the report and the advisory, so read them first (MFX-40.2). A severe conversion also "
        "fails unless confirm=true. The result carries `maturity` (stable or beta) and `warnings`: a beta "
        "format adds a warning that its round-trip fidelity is not tested in CI, so check the output. "
        "When the job outlives the wait it answers state=running with jobId: call again "
        "with job_id to collect it. Requires an API key whose creator holds versions:view. Only published, enabled "
        "revisions are exported (version omitted: the latest published); a draft answers 'Unknown or non-public "
        "spec.'. Changes nothing in the workspace: the files are temporary. The run is logged in the export history, "
        "and a private read in the access audit. Each export uses one of the workspace's export slots while it runs."
    ),
    # Read-only: the job and its files are temporary, and nothing in the workspace changes. What stays is Apiome's
    # own log of the read (export_run_ledger; mcp_access_audit for a private revision, as the spec.* tools write):
    # the caller cannot write to it, and it expires. MCP cannot ask for a delivery (test_mcp_export_routes.py in
    # apiome-rest). Not idempotent: every call without a job_id starts another job.
    annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=False, openWorldHint=False),
)
async def version_export(
    ctx: Context,
    artifact: str | None = None,
    target: str | None = None,
    version: str | None = None,
    options: dict[str, Any] | None = None,
    confirm: bool = False,
    allow_lossy: bool = False,
    job_id: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_version_export_response(
        auth_ctx=auth,
        artifact=artifact,
        target=target,
        version=version,
        options=options,
        confirm=confirm,
        allow_lossy=allow_lossy,
        job_id=job_id,
    )


@mcp.tool(
    name="spec.list_my_specs",
    description=(
        "List OpenAPI spec revisions this MCP API key can read: in-scope public API Library rows "
        "(apiome.mcp_v_public_specs) plus in-scope private published revisions for the key's tenant "
        "(same rules as spec.list). Requires an MCP API key. "
        "Response shape matches spec.list: items, has_more, next_cursor. "
        "Optional tenant_id / project_id (UUID strings). limit defaults to 50, capped at 100 (#3014)."
    ),
    annotations=_READ_ONLY,
)
async def spec_list_my_specs(
    ctx: Context,
    tenant_id: str | None = None,
    project_id: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_list_response(
        pool,
        tenant_id=tenant_id,
        project_id=project_id,
        limit=limit,
        cursor=cursor,
        auth_ctx=auth,
        private_access_audit_tool="spec.list_my_specs",
    )


@mcp.tool(
    name="spec.describe",
    description=(
        "Return metadata for a single published OpenAPI spec revision by id (UUID). "
        "Fields: id, title, version, description, owner (tenant slug), tags, updated_at (UTC Z). "
        "Requires an MCP API key: in-scope public revisions (apiome.mcp_v_public_specs) and in-scope "
        "private published revisions for the key's tenant (#3012). "
        "Raises not-found when the revision is missing, out of scope, or not accessible."
    ),
    annotations=_READ_ONLY,
)
async def spec_describe(
    ctx: Context,
    spec_id: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_describe_response(pool, spec_id=spec_id, auth_ctx=auth)


@mcp.tool(
    name="spec.get_openapi",
    description=(
        "Return the generated OpenAPI 3.1 document (JSON object) for a published spec revision by id (UUID). "
        "Matches the REST schema export shape (paths, components.schemas, servers, securitySchemes). "
        "Requires an MCP API key: in-scope public and private published revisions for the key's tenant (#3016). "
        "Raises not-found when inaccessible. If the serialized document exceeds the configured byte cap "
        "(APIOME_MCP_OPENAPI_MAX_JSON_BYTES), returns an error analogous to HTTP 413."
    ),
    annotations=_READ_ONLY,
)
async def spec_get_openapi(
    ctx: Context,
    spec_id: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_get_openapi_response(pool, spec_id=spec_id, auth_ctx=auth)


@mcp.tool(
    name="spec.export_yaml",
    description=(
        "Return the generated OpenAPI 3.1 document as YAML text for a published spec revision by id (UUID). "
        "Same semantics as spec.get_openapi: requires an MCP API key; in-scope public and private published "
        "revisions are included (#3017). "
        "Response field openapi_yaml round-trips with YAML loaders to the same structure as the JSON tool. "
        "If UTF-8 YAML exceeds APIOME_MCP_OPENAPI_MAX_JSON_BYTES (default 2 MiB), returns an error "
        "analogous to HTTP 413."
    ),
    annotations=_READ_ONLY,
)
async def spec_export_yaml(
    ctx: Context,
    spec_id: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, str]:
    pool = get_db_pool(ctx)
    return await build_spec_export_yaml_response(pool, spec_id=spec_id, auth_ctx=auth)


@mcp.tool(
    name="spec.list_operations",
    description=(
        "Return a compact index of HTTP operations for a published spec revision by id (UUID): "
        "each item has path, method, operation_id, summary, and tags. Sorted by path then method. "
        "Same visibility and auth rules as spec.get_openapi: requires an MCP API key; in-scope public and "
        "private published revisions are included (#3018). "
        "Does not return the full OpenAPI document."
    ),
    annotations=_READ_ONLY,
)
async def spec_list_operations(
    ctx: Context,
    spec_id: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> list[dict[str, Any]]:
    pool = get_db_pool(ctx)
    return await build_spec_list_operations_response(pool, spec_id=spec_id, auth_ctx=auth)


@mcp.tool(
    name="spec.list_components",
    description=(
        "Return OpenAPI component names for a published spec revision by id (UUID), grouped by kind: "
        "schemas, parameters, responses, securitySchemes. Each kind maps to a sorted list of "
        "component keys; kinds with no entries are omitted. Same visibility and auth rules as "
        "spec.get_openapi (#3020)."
    ),
    annotations=_READ_ONLY,
)
async def spec_list_components(
    ctx: Context,
    spec_id: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, list[str]]:
    pool = get_db_pool(ctx)
    return await build_spec_list_components_response(pool, spec_id=spec_id, auth_ctx=auth)


@mcp.tool(
    name="spec.describe_component",
    description=(
        "Return one OpenAPI component definition for a published spec revision by id (UUID): ``kind`` is "
        "schemas, parameters, responses, or securitySchemes (same grouping as spec.list_components); ``name`` "
        "is the component key in that section. Internal ``#/…`` ``$ref`` values are expanded; external refs "
        "are left as-is. Same visibility and auth rules as spec.get_openapi (#3021). Raises not-found for "
        "inaccessible revisions or unknown kind/name."
    ),
    annotations=_READ_ONLY,
)
async def spec_describe_component(
    ctx: Context,
    spec_id: str,
    kind: str,
    name: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> Any:
    pool = get_db_pool(ctx)
    return await build_spec_describe_component_response(
        pool,
        spec_id=spec_id,
        kind=kind,
        name=name,
        auth_ctx=auth,
    )


@mcp.tool(
    name="spec.describe_operation",
    description=(
        "Return OpenAPI fragments for one HTTP operation on a published spec revision: ``parameters`` "
        "(path-item + operation merge, operation wins same name/in), ``requestBody``, ``responses``, "
        "and ``security`` (operation override or document default). Internal ``#/…`` ``$ref`` values "
        "are expanded; external refs are left as-is. Same visibility and auth rules as "
        "spec.get_openapi (#3019). Raises not-found for inaccessible revisions or unknown path/method."
    ),
    annotations=_READ_ONLY,
)
async def spec_describe_operation(
    ctx: Context,
    spec_id: str,
    path: str,
    method: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_describe_operation_response(
        pool,
        spec_id=spec_id,
        path=path,
        method=method,
        auth_ctx=auth,
    )


@mcp.tool(
    name="spec.search",
    description=(
        "Search published public OpenAPI specs with Postgres full-text search (english config) over "
        "project title, revision description, version label, and tag names (maintained in "
        "apiome.versions.mcp_public_doc_tsv). Required q must be non-empty after trimming and is passed "
        "to plainto_tsquery. Results use ts_rank_cd with cursor pagination: limit defaults to 50, "
        "capped at 100; pass next_cursor from the previous response for the next page. "
        "Requires an MCP API key."
    ),
    annotations=_READ_ONLY,
)
async def spec_search(
    ctx: Context,
    q: str,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_search_response(pool, q=q, limit=limit, cursor=cursor, auth_ctx=auth)


@mcp.tool(
    name="spec.search_semantic",
    description=(
        "Semantic search over published **public** specs that have **mcp_public_embedding** populated "
        "(pgvector cosine distance vs OpenAI-compatible query embeddings). Requires "
        "APIOME_MCP_OPENAI_API_KEY. Uses the same pagination shape as spec.search (items, has_more, "
        "next_cursor). Returns the 200 nearest specs at most: has_more is false on the page that reaches "
        "them. Rows without embeddings are omitted until backfilled. Requires an MCP API key."
    ),
    annotations=_READ_ONLY,
)
async def spec_search_semantic(
    ctx: Context,
    q: str,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    settings = get_settings()
    return await build_spec_semantic_search_response(
        pool,
        settings=settings,
        q=q,
        limit=limit,
        cursor=cursor,
        http_client=ctx.lifespan_context.get(EMBEDDING_HTTP_CLIENT_KEY),
        auth_ctx=auth,
    )


@mcp.tool(
    name="spec.list_tags",
    description=(
        "Distinct version-tag names across published public OpenAPI specs with counts of specs "
        "that expose each tag. Sorted by count descending, then tag name ascending. Counts are "
        "refreshed about every 45 seconds. Cursor pagination: limit defaults to 50, capped at 100; "
        "pass next_cursor from the previous response for the next page. Requires an MCP API key."
    ),
    annotations=_READ_ONLY,
)
async def spec_list_tags(
    ctx: Context,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    pool = get_db_pool(ctx)
    return await build_spec_list_tags_response(pool, limit=limit, cursor=cursor, auth_ctx=auth)


# PFX-4.5 (#6942): the workspace's Pact Broker, read with the key owner's pacts:view. Pacts are
# workspace-wide: a project-limited key is refused. Recording a deployment is for REST and the CLI.
@mcp.tool(
    name="pact.list",
    description=(
        "List the latest pact of every consumer -> provider integration in the key's workspace (PFX-4.5): consumer, "
        "provider, consumerVersion, sha, specificationVersion, interactionCount, publishedAt and the pact's "
        "latestVerification (success, verifiedAt, providerVersion, kind) or null. No pact content. Optional "
        "provider / consumer filters (handle, id or name). limit 1-100 (default 50); pass nextCursor as cursor for "
        "the next page. Requires an MCP API key without a project limit, whose owner has pacts:view."
        " Refused (mcp-pact-agent-action-off) when the workspace has switched agent reads off "
        "(Pacts → Settings → Agents)."
    ),
    annotations=_READ_ONLY,
)
async def pact_list(
    provider: str | None = None,
    consumer: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_pact_list_response(
        auth_ctx=auth, provider=provider, consumer=consumer, limit=limit, cursor=cursor
    )


@mcp.tool(
    name="pact.matrix",
    description=(
        "Pact Broker matrix query (PFX-4.5; what pact-broker can-i-deploy asks). selectors: [{pacticipant, version?, "
        "latest?, tag?, branch?, environment?, main_branch?}] - one selector with a destination asks 'can I deploy "
        "this?', two or more ask 'do these work together?'. Destination: to_environment, to_tag (with latest=true), "
        "latest, or main_branch. latestby: cvp | cvpv | cp. ignore: ['Name' or {pacticipant, version?}]. Answers "
        "summary.deployable (true / false / null = a verification result is missing; retryAfterSeconds says when to "
        "ask again), summary.reason, notices [{type, code, text}] and at most max_rows (1-100, default 50) compact "
        "rows with rowsTotal / rowsTruncated; the verdict always reads every row. Unknown selector keys are "
        "refused. Requires pacts:view."
        " Refused (mcp-pact-agent-action-off) when the workspace has switched agent reads off "
        "(Pacts → Settings → Agents)."
    ),
    annotations=_READ_ONLY,
)
async def pact_matrix(
    selectors: list[dict[str, Any]],
    latestby: str | None = None,
    to_environment: str | None = None,
    to_tag: str | None = None,
    latest: bool | None = None,
    main_branch: bool | None = None,
    ignore: list[Any] | None = None,
    limit: int | None = None,
    max_rows: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_pact_matrix_response(
        auth_ctx=auth,
        selectors=selectors,
        latestby=latestby,
        to_environment=to_environment,
        to_tag=to_tag,
        latest=latest,
        main_branch=main_branch,
        ignore=ignore,
        limit=limit,
        max_rows=max_rows,
    )


@mcp.tool(
    name="pact.can_i_deploy",
    description=(
        "Can this pacticipant version be deployed? (PFX-4.5; pact-broker can-i-deploy). pacticipant and version name "
        "what is deployed; give exactly one of to_environment (checked against everything currently deployed to or "
        "released in it) or to_tag (the latest version of each other pacticipant with that tag). ignore leaves "
        "pacticipants out of the verdict. Same answer as pact.matrix: read summary.deployable (true / false / null "
        "while a result is missing - retry after retryAfterSeconds), summary.reason and notices; at most max_rows "
        "rows. Requires pacts:view."
        " Refused (mcp-pact-agent-action-off) when the workspace has switched agent reads off "
        "(Pacts → Settings → Agents)."
    ),
    annotations=_READ_ONLY,
)
async def pact_can_i_deploy(
    pacticipant: str,
    version: str,
    to_environment: str | None = None,
    to_tag: str | None = None,
    ignore: list[Any] | None = None,
    max_rows: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_pact_can_i_deploy_response(
        auth_ctx=auth,
        pacticipant=pacticipant,
        version=version,
        to_environment=to_environment,
        to_tag=to_tag,
        ignore=ignore,
        max_rows=max_rows,
    )


# SCT-5.6 (#7401): the workspace's Contracts. The checks need what a check over REST needs (versions:view;
# types:view for the schema check), the reads contracts:view. Starting a run is for REST and the CLI.
# Contracts are workspace-wide: a project-limited key is refused. The acting identity is the person who
# created the key.
@mcp.tool(
    name="contract_check",
    description=(
        "Prove a request or response fits an Apiome spec before suggesting it: check recorded HTTP exchanges "
        "against one version of a spec and get a verdict (passed / failed / unchecked) with findings. Stores "
        "nothing. spec is 'project/{slug}/{version}' or 'catalog/{item}/{version}' ({version}: a label, a revision "
        "id, 'latest' or 'latest-published'). Give exactly one of exchange (an apiome.contract.exchange/v1 "
        "document, one exchange {request: {method, url|path, headers?, body?}, response?: {status, headers?, "
        "body?}} or a list, at most 5000) and input (raw text: exchange JSON, a HAR capture, HTTP messages or a "
        "curl command; source json|har|http|curl says which). profile strict|balanced|lenient; mode "
        "provider|consumer; ignore [{code?, pointer?, operation?, reason, expires?}]; base_path. Answers verdict, "
        "summary and at most max_entries (1-100, default 25) entries, failures first, with entriesTotal / "
        "entriesTruncated, and coverage (operations no exchange reached). Requires an MCP API key without a "
        "project limit whose owner can view the spec's project; checks are rate-limited per workspace."
    ),
    annotations=_READ_ONLY,
)
async def contract_check(
    spec: str,
    exchange: dict[str, Any] | list[Any] | None = None,
    input: str | None = None,
    source: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: list[Any] | None = None,
    base_path: str | None = None,
    max_entries: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_check_response(
        auth_ctx=auth,
        spec=spec,
        exchange=exchange,
        input=input,
        source=source,
        profile=profile,
        mode=mode,
        ignore=ignore,
        base_path=base_path,
        max_entries=max_entries,
    )


@mcp.tool(
    name="contract_trace_check",
    description=(
        "Check a recorded run of an Arazzo workflow, step by step, against the spec: each step's request and "
        "response, the order, and what flows between steps. Stores nothing. workflow is the version that stores "
        "the Arazzo document ('project/{slug}/{version}' or 'catalog/{item}/{version}'). Give exactly one of "
        "trace (an apiome.contract.trace/v1 document) and input (raw text: trace JSON, or a HAR capture - then "
        "also workflow_id and optionally inputs). spec names the OpenAPI version the steps are checked against "
        "(default: the one the steps resolved to). profile, mode, ignore, base_path as contract_check. Answers "
        "verdict, summary, at most max_entries (1-100, default 25) steps with the failures first, order, "
        "entriesTotal / entriesTruncated. Requires an MCP API key without a project limit whose owner can view "
        "the project."
    ),
    annotations=_READ_ONLY,
)
async def contract_trace_check(
    workflow: str,
    trace: dict[str, Any] | None = None,
    input: str | None = None,
    workflow_id: str | None = None,
    inputs: dict[str, Any] | None = None,
    spec: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: list[Any] | None = None,
    base_path: str | None = None,
    max_entries: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_trace_check_response(
        auth_ctx=auth,
        workflow=workflow,
        trace=trace,
        input=input,
        workflow_id=workflow_id,
        inputs=inputs,
        spec=spec,
        profile=profile,
        mode=mode,
        ignore=ignore,
        base_path=base_path,
        max_entries=max_entries,
    )


@mcp.tool(
    name="contract_schema_check",
    description=(
        "Prove a payload fits a schema before suggesting it: check one JSON (or XML) payload, with no request or "
        "response around it, against one schema and get a verdict (passed / failed / unchecked) with findings. "
        "Stores nothing. schema is 'project/{slug}/{version}/{Schema}', 'catalog/{item}/{version}/{Schema}' or "
        "'registry/{namespace}/{name}' ({version}: a label, a revision id or 'latest'); for a schema without a "
        "name leave the last segment out and give pointer, its JSON Pointer in the version's OpenAPI document. "
        "Give exactly one of payload (the JSON value itself: an object stays an object, not a string) and "
        "payload_text (raw text; media_type json|xml says which). profile strict|balanced|lenient; mode "
        "provider|consumer; ignore [{code?, pointer?, schema?, reason, expires?}]. Answers valid, source and "
        "report: verdict, target, counts and at most max_findings (1-100, default 25) findings, errors first, "
        "with findingsTotal / findingsTruncated. Requires an MCP API key without a project limit whose owner can "
        "view types."
    ),
    annotations=_READ_ONLY,
)
async def contract_schema_check(
    schema: str,
    payload: Any = None,
    payload_text: str | None = None,
    media_type: str | None = None,
    pointer: str | None = None,
    profile: str | None = None,
    mode: str | None = None,
    ignore: list[Any] | None = None,
    max_findings: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_schema_check_response(
        auth_ctx=auth,
        schema=schema,
        payload=payload,
        payload_text=payload_text,
        media_type=media_type,
        pointer=pointer,
        profile=profile,
        mode=mode,
        ignore=ignore,
        max_findings=max_findings,
    )


@mcp.tool(
    name="contract_list",
    description=(
        "List the workspace's saved contracts (named sets of recorded exchanges kept to check a spec): slug "
        "(the handle other contract tools take), name, project, version policy, profile, mode, labels and "
        "latest_verdict (passed / failed / unchecked / never-run). Optional filters: q (a substring of the "
        "handle, name or description), project (id or slug), label, verdict. limit 1-100 (default 25); pass "
        "next_cursor as cursor for the next page. Requires an MCP API key without a project limit whose owner "
        "has contracts:view."
    ),
    annotations=_READ_ONLY,
)
async def contract_list(
    q: str | None = None,
    project: str | None = None,
    label: str | None = None,
    verdict: str | None = None,
    limit: int | None = None,
    cursor: str | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_list_response(
        auth_ctx=auth, q=q, project=project, label=label, verdict=verdict, limit=limit, cursor=cursor
    )


@mcp.tool(
    name="contract_get",
    description=(
        "Read one saved contract by its handle (slug): its project binding, version policy, profile, mode, "
        "ignore rules, labels, latest revision and latest run, plus cases - a summary of each case "
        "(id, position, kind exchange|trace, name, expect, operation, tags, enabled) and never its recorded "
        "payload. Requires an MCP API key without a project limit whose owner has contracts:view."
    ),
    annotations=_READ_ONLY,
)
async def contract_get(
    contract: str,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_get_response(auth_ctx=auth, contract=contract)


@mcp.tool(
    name="contract_run_get",
    description=(
        "Read one run of a saved contract by contract handle and run number: the run (state running|complete|"
        "error, verdict, revision and version checked, counts) and its stored report - never re-checked. "
        "report is null while the run is still running (ask again shortly). At most max_entries (1-100, default "
        "25) case entries, failures first, with entriesTotal / entriesTruncated. A run removed by the "
        "workspace's retention rule is refused saying so. Requires an MCP API key without a project limit whose "
        "owner has contracts:view."
    ),
    annotations=_READ_ONLY,
)
async def contract_run_get(
    contract: str,
    run: int,
    max_entries: int | None = None,
    auth: McpAuthContext = Depends(require_mcp_auth),
) -> dict[str, Any]:
    return await build_contract_run_get_response(auth_ctx=auth, contract=contract, run=run, max_entries=max_entries)
