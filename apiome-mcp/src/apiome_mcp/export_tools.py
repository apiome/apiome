"""MCP ``export.targets`` and ``version.export`` tools — MFX-40.1 (#4339).

Two **generic** export tools: any emitter registered in apiome-rest is exportable over MCP with no
per-format tool code (the per-format tools of #2866/#2867 are not needed).

* ``export.targets`` — for an artifact version, every registered export target with its per-source
  fidelity tier, options schema, defaults and format ``maturity`` (``stable`` or ``beta``; the answer of
  ``GET /v1/export/{tenant}/targets``).
* ``version.export`` — runs an export job for a target key and options, and returns the emitted files
  (inline when small, otherwise a REST download reference) together with the structured fidelity report:
  the tier, the per-construct ``LossinessReport`` and the advisory, plus the transcoding guard. A job still
  running after ``APIOME_MCP_EXPORT_WAIT_SECONDS`` answers ``state: running`` with its ``jobId``; calling
  ``version.export`` again with that ``job_id`` collects it.

  A conversion that loses fidelity needs ``allow_lossy=true`` (MFX-40.2, #4340; the CLI ``--force``):
  without it the tool answers ``state: blocked`` with the report and the advisory and emits nothing.
  ``advisory`` is the canonical MFX-2.4 advisory string — the words the UI, browse and the CLI show.
  The result also carries ``maturity`` (``stable`` or ``beta``) and ``warnings`` (FMT-3, #8019): a beta
  format adds one entry saying its round-trip fidelity is not tested in CI.

Both require an MCP API key. They export within the key's own tenant, and only an artifact the key's
scope allows. **Who may export, and which revisions** (RCM-8, #7639): every request sends the key's
``keyId``, so apiome-rest applies the role of the person who minted the key (``versions:view``), exactly as
for the pact and contract tools. Only **published, enabled** revisions are exported — ``version`` omitted
means the latest *published* revision; a draft, unpublished or disabled revision answers "Unknown or
non-public spec." like the ``spec.*`` tools. An export of a private revision is written to
``mcp_access_audit``. A collected ``job_id`` is checked against the key's scope in every state: REST names
the job's artifact whatever its state, and an answer without one is refused.

The emitter registry and the export job engine live in apiome-rest; these tools call its
internal ``/v1/internal/mcp/export`` routes with the shared internal service token
(``APIOME_MCP_REST_INTERNAL_URL``, ``APIOME_MCP_REST_INTERNAL_SERVICE_TOKEN``).
"""

from __future__ import annotations

from typing import Any

import httpx
from fastmcp.exceptions import ToolError

from apiome_mcp.mcp_auth import McpAuthContext
from apiome_mcp.rest_internal import post_internal
from apiome_mcp.settings import Settings, get_settings

__all__ = ["build_export_targets_response", "build_version_export_response"]

#: Seconds added to the export wait for the HTTP round trip itself.
_HTTP_MARGIN_SECONDS = 30.0


def _require_in_scope(auth_ctx: McpAuthContext, artifact: str) -> None:
    """Refuse an artifact outside the key's scope (the export runs in the key's tenant)."""
    if not artifact or not artifact.strip():
        raise ToolError("artifact is required (the artifact / project id to export).")
    if not auth_ctx.scope.allows(str(auth_ctx.tenant_id), artifact.strip()):
        raise ToolError("This MCP API key's scope does not include that artifact.")


def _base(auth_ctx: McpAuthContext) -> dict[str, Any]:
    """What every export request carries: the key's tenant and id (REST applies the key owner's role)."""
    return {"tenantId": str(auth_ctx.tenant_id), "keyId": str(auth_ctx.key_id)}


async def _post(
    path: str,
    body: dict[str, Any],
    *,
    settings: Settings,
    wait_seconds: float,
    transport: httpx.AsyncBaseTransport | None,
) -> dict[str, Any]:
    """POST one internal export route and return its JSON, or raise a ``ToolError`` naming the problem."""
    return await post_internal(
        path,
        body,
        settings=settings,
        what="export",
        timeout_seconds=wait_seconds + _HTTP_MARGIN_SECONDS,
        transport=transport,
    )


