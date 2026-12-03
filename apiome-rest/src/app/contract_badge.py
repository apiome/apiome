"""Contract badges: one word about a saved contract, for a README — SCT-7.3 (#7414).

A badge says the verdict of the contract's newest whole run against the project's **latest published
version**: ``passed``, ``failed``, ``unchecked`` (some case could not be checked and none failed) or
``unknown`` (no such run). A run of only some cases, or with another strictness or reading than the
contract's own, does not count.

**Who may read it.** A contract bound to a public project — one with a published, public version, the
slice Browse serves — has a public badge, judged against the latest *public* version. Any other
contract's badge needs its **token**: an HMAC of the contract's id, so nothing is stored, the token
opens this one badge and nothing else, and it stops working when the contract is deleted or the
server's JWT secret changes. Without it a private contract, an unknown one and a deleted one are the
same ``None``, so a badge URL never tells that a contract exists.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any, Dict, Optional
from urllib.parse import quote

from .status_badge import (
    FAILING_COLOUR,
    PASSING_COLOUR,
    UNKNOWN_COLOUR,
    badge_label,
    draw_badge,
    shields_document,
)

__all__ = [
    "BADGE_STATUSES",
    "STATUS_UNKNOWN",
    "badge_path",
    "badge_shields",
    "badge_svg",
    "badge_token",
    "is_public_project",
    "read_badge_status",
]

STATUS_UNKNOWN = "unknown"
#: Every word a badge can show: a run's verdicts, and ``unknown``.
BADGE_STATUSES = ("passed", "failed", "unchecked", STATUS_UNKNOWN)

_COLOURS = {"passed": PASSING_COLOUR, "failed": FAILING_COLOUR}
_SHIELDS_COLOURS = {"passed": "brightgreen", "failed": "red"}

#: Whether project ``p`` is served publicly (the rule of ``pact_badge_store``).
_PUBLIC = """EXISTS (
    SELECT 1 FROM apiome.versions pv
    WHERE pv.project_id = p.id AND pv.published IS TRUE AND pv.visibility = 'public' AND pv.deleted_at IS NULL
)"""

_CONTRACT_SQL = f"""
SELECT c.id::text AS id, c.tenant_id::text AS tenant_id, {_PUBLIC} AS public
FROM apiome.contract c
JOIN apiome.tenants t ON t.id = c.tenant_id AND t.deleted_at IS NULL
JOIN apiome.projects p ON p.id = c.project_id AND p.tenant_id = c.tenant_id AND p.deleted_at IS NULL
WHERE t.slug = %s AND p.slug = %s AND c.slug = %s AND c.deleted_at IS NULL
"""

_VERDICT_SQL = """
SELECT r.verdict
FROM apiome.contract c
JOIN LATERAL (
    SELECT v.id FROM apiome.versions v
    WHERE v.project_id = c.project_id AND v.deleted_at IS NULL AND v.published IS TRUE
      AND (%s OR v.visibility = 'public')
    ORDER BY v.published_at DESC NULLS LAST, v.created_at DESC, v.id DESC LIMIT 1
) latest ON TRUE
JOIN apiome.contract_run r
  ON r.contract_id = c.id AND r.tenant_id = c.tenant_id AND r.version_id = latest.id AND r.state = 'complete'
 AND r.live IS NULL
 AND r.profile = c.profile AND r.mode = c.mode
JOIN apiome.contract_revision rev
  ON rev.id = r.revision_id AND rev.tenant_id = r.tenant_id
 AND r.case_count + COALESCE((r.counts->>'disabled')::int, 0) = rev.case_count
WHERE c.id = %s::uuid AND c.tenant_id = %s::uuid
ORDER BY r.number DESC LIMIT 1
"""


def badge_token(tenant_id: str, contract_id: str, *, key: Optional[bytes] = None) -> str:
    """The token that opens one contract's badge.

    Args:
        tenant_id: The contract's tenant.
        contract_id: The contract.
        key: The signing key; defaults to the server's.

    Returns:
        32 URL-safe characters.
    """
    if key is None:
        from .config import settings

        key = settings.effective_contract_badge_key
    digest = hmac.new(key, f"{tenant_id}:{contract_id}".lower().encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest[:24]).decode("ascii")


def badge_path(tenant_slug: str, project_slug: str, contract_slug: str, file: str) -> str:
    """The path of a badge document (``badge.svg`` or ``shields.json``), without a token."""
    parts = [quote(part, safe="") for part in (tenant_slug, project_slug, contract_slug)]
    return f"/v1/browse/tenants/{parts[0]}/projects/{parts[1]}/contract-badges/{parts[2]}/{file}"


def is_public_project(db: Any, tenant_id: str, project_id: str) -> bool:
    """Whether a project is public, so its contracts' badges need no token."""
    rows = db.execute_query(
        f"SELECT {_PUBLIC} AS public FROM apiome.projects p WHERE p.id = %s::uuid AND p.tenant_id = %s::uuid",
        (project_id, tenant_id),
    )
    return bool(rows and rows[0]["public"])


def read_badge_status(
    db: Any, tenant_slug: str, project_slug: str, contract_slug: str, token: Optional[str] = None
) -> Optional[str]:
    """What a contract's badge says to this reader.

    Args:
        db: Database handle.
        tenant_slug: The workspace handle.
        project_slug: The slug of the project the contract is bound to.
        contract_slug: The contract's handle.
        token: The badge token, when the URL has one.

    Returns:
        One of :data:`BADGE_STATUSES`; ``None`` when there is no such contract or the reader may not
        see it.
    """
    rows = db.execute_query(_CONTRACT_SQL, (tenant_slug, project_slug, contract_slug))
    if not rows:
        return None
    contract = rows[0]
    expected = badge_token(contract["tenant_id"], contract["id"])
    trusted = bool(token) and hmac.compare_digest(expected.encode("ascii"), str(token).encode("utf-8"))
    if not trusted and not contract["public"]:
        return None
    found = db.execute_query(_VERDICT_SQL, (trusted, contract["id"], contract["tenant_id"]))
    verdict = str(found[0]["verdict"]) if found else STATUS_UNKNOWN
    return verdict if verdict in BADGE_STATUSES else STATUS_UNKNOWN


def badge_svg(contract_slug: str, status: str) -> str:
    """``contract: <handle> | <status>`` as an SVG document."""
    label = badge_label(f"contract: {contract_slug}", "contract")
    return draw_badge(label, status, _COLOURS.get(status, UNKNOWN_COLOUR))


def badge_shields(contract_slug: str, status: str) -> Dict[str, Any]:
    """The same badge as a shields.io endpoint document."""
    return shields_document(
        badge_label(f"contract: {contract_slug}", "contract"), status, _SHIELDS_COLOURS.get(status, "lightgrey")
    )
