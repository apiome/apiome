"""Who may export over MCP, and which revisions — RCM-8 (#7639).

The MCP export tools (``export.targets``, ``version.export``) call the internal routes of
:mod:`app.mcp_export_routes`. Those routes apply the same three rules every other MCP tool has:

* **The key's owner's role.** The MCP server sends the key's ``keyId``; the key is re-read here (same
  tenant, not revoked, not expired) and the person who minted it (``mcp_api_keys.created_by``) must hold
  ``versions:view`` in the key's tenant — an export reads a version. A key whose owner is gone is refused.
* **Published only.** MCP serves only published, enabled, non-deleted revisions of an enabled,
  non-deleted project — the rule of every ``spec.*`` tool. ``version`` omitted means the latest
  *published* revision. A draft, unpublished or disabled revision answers ``404`` "Unknown or non-public
  spec.", as the spec tools do: for MCP it does not exist. The Studio export (``load_export_source``) is
  not changed and keeps exporting drafts.
* **Private reads are audited.** An export of a private revision writes one ``apiome.mcp_access_audit``
  row (the key, the tool, the revision), like a ``spec.*`` read of a private revision.

A ``jobId`` is collectable only when the job can be tied to **one** published revision: from its result,
or — while it runs — from the revision id it was queued with. A batch job, or a job started by the UI on
a draft, is unknown to MCP.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException

from .database import db
from .permissions import Action, Resource, enforce_permission
from .revision_deprecation import is_uuid_string

_logger = logging.getLogger(__name__)

__all__ = [
    "CODE_JOB_UNKNOWN",
    "CODE_KEY_NO_OWNER",
    "CODE_KEY_UNKNOWN",
    "CODE_UNKNOWN_SPEC",
    "PublishedRevision",
    "job_revision",
    "key_auth_data",
    "record_private_read",
    "require_export_access",
    "resolve_published_revision",
]

#: A key that is not one of the tenant's live keys.
CODE_KEY_UNKNOWN = "mcp-export-key-unknown"
#: A key whose minting person was removed: no role applies to it.
CODE_KEY_NO_OWNER = "mcp-export-key-has-no-owner"
#: An artifact / revision that is not published, enabled and live — what ``spec.*`` tools answer too.
CODE_UNKNOWN_SPEC = "mcp-export-unknown-spec"
#: A job MCP cannot tie to one published revision of the tenant.
CODE_JOB_UNKNOWN = "mcp-export-job-unknown"

_UNKNOWN_SPEC_MESSAGE = "Unknown or non-public spec."


@dataclass(frozen=True)
class PublishedRevision:
    """A revision MCP may export.

    Attributes:
        artifact_id: The project (artifact) id.
        revision_id: The revision (``versions.id``).
        visibility: The revision's visibility (``public`` / ``private`` / …); a ``private`` read is audited.
    """

    artifact_id: str
    revision_id: str
    visibility: str


def _refuse(status: int, code: str, message: str) -> HTTPException:
    """An ``HTTPException`` with Apiome's ``{"code", "message"}`` detail."""
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _unknown_spec() -> HTTPException:
    """The ``404`` a draft, unpublished, disabled or unknown revision answers."""
    return _refuse(404, CODE_UNKNOWN_SPEC, _UNKNOWN_SPEC_MESSAGE)


def key_auth_data(tenant_id: str, key_id: str) -> Dict[str, Any]:
    """The auth context of an MCP key: its tenant, acting as the person who minted it.

    Args:
        tenant_id: The tenant the MCP server authenticated the key for.
        key_id: The key's id.

    Returns:
        ``{"tenant_id", "user_id", "auth_method": "api_key", "user_name"}`` — what
        :func:`app.permissions.enforce_permission` and the export job's principal read.

    Raises:
        HTTPException: 403 ``mcp-export-key-unknown`` for a key that is not the tenant's, revoked or
            expired; 403 ``mcp-export-key-has-no-owner`` when the person who minted it is gone.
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
            "Create a new MCP API key to use the export tools.",
        )
    return {
        "tenant_id": tenant_id,
        "user_id": row["created_by"],
        "auth_method": "api_key",
        "user_name": f"MCP key {row.get('label') or key_id}",
    }


def require_export_access(tenant_id: str, key_id: str, artifact: Optional[str] = None) -> Dict[str, Any]:
    """Re-read the key and require its owner's ``versions:view`` (blocking).

    Args:
        tenant_id: The key's tenant.
        key_id: The key.
        artifact: The artifact asked for, recorded on a denial.

    Returns:
        The key's auth context (:func:`key_auth_data`).

    Raises:
        HTTPException: 403 for the key, or without ``versions:view`` (one ``access_audit`` denial row).
    """
    auth_data = key_auth_data(tenant_id, key_id)
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW, target=artifact)
    return auth_data


_PUBLISHED_REVISION_SQL = """
    SELECT v.id::text AS id, v.project_id::text AS project_id, v.visibility::text AS visibility
    FROM apiome.versions v
    JOIN apiome.projects p ON p.id = v.project_id
    WHERE v.project_id = %s::uuid AND p.tenant_id = %s::uuid
      AND v.deleted_at IS NULL AND p.deleted_at IS NULL
      AND v.enabled IS TRUE AND p.enabled IS TRUE
      AND v.published IS TRUE
      {match}
    ORDER BY v.published_at DESC NULLS LAST, v.created_at DESC, v.id DESC
    LIMIT 1