async def build_export_targets_response(
    *,
    auth_ctx: McpAuthContext,
    artifact: str,
    version: str | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Every registered export target for an artifact version, with its fidelity tier.

    Args:
        auth_ctx: The authenticated MCP key.
        artifact: The artifact (project / library item) id.
        version: A published revision id or version label; the latest published revision when omitted.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        ``{artifact, version, version_record_id, version_label, targets: [{descriptor, fidelity,
        options_schema, default_options, …}]}``.

    Raises:
        ToolError: For an artifact outside the key's scope, export not configured, or a REST refusal (the
            key's owner lacks ``versions:view``; an unknown, draft, unpublished or disabled revision).
    """
    _require_in_scope(auth_ctx, artifact)
    resolved = settings or get_settings()
    return await _post(
        "/v1/internal/mcp/export/targets",
        {**_base(auth_ctx), "artifact": artifact.strip(), "version": version},
        settings=resolved,
        wait_seconds=0,
        transport=transport,
    )


async def build_version_export_response(
    *,
    auth_ctx: McpAuthContext,
    artifact: str | None = None,
    target: str | None = None,
    version: str | None = None,
    options: dict[str, Any] | None = None,
    confirm: bool = False,
    allow_lossy: bool = False,
    job_id: str | None = None,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Export an artifact version to a target (or collect a running export), with its fidelity report.

    Args:
        auth_ctx: The authenticated MCP key.
        artifact: The artifact id (required to start an export).
        target: Any registered target key from ``export.targets`` (required to start an export).
        version: A published revision id or label; the latest published revision when omitted.
        options: The target's emit options (validated against its schema).
        confirm: Proceed with a severe conversion the transcoding guard would otherwise refuse.
        allow_lossy: Emit even when the conversion loses fidelity; otherwise a lossy conversion answers
            ``state: blocked`` with the report and the advisory, and nothing is emitted.
        job_id: Collect an export a previous call left ``running``, instead of starting one.
        settings: Overrides the process settings (tests).
        transport: An ``httpx`` transport (tests).

    Returns:
        ``{jobId, state (blocked / queued / running / completed / failed / canceled), advisory, maturity,
        warnings,
        fidelity: {summary, report, advisory, …}, guard, files: [{path, mediaType,
        sizeBytes, content?}], contentInline, downloadPath, error}``.

    Raises:
        ToolError: For a missing argument, an artifact outside the key's scope (a collected job's too, in
            every state), export not configured, or a REST refusal (the key's owner lacks ``versions:view``;
            an unknown, draft, unpublished or disabled revision; a job MCP cannot collect; unknown target,
            invalid options, …).
    """
    resolved = settings or get_settings()
    if job_id:
        body: dict[str, Any] = {**_base(auth_ctx), "jobId": job_id}
    else:
        _require_in_scope(auth_ctx, artifact or "")
        if not target or not target.strip():
            raise ToolError("target is required: any target key export.targets lists (e.g. openapi-3.1).")
        body = {
            **_base(auth_ctx),
            "artifact": (artifact or "").strip(),
            "version": version,
            "target": target.strip(),
            "options": options,
            "confirm": bool(confirm),
            "allowLossy": bool(allow_lossy),
        }
    body["waitSeconds"] = resolved.export_wait_seconds
    result = await _post(
        "/v1/internal/mcp/export/run",
        body,
        settings=resolved,
        wait_seconds=float(resolved.export_wait_seconds),
        transport=transport,
    )
    # A collected job names its artifact only now: a project-limited key may not read another project's job,
    # in any state (its `error` too). REST names the artifact in every state; an answer without one is refused.
    if job_id:
        exported = result.get("artifact")
        if not exported or not auth_ctx.scope.allows(str(auth_ctx.tenant_id), str(exported)):
            raise ToolError("This MCP API key's scope does not include that export's artifact.")
    return result
