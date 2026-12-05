"""The audit trail of agreement writes — CAG-1.1 (#6975).

Every call that changes an agreement appends one hash-chained ``apiome.access_audit`` row (the same
ledger as every other area, :meth:`app.database.Database.write_access_audit`):

===============================  ==============================================================
Action                           When
===============================  ==============================================================
``agreements.agreement.create``  A draft is created.
``agreements.agreement.update``  A draft's content is replaced (a new version).
``agreements.agreement.submit``  A draft is submitted for review.
``agreements.agreement.activate``  An agreement in review is activated (by its last signature, CAG-1.5).
``agreements.agreement.terminate``  An active agreement is terminated.
``agreements.agreement.delete``  A draft is deleted.
``agreements.agreement.propose``  A revision is proposed during review (CAG-1.4, #6978).
``agreements.agreement.approve``  A party's approval of a version is recorded (CAG-1.4).
``agreements.agreement.sign``    A party's signature of a version is recorded (CAG-1.5, #6979).
``agreements.comment.create``    A negotiation comment is added (CAG-1.4).
``agreements.breach.report``     A breach of a clause is reported (CAG-1.6, #6980).
``agreements.breach.resolve``    A reported breach is resolved (CAG-1.6).
``agreements.data_sharing.define``  A draft's data sharing is defined (CAG-2.1, #6981; a new version).
``agreements.data_sharing.update``  A draft's data sharing is replaced or removed (CAG-2.1; a new version).
``agreements.consent.record``    A consent grant for a shared class is recorded (CAG-2.2, #6982).
``agreements.consent.revoke``    A consent grant is revoked (CAG-2.2; a new log entry), its recall sent (CAG-2.5).
``agreements.recall.acknowledge``  A consumer party acknowledged a data recall (CAG-2.5, #6985).
``agreements.recall.confirm_deletion``  A consumer party confirmed recalled data is deleted (CAG-2.5).
``agreements.recall.escalate``   The lifecycle engine escalates an overdue data recall (CAG-2.5).
``agreements.renewal.configure``  An agreement's renewal settings are saved (CAG-2.3, #6983).
``agreements.renewal.renew``     A manual renewal starts: a successor draft is created (CAG-2.3).
``agreements.renewal.opt_out``   A party opts out of an agreement's auto-renewal (CAG-2.3).
``agreements.usage.report``      A batch of data access events is reported (CAG-2.4, #6984; one row a batch).
``agreements.usage.configure``   How long an agreement's access log is kept is set (CAG-2.4).
``agreements.template.create``   A custom agreement template is saved (CAG-1.3, #6977).
===============================  ==============================================================

The row's ``target`` is ``agreement/{id}`` and its detail carries the id, the version the agreement
is at and, for a move, the status it went from and to — never the terms themselves (they stay in
``agreement_version``). A draft created from a template also names the template (``template_id``);
an approval or a signature names its ``party`` and a comment its ``comment_id`` — never the comment's
text, and never the signer's address (it stays in ``agreement_signature``). A breach's row names its
``breach_id`` and, when reporting or resolving it moved the agreement (``active`` ⇄ ``violated``), the
status it went from and to — never the breach's note. A consent row names its ``consent_id`` (the
grant) — never the granting party or the reason, which stay in ``agreement_consent``. A renewal
row names its ``renewal_id`` (and, for a manual renewal, the ``successor_id`` draft; for an opt-out,
the ``party``) — never the reason. A usage report's row counts the ``events`` it recorded and names
the ``breach_ids`` it opened (and the move to ``violated``) — never the accessing party or the
detail, which stay in ``agreement_usage_event``. A recall row (CAG-2.5) names its ``recall_notice_id``
and ``consent_id``, the consumer ``party`` of an acknowledgement or a confirmation, and — for a
revocation that moved the agreement (to ``partially_active`` or ``terminated``) or an escalation —
the status it went from and to and the ``breach_id`` the escalation opened; never the reason or the
note, which stay in ``agreement_consent`` and ``agreement_recall_notice``. The lifecycle engine's own
moves (``renew``, ``expire``, ``violate``, ``restore``, ``suspend``, ``reinstate``), the
auto-renewals it schedules and consent expiries have no caller to audit: they are ``agreement_event``
rows, ``agreement_renewal`` rows and ``expired`` entries of the consent log. Its one audited act is
escalating an overdue recall (:data:`ENGINE_AUDIT_ACTIONS`, :func:`record_engine_agreement_audit`).
A template's row targets ``agreement_template/{id}`` and names the agreement it was saved from, if
any. Auditing is best-effort: a failed insert is logged and never fails the change.
``docs/agreements-permission-matrix.json`` names the action each write route records.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional, Sequence

from .contracts_audit import _actor_id

logger = logging.getLogger(__name__)

__all__ = ["AUDIT_ACTIONS", "ENGINE_AUDIT_ACTIONS", "record_agreement_audit", "record_engine_agreement_audit"]

#: The ``access_audit`` actions of agreements.
AUDIT_ACTIONS = (
    "agreements.agreement.create",
    "agreements.agreement.update",
    "agreements.agreement.submit",
    "agreements.agreement.activate",
    "agreements.agreement.terminate",
    "agreements.agreement.delete",
    "agreements.agreement.propose",
    "agreements.agreement.approve",
    "agreements.agreement.sign",
    "agreements.comment.create",
    "agreements.breach.report",
    "agreements.breach.resolve",
    "agreements.data_sharing.define",
    "agreements.data_sharing.update",
    "agreements.consent.record",
    "agreements.consent.revoke",
    "agreements.recall.acknowledge",
    "agreements.recall.confirm_deletion",
    "agreements.recall.escalate",
    "agreements.renewal.configure",
    "agreements.renewal.renew",
    "agreements.renewal.opt_out",
    "agreements.usage.report",
    "agreements.usage.configure",
    "agreements.template.create",
)

#: The actions only the lifecycle engine writes (no route does): :func:`record_engine_agreement_audit`.
ENGINE_AUDIT_ACTIONS = ("agreements.recall.escalate",)


def record_agreement_audit(
    db: Any,
    auth_data: Mapping[str, Any],
    action: str,
    *,
    agreement_id: Optional[str] = None,
    template_id: Optional[str] = None,
    version: Optional[int] = None,
    from_status: Optional[str] = None,
    to_status: Optional[str] = None,
    party: Optional[str] = None,
    comment_id: Optional[str] = None,
    breach_id: Optional[str] = None,
    consent_id: Optional[str] = None,
    renewal_id: Optional[str] = None,
    successor_id: Optional[str] = None,
    events: Optional[int] = None,
    breach_ids: Optional[Sequence[str]] = None,
    recall_notice_id: Optional[str] = None,
) -> bool:
    """Append one ``access_audit`` row for an agreement write that has happened (best-effort).

    Args:
        db: The database handle.
        auth_data: Who acted: the resolved auth context of the call.
        action: One of :data:`AUDIT_ACTIONS`.
        agreement_id: The agreement changed (for a template: the one it was saved from, if any).
        template_id: For a template action, the template; for a create, the template it came from.
        version: The version the agreement is at after the change.
        from_status: For a move, the status it left.
        to_status: For a move, the status it entered.
        party: For an approval or a signature, the party it is for.
        comment_id: For a comment, its id.
        breach_id: For a breach, its id.
        consent_id: For a consent action, the grant's id.
        renewal_id: For a renewal action, the renewal's id (CAG-2.3).
        successor_id: For a manual renewal, the successor draft's id.
        events: For a usage report, how many events were recorded (CAG-2.4).
        breach_ids: For a usage report, the breaches it opened.
        recall_notice_id: For a revocation or a recall step, the data recall notice (CAG-2.5).

    Returns:
        ``True`` when the row was written; ``False`` when there was no tenant or the insert failed.

    Raises:
        ValueError: An unknown action, or no agreement id (no template id for a template action)
            — programming errors.
    """
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"unknown agreements audit action {action!r}")
    is_template = action.startswith("agreements.template.")
    if is_template and not template_id:
        raise ValueError(f"{action} needs the template id")
    if not is_template and not agreement_id:
        raise ValueError(f"{action} needs the agreement id")
    detail: Dict[str, Any] = {}
    if agreement_id:
        detail["agreement_id"] = str(agreement_id)
    if template_id:
        detail["template_id"] = str(template_id)
    if version is not None:
        detail["version"] = int(version)
    if from_status:
        detail["from_status"] = from_status
    if to_status:
        detail["to_status"] = to_status
    if party:
        detail["party"] = party
    if comment_id:
        detail["comment_id"] = str(comment_id)
    if breach_id:
        detail["breach_id"] = str(breach_id)
    if consent_id:
        detail["consent_id"] = str(consent_id)
    if renewal_id:
        detail["renewal_id"] = str(renewal_id)
    if successor_id:
        detail["successor_id"] = str(successor_id)
    if events is not None:
        detail["events"] = int(events)
    if breach_ids:
        detail["breach_ids"] = [str(value) for value in breach_ids]
    if recall_notice_id:
        detail["recall_notice_id"] = str(recall_notice_id)
    target = f"agreement_template/{template_id}" if is_template else f"agreement/{agreement_id}"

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


#: Who the lifecycle engine's own audit rows are recorded as.
ENGINE_LABEL = "Lifecycle engine"


def record_engine_agreement_audit(
    db: Any, tenant_id: str, action: str, *, agreement_id: str, detail: Mapping[str, Any]
) -> bool:
    """Append one ``access_audit`` row for a change the lifecycle engine made (best-effort).

    The engine has no caller to audit as: the row has no actor id, the label "Lifecycle engine" and
    the source ``system``. Used for the escalation of an overdue data recall (CAG-2.5, #6985).

    Args:
        db: The database handle.
        tenant_id: The agreement's tenant.
        action: One of :data:`ENGINE_AUDIT_ACTIONS`.
        agreement_id: The agreement.
        detail: Ids and statuses for the row (never a reason or a note).

    Returns:
        ``True`` when the row was written; ``False`` when the insert failed.

    Raises:
        ValueError: An unknown action (a programming error).
    """
    if action not in ENGINE_AUDIT_ACTIONS:
        raise ValueError(f"unknown agreements engine audit action {action!r}")
    target = f"agreement/{agreement_id}"
    try:
        db.write_access_audit(
            tenant_id=str(tenant_id),
            action=action,
            actor_id=None,
            actor_label=ENGINE_LABEL,
            target=target,
            source="system",
            detail={"agreement_id": str(agreement_id), **{k: v for k, v in detail.items() if v is not None}},
        )
    except Exception:  # noqa: BLE001 - auditing never stops the engine
        logger.warning("Failed to audit %s on %s for tenant %s", action, target, tenant_id, exc_info=True)
        return False
    return True
