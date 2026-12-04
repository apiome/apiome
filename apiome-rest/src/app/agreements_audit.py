"""The audit trail of agreement writes — CAG-1.1 (#6975).

Every call that changes an agreement appends one hash-chained ``apiome.access_audit`` row (the same
ledger as every other area, :meth:`app.database.Database.write_access_audit`):

===============================  ==============================================================
Action                           When
===============================  ==============================================================
``agreements.agreement.create``  A draft is created.
``agreements.agreement.update``  A draft's content is replaced (a new version).
``agreements.agreement.submit``  A draft is submitted for review.
``agreements.agreement.activate``  An agreement in review is activated.
``agreements.agreement.terminate``  An active agreement is terminated.
``agreements.agreement.delete``  A draft is deleted.
===============================  ==============================================================

The row's ``target`` is ``agreement/{id}`` and its detail carries the id, the version the agreement
is at and, for a move, the status it went from and to — never the terms themselves (they stay in
``agreement_version``). Auditing is best-effort: a failed insert is logged and never fails the change.
``docs/agreements-permission-matrix.json`` names the action each write route records.
"""

from __future__ import annotations

import logging
from typing import Any, Mapping, Optional

from .contracts_audit import _actor_id

logger = logging.getLogger(__name__)

__all__ = ["AUDIT_ACTIONS", "record_agreement_audit"]

#: The ``access_audit`` actions of agreements.
AUDIT_ACTIONS = (
    "agreements.agreement.create",
    "agreements.agreement.update",
    "agreements.agreement.submit",
    "agreements.agreement.activate",
    "agreements.agreement.terminate",
    "agreements.agreement.delete",
)


def record_agreement_audit(
    db: Any,
    auth_data: Mapping[str, Any],
    action: str,
    *,
    agreement_id: str,
    version: Optional[int] = None,
    from_status: Optional[str] = None,
    to_status: Optional[str] = None,
) -> bool:
    """Append one ``access_audit`` row for an agreement write that has happened (best-effort).

    Args:
        db: The database handle.
        auth_data: Who acted: the resolved auth context of the call.
        action: One of :data:`AUDIT_ACTIONS`.
        agreement_id: The agreement changed.
        version: The version the agreement is at after the change.
        from_status: For a move, the status it left.
        to_status: For a move, the status it entered.

    Returns:
        ``True`` when the row was written; ``False`` when there was no tenant or the insert failed.

    Raises:
        ValueError: An unknown action or no agreement id (programming errors).
    """
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"unknown agreements audit action {action!r}")
    if not agreement_id:
        raise ValueError(f"{action} needs the agreement id")
    detail = {"agreement_id": str(agreement_id)}
    if version is not None:
        detail["version"] = int(version)
    if from_status:
        detail["from_status"] = from_status
    if to_status:
        detail["to_status"] = to_status
    target = f"agreement/{agreement_id}"

    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        logger.warning("Agreements write %s on %s has no tenant to audit under", action, target)
        return False
    try:
        db.write_access_audit(
            tenant_id=str(tenant_id),
            action=action,
            actor_id=_actor_id(auth_data),
            actor_label=auth_data.get("user_email") or auth_data.get("user_name") or auth_data.get("email"),
            target=target,
            source="api_key" if auth_data.get("auth_method") == "api_key" else "web",
            detail=detail,
        )
    except Exception:  # noqa: BLE001 - auditing never fails the governed action
        logger.warning("Failed to audit %s on %s for tenant %s", action, target, tenant_id, exc_info=True)
        return False
    return True