"""


def resolve_published_revision(tenant_id: str, artifact: Optional[str], version: Optional[str]) -> PublishedRevision:
    """Resolve ``(artifact, version)`` to a revision MCP may export (blocking).

    Only a published, enabled, non-deleted revision of an enabled, non-deleted project of the tenant
    qualifies. ``version`` is a revision id, a version label (``1.0.0``; the newest published revision with
    that label), or ``None`` for the latest published revision.

    Args:
        tenant_id: The key's tenant.
        artifact: The artifact (project) id.
        version: A revision id, a version label, or ``None``.

    Returns:
        The resolved :class:`PublishedRevision`.

    Raises:
        HTTPException: 404 ``mcp-export-unknown-spec`` "Unknown or non-public spec." when nothing qualifies
            (a draft, an unpublished or disabled revision, an unknown artifact or label).
    """
    project = (artifact or "").strip()
    if not is_uuid_string(project) or not is_uuid_string(tenant_id):
        raise _unknown_spec()
    requested = (version or "").strip()
    params: Tuple[Any, ...] = (project, tenant_id)
    if not requested:
        match = ""
    elif is_uuid_string(requested):
        match = "AND v.id = %s::uuid"
        params += (requested,)
    else:
        match = "AND v.version_id = %s"
        params += (requested,)
    rows = db.execute_query(_PUBLISHED_REVISION_SQL.format(match=match), params)
    if not rows:
        raise _unknown_spec()
    row = dict(rows[0])
    return PublishedRevision(
        artifact_id=str(row["project_id"]), revision_id=str(row["id"]), visibility=str(row.get("visibility") or "")
    )


def _queued_request(tenant_id: str, job_id: str) -> Any:
    """The request an export job was queued with, or ``None`` when it cannot be read for this tenant."""
    from . import job_submit
    from .export_job_engine import _payload_request
    from .export_jobs import EXPORT_RUN

    try:
        job = job_submit.get_job(job_id)
        if job is None or job.kind != EXPORT_RUN.name or str(job.tenant_id or "") != str(tenant_id):
            return None
        return _payload_request(job.payload or {})
    except Exception:  # noqa: BLE001 — an unreadable job is unknown to MCP (fail closed)
        _logger.warning("Could not read the queued request of export job %s", job_id, exc_info=True)
        return None


def job_revision(tenant_id: str, job_id: str, status: Any) -> Tuple[str, str]:
    """The one ``(artifact, revision)`` an export job exports, or a refusal (blocking).

    Read from the job's result when it has one, else from the request it was queued with — but only when
    that request named a revision id: a job queued for "the latest" or by label (the UI) cannot be tied to a
    revision until it finishes. A batch job never can.

    Args:
        tenant_id: The key's tenant.
        job_id: The job.
        status: Its ``ExportJobStatus``.

    Returns:
        ``(artifact_id, revision_id)``.

    Raises:
        HTTPException: 404 ``mcp-export-job-unknown`` when the job cannot be tied to one revision.
    """
    result = getattr(status, "result", None)
    artifact = getattr(result, "artifact", None) if result is not None else None
    revision = getattr(result, "version_record_id", None) if result is not None else None
    if not (artifact and revision):
        request = _queued_request(tenant_id, job_id)
        if request is not None and not request.is_batch and request.targets is None:
            artifact = request.artifact
            revision = request.version if is_uuid_string((request.version or "").strip()) else None
    if not (artifact and revision):
        raise _refuse(404, CODE_JOB_UNKNOWN, "Unknown export job, or one MCP cannot collect.")
    return str(artifact), str(revision).strip()


def record_private_read(key_id: str, tool: str, revision: PublishedRevision) -> None:
    """Write one ``mcp_access_audit`` row when an MCP export reads a private revision (blocking, best-effort).

    Args:
        key_id: The MCP key.
        tool: The MCP tool (``export.targets`` / ``version.export``).
        revision: The exported revision; nothing is written unless it is ``private``.
    """
    if revision.visibility != "private":
        return
    try:
        db._execute_write(
            "INSERT INTO apiome.mcp_access_audit (key_id, tool, spec_id, success) "
            "VALUES (%s::uuid, %s, %s::uuid, TRUE)",
            (key_id, tool, revision.revision_id),
        )
    except Exception:  # noqa: BLE001 — the audit is best-effort, as in apiome-mcp; the read goes on
        _logger.warning("mcp_access_audit insert failed for key %s, revision %s", key_id, revision.revision_id,
                        exc_info=True)
